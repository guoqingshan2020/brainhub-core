"""One fenced map/reduce step per claim. Checkpoints never publish knowledge."""

import math
import os

from psycopg.types.json import Jsonb
from brainhub.platform.book_workbench import effective_structure
from brainhub.platform.summary_model import SummaryModel, raw_source, prepare_summary_input
from brainhub.worker.processing import ProcessingError
from brainhub.platform.table_context import load_table_context


def run_analysis(worker, row):
    payload = row["payload"]
    wid = row["workspace_id"]
    tid = row["id"]
    operation = payload["purpose"]
    extraction = operation == "knowledge-extraction"
    with worker._conn() as c:
        current = worker._locked(c, row)
        if not current["authorized"] or current["cancel_requested"]:
            raise ProcessingError("AUTHORIZATION_REVOKED")
        document = c.execute(
            "SELECT id,workspace_id,structure,content_sha256 FROM brainhub.parsed_documents WHERE workspace_id=%s AND id=%s AND book_id=%s",
            (wid, payload["document_id"], row["book_id"]),
        ).fetchone()
        if not document:
            raise ProcessingError("VERIFIED_PARSED_SOURCE_REQUIRED")
        verified = c.execute(
            """SELECT 1 FROM brainhub.parsed_documents d JOIN brainhub.book_files f
            ON f.id=d.source_file_id AND f.workspace_id=d.workspace_id
            WHERE d.id=%s AND d.workspace_id=%s AND f.quarantine_status='passed'
            AND (%s OR f.scan_report->>'status'='clean')""",
            (document["id"], wid, os.environ.get("BRAINHUB_AV_MODE", "required") == "disabled"),
        ).fetchone()
        if not verified:
            raise ProcessingError("VERIFIED_PARSED_SOURCE_REQUIRED")
        version, _ = effective_structure(c, document)
        if version != payload["structure_version"]:
            raise ProcessingError("STRUCTURE_REVISION_CHANGED")
        # Even copied/empty checkpoints recheck cloud consent, never bypassing revocation.
        if (
            payload["model_backend"] == "authorized-cloud"
            and not c.execute(
                "SELECT brainhub.cloud_task_authorized(%s,%s) AS ok",
                (tid, document["content_sha256"]),
            ).fetchone()["ok"]
        ):
            raise ProcessingError("CLOUD_CONSENT_REVOKED")
        if operation == "book-synthesis":
            sources = payload["source_task_ids"]
            approved = c.execute(
                "SELECT count(*) AS n FROM brainhub.book_summary_reviews WHERE task_id=ANY(%s::uuid[]) AND user_id=%s AND status='confirmed'",
                (sources, row["created_by"]),
            ).fetchone()["n"]
            if approved != len(sources):
                raise ProcessingError("SUMMARY_APPROVAL_REVOKED")
        leaf_count = math.ceil(
            payload["source_count"] / (3 if operation in ("chapter-summary", "knowledge-extraction") else 2)
        )
        counts = []
        n = leaf_count
        while True:
            counts.append(n)
            if n <= 1 or extraction:
                break
            n = math.ceil(n / 2)
        total = sum(counts)
        nodes = c.execute(
            "SELECT level,count(*) AS n FROM brainhub.book_analysis_nodes WHERE task_id=%s GROUP BY level",
            (tid,),
        ).fetchall()
        done = {n["level"]: n["n"] for n in nodes}
        level = next((i for i, n in enumerate(counts) if done.get(i, 0) < n), None)
        if level is None:
            raise ProcessingError("SUMMARY_CHECKPOINT_INVALID")
        position = done.get(level, 0)
        if level == 0 and operation in ("chapter-summary", "knowledge-extraction"):
            chunks = c.execute(
                "SELECT id,content,locator FROM brainhub.parsed_chunks WHERE workspace_id=%s AND document_id=%s AND ordinal>=%s AND ordinal<%s ORDER BY ordinal LIMIT 3",
                (wid, document["id"], payload["scope_start"] + position * 3, payload["scope_end"]),
            ).fetchall()
            if not chunks:
                raise ProcessingError("SUMMARY_CHECKPOINT_INVALID")
            load_table_context(c, chunks, document, payload["scope_start"], payload["scope_end"])
            inputs = [raw_source(chunk) for chunk in chunks]
        else:
            if level == 0:
                nodes = []
                for source in payload["source_task_ids"][position * 2 : position * 2 + 2]:
                    node = c.execute(
                        "SELECT body,evidence FROM brainhub.book_analysis_nodes WHERE task_id=%s ORDER BY level DESC,position LIMIT 1",
                        (source,),
                    ).fetchone()
                    if not node:
                        raise ProcessingError("SUMMARY_REQUIRED")
                    nodes.append(node)
            else:
                nodes = c.execute(
                    "SELECT body,evidence FROM brainhub.book_analysis_nodes WHERE task_id=%s AND level=%s AND position BETWEEN %s AND %s ORDER BY position",
                    (tid, level - 1, position * 2, position * 2 + 1),
                ).fetchall()
            inputs = [{"summary": n["body"], "evidence": n["evidence"]} for n in nodes]
        eligible = [s for s in inputs if s["evidence"]]
        skipped = len(inputs) - len(eligible)
        previous = c.execute(
            "SELECT metadata FROM brainhub.book_analysis_nodes WHERE task_id=%s AND metadata ? %s LIMIT 1",
            (tid, "model_fingerprint"),
        ).fetchone()
    if not eligible:
        result = {
            "title": "无合格原文证据",
            "body": "",
            "evidence": [],
            "metadata": {
                "skip_reason": "NO_BOUNDED_EVIDENCE",
                "prompt_tokens": 0,
                "completion_tokens": 0,
            },
        }
    elif (level > 0 or operation == "book-synthesis") and len(eligible) == 1:
        result = {
            "title": "摘要汇总",
            "body": eligible[0]["summary"],
            "evidence": eligible[0]["evidence"],
            "metadata": {"copied_checkpoint": True, "prompt_tokens": 0, "completion_tokens": 0},
        }
    else:
        # Local transport origin verification does not send any source. No cloud request until budget/consent checks.
        prepare_summary_input(eligible, operation)
        from brainhub.platform.knowledge_model import KnowledgeModel
        model_class = KnowledgeModel if extraction else SummaryModel
        model = model_class(
            payload["model_backend"],
            document["content_sha256"],
            min(55, max(1, worker.lease_seconds - 10)),
        )
        if previous and any(
            previous["metadata"].get(k) != model.identity.get(k)
            for k in ("model", "model_fingerprint", "prompt_version")
        ):
            raise ProcessingError("DISTILLATION_MODEL_CHANGED")
        with worker._conn() as c:
            current = worker._locked(c, row)
            if not current["authorized"] or current["cancel_requested"]:
                raise ProcessingError("AUTHORIZATION_REVOKED")
            if (
                payload["model_backend"] == "authorized-cloud"
                and not c.execute(
                    "SELECT brainhub.cloud_task_authorized(%s,%s) AS ok",
                    (tid, document["content_sha256"]),
                ).fetchone()["ok"]
            ):
                raise ProcessingError("CLOUD_CONSENT_REVOKED")
            if not c.execute(
                "SELECT brainhub.reserve_model_budget(%s,%s,%s) AS ok",
                (tid, row["lease_token"], 9728),
            ).fetchone()["ok"]:
                raise ProcessingError("MODEL_BUDGET_EXHAUSTED")
        result = model.summarize(eligible, operation)
    with worker._conn() as c:
        current = worker._locked(c, row)
        if not current["authorized"] or current["cancel_requested"]:
            worker._terminal(c, current, "cancelled", "CANCELLED")
            return "cancelled"
        c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,22))", (str(document["id"]),))
        latest, _ = effective_structure(c, document)
        if latest != payload["structure_version"]:
            raise ProcessingError("STRUCTURE_REVISION_CHANGED")
        if (
            payload["model_backend"] == "authorized-cloud"
            and not c.execute(
                "SELECT brainhub.cloud_task_authorized(%s,%s) AS ok",
                (tid, document["content_sha256"]),
            ).fetchone()["ok"]
        ):
            raise ProcessingError("CLOUD_CONSENT_REVOKED")
        if operation == "book-synthesis":
            approved = c.execute(
                "SELECT count(*) AS n FROM brainhub.book_summary_reviews WHERE task_id=ANY(%s::uuid[]) AND user_id=%s AND status='confirmed'",
                (payload["source_task_ids"], row["created_by"]),
            ).fetchone()["n"]
            if approved != len(payload["source_task_ids"]):
                raise ProcessingError("SUMMARY_APPROVAL_REVOKED")
        # Every persisted citation is checked against this exact immutable document, even on copied checkpoints.
        for evidence in result["evidence"]:
            source = c.execute(
                "SELECT content FROM brainhub.parsed_chunks WHERE id=%s AND workspace_id=%s AND document_id=%s",
                (evidence["chunk_id"], wid, document["id"]),
            ).fetchone()
            if not source or evidence["quote"] not in source["content"]:
                raise ProcessingError("SUMMARY_EVIDENCE_INVALID")
        result["metadata"].update(
            skipped_inputs=skipped,
            input_chunk_ids=[str(ch["id"]) for ch in chunks] if level == 0 and operation != "book-synthesis" else [],
            structure_version=version,
            review_required=True,
            semantic_acceptance="not-established",
        )
        c.execute(
            "INSERT INTO brainhub.book_analysis_nodes(task_id,workspace_id,level,position,title,body,evidence,metadata) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                tid,
                wid,
                level,
                position,
                result["title"],
                result["body"],
                Jsonb(result["evidence"]),
                Jsonb(result["metadata"]),
            ),
        )
        if sum(done.values()) + 1 == total:
            if not result["evidence"] and not extraction:
                raise ProcessingError("NO_SUMMARY_EVIDENCE")
            worker._terminal(c, current, "succeeded", None)
            return "succeeded"
        progress = min(99, 100 * (sum(done.values()) + 1) // total)
        c.execute(
            "UPDATE brainhub.tasks SET status='queued',attempt=0,progress=%s,lease_token=NULL,leased_by=NULL,lease_expires_at=NULL,available_at=now(),updated_at=now() WHERE id=%s",
            (progress, tid),
        )
        worker._event(c, current, "queued", progress, "SUMMARY_NODE_COMMITTED")
        return "batch_committed"
