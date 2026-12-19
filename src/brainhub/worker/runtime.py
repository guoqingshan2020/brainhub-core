"""Fenced PostgreSQL worker: short transactions, bounded parsing and staged results only."""

from __future__ import annotations

import hashlib
import os
import time
from contextlib import contextmanager
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from brainhub.platform.storage import configured_storage
from brainhub.worker.processing import ProcessingError, parse_source, prepare_candidates
from brainhub.worker.batching import plan_batch, validate_batch_input, verify_generation_identity


class LeaseLost(Exception):
    pass


class TaskWorker:
    def __init__(self, dsn, worker_id="local-worker", lease_seconds=90, storage=None, explicit_models_only=False):
        if not 5 <= lease_seconds <= 600:
            raise ValueError("lease must be 5..600 seconds")
        self.dsn, self.worker_id, self.lease_seconds = dsn, worker_id, lease_seconds
        self.storage = storage or configured_storage()
        self.explicit_models_only = explicit_models_only

    @contextmanager
    def _conn(self):
        with psycopg.connect(self.dsn, row_factory=dict_row, connect_timeout=5) as c:
            row = c.execute("""SELECT rolsuper,rolbypassrls,rolcreatedb,rolcreaterole,rolreplication,
                pg_has_role(current_user,'brainhub_owner','MEMBER') AS owner_member,
                pg_has_role(current_user,'brainhub_auth','MEMBER') AS auth_member,
                pg_has_role(current_user,'brainhub_app','MEMBER') AS app_member,
                pg_has_role(current_user,'brainhub_task_worker','MEMBER') AS worker_member,
                pg_has_role(current_user,'brainhub_archive_worker','MEMBER') AS archive_member
                FROM pg_roles WHERE rolname=current_user""").fetchone()
            if (
                not row
                or any(row[k] for k in row if k != "worker_member")
                or not row["worker_member"]
            ):
                raise RuntimeError("unsafe worker database role")
            c.execute("SET LOCAL ROLE brainhub_task_worker")
            c.execute("SET LOCAL statement_timeout='10s'")
            yield c

    @staticmethod
    def _event(c, row, event, progress, code=None):
        # Caller holds the task row lock, serializing all event sequence producers.
        sequence = c.execute(
            "SELECT coalesce(max(sequence),0)+1 AS n FROM brainhub.task_events WHERE task_id=%s",
            (row["id"],),
        ).fetchone()["n"]
        c.execute(
            """INSERT INTO brainhub.task_events
            (id,task_id,workspace_id,sequence,event_type,progress,message_code)
            VALUES(%s,%s,%s,%s,%s,%s,%s)""",
            (uuid4(), row["id"], row["workspace_id"], sequence, event, progress, code or event),
        )

    def claim(self, task_id=None):
        with self._conn() as c:
            # Exhausted/crashed attempts and queued cancellations are terminal, not immortal.
            stale = c.execute("""SELECT * FROM brainhub.tasks WHERE
                ((status='running' AND lease_expires_at<now() AND (attempt>=max_attempts OR cancel_requested))
                OR (status='queued' AND (attempt>=max_attempts OR cancel_requested)))
                AND (%s::uuid IS NULL OR id=%s)
                ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 50""", (task_id, task_id)).fetchall()
            for row in stale:
                state = "cancelled" if row["cancel_requested"] else "failed"
                c.execute(
                    """UPDATE brainhub.tasks SET status=%s,error_code=%s,finished_at=now(),
                    lease_token=NULL,leased_by=NULL,lease_expires_at=NULL WHERE id=%s""",
                    (state, "ATTEMPTS_EXHAUSTED" if state == "failed" else None, row["id"]),
                )
                self._event(c, row, state, row["progress"])
            row = c.execute("""SELECT * FROM brainhub.tasks WHERE
                ((status='queued' AND available_at<=now()) OR
                 (status='running' AND lease_expires_at<now()))
                AND attempt<max_attempts AND NOT cancel_requested
                AND (%s::uuid IS NULL OR id=%s)
                AND (NOT %s OR kind='parse' OR payload->>'model_backend' IN ('local-ollama','authorized-cloud'))
                ORDER BY available_at,created_at,id FOR UPDATE SKIP LOCKED LIMIT 1""", (task_id, task_id, self.explicit_models_only)).fetchone()
            if not row:
                return None
            token = uuid4()
            row = c.execute(
                """UPDATE brainhub.tasks SET status='running',attempt=attempt+1,
                lease_token=%s,leased_by=%s,lease_expires_at=now()+%s*interval '1 second',
                started_at=coalesce(started_at,now()),updated_at=now() WHERE id=%s RETURNING *""",
                (token, self.worker_id, self.lease_seconds, row["id"]),
            ).fetchone()
            self._event(c, row, "started", row["progress"])
            return row

    def _locked(self, c, row):
        current = c.execute(
            """SELECT *,brainhub.task_authorized(id) AS authorized
            FROM brainhub.tasks WHERE id=%s AND workspace_id=%s AND status='running'
            AND lease_token=%s AND lease_expires_at>now() FOR UPDATE""",
            (row["id"], row["workspace_id"], row["lease_token"]),
        ).fetchone()
        if not current:
            raise LeaseLost()
        return current

    def checkpoint(self, row, progress):
        with self._conn() as c:
            current = self._locked(c, row)
            if current["cancel_requested"] or not current["authorized"]:
                self._terminal(c, current, "cancelled", "CANCELLED")
                return False
            c.execute(
                """UPDATE brainhub.tasks SET progress=%s,updated_at=now(),
                lease_expires_at=now()+%s*interval '1 second' WHERE id=%s""",
                (progress, self.lease_seconds, row["id"]),
            )
            self._event(c, current, "progress", progress)
        return True

    def _input(self, row):
        with self._conn() as c:
            current = self._locked(c, row)
            if current["cancel_requested"] or not current["authorized"]:
                raise ProcessingError("AUTHORIZATION_REVOKED")
            if os.environ.get("BRAINHUB_AV_MODE", "required") not in {"required", "disabled"}:
                raise ProcessingError("INVALID_SCAN_CONFIGURATION")
            if current["kind"] == "parse":
                source = c.execute(
                    """SELECT f.*,u.filename FROM brainhub.book_files f
                    JOIN brainhub.upload_sessions u ON u.id=f.upload_session_id AND u.workspace_id=f.workspace_id
                    WHERE f.id=%s AND f.workspace_id=%s AND f.book_id=%s AND f.quarantine_status='passed' """,
                    (row["payload"].get("file_id"), row["workspace_id"], row["book_id"]),
                ).fetchone()
                if not source:
                    raise ProcessingError("VERIFIED_SOURCE_REQUIRED")
                if (
                    os.environ.get("BRAINHUB_AV_MODE", "required") == "required"
                    and source["scan_report"].get("status") != "clean"
                ):
                    raise ProcessingError("VERIFIED_SCAN_REQUIRED")
                if row["payload"].get("purpose") == "source-block-correction":
                    from brainhub.platform.book_workbench import effective_structure
                    doc = c.execute(
                        "SELECT id,workspace_id,source_file_id,parser_version,content,structure FROM brainhub.parsed_documents WHERE id=%s AND workspace_id=%s AND book_id=%s",
                        (row["payload"].get("base_document_id"), row["workspace_id"], row["book_id"]),
                    ).fetchone()
                    if not doc or doc["source_file_id"] != source["id"]:
                        raise ProcessingError("SOURCE_BLOCK_BASE_INVALID")
                    version, sections = effective_structure(c, doc)
                    if version != row["payload"]["structure_version"]:
                        raise ProcessingError("STRUCTURE_CHANGED")
                    doc["structure"] = {**doc["structure"], "sections": sections}
                    source["_block_document"] = doc
                return source
            document = c.execute(
                """SELECT d.id,d.workspace_id,d.structure,d.content_sha256 FROM brainhub.parsed_documents d
                JOIN brainhub.book_files f ON f.id=d.source_file_id AND f.workspace_id=d.workspace_id
                WHERE d.id=%s AND d.workspace_id=%s AND d.book_id=%s
                AND f.quarantine_status='passed'
                AND (%s OR f.scan_report->>'status'='clean')""",
                (
                    row["payload"].get("document_id"),
                    row["workspace_id"],
                    row["book_id"],
                    os.environ.get("BRAINHUB_AV_MODE", "required") == "disabled",
                ),
            ).fetchone()
            if not document:
                raise ProcessingError("VERIFIED_PARSED_SOURCE_REQUIRED")
            previous = c.execute(
                """SELECT batch_index,result FROM brainhub.distillation_runs
                WHERE task_id=%s AND workspace_id=%s ORDER BY batch_index DESC LIMIT 1""",
                (row["id"], row["workspace_id"]),
            ).fetchone()
            stats = c.execute(
                """SELECT count(*) AS total,min(ordinal) AS first,max(ordinal) AS last,
                max(length(content)) AS max_characters,min(length(content)) AS min_characters
                FROM brainhub.parsed_chunks WHERE document_id=%s AND workspace_id=%s""",
                (document["id"], row["workspace_id"]),
            ).fetchone()
            plan = plan_batch(document, stats, previous)
            chunks = c.execute(
                """SELECT id,content,locator,ordinal FROM brainhub.parsed_chunks
                WHERE document_id=%s AND workspace_id=%s AND ordinal>=%s AND ordinal<%s
                ORDER BY ordinal LIMIT 6""",
                (document["id"], row["workspace_id"], plan["chunk_start"], plan["chunk_end"]),
            ).fetchall()
            validate_batch_input(plan, chunks)
            from brainhub.platform.table_context import load_table_context
            load_table_context(c, chunks, document, 0, stats["total"])
            for chunk in chunks:
                chunk["document_chunks"] = stats["total"]
            row["_batch"] = plan
            row["_previous_generation"] = previous["result"] if previous else None
            return chunks

    def _save(self, row, result):
        with self._conn() as c:
            current = self._locked(c, row)
            if current["cancel_requested"] or not current["authorized"]:
                self._terminal(c, current, "cancelled", "CANCELLED")
                return "cancelled"
            wid, bid, tid = row["workspace_id"], row["book_id"], row["id"]
            if row["kind"] == "parse":
                # Serialize publication of all parse snapshots for this book.
                c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,32))", (str(bid),))
                if row["payload"].get("purpose") == "source-block-correction":
                    from brainhub.platform.book_workbench import effective_structure
                    latest = c.execute(
                        "SELECT id,workspace_id,structure FROM brainhub.parsed_documents WHERE workspace_id=%s AND book_id=%s ORDER BY created_at DESC,id DESC LIMIT 1",
                        (wid, bid),
                    ).fetchone()
                    if not latest or str(latest["id"]) != row["payload"]["base_document_id"]:
                        raise ProcessingError("DOCUMENT_CHANGED")
                    c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,22))", (str(latest["id"]),))
                    version, _ = effective_structure(c, latest)
                    if version != row["payload"]["structure_version"]:
                        raise ProcessingError("STRUCTURE_CHANGED")
                parsed, chunks = result
                text = "\n\n".join(p["text"] for p in parsed["paragraphs"])
                document = uuid4()
                c.execute(
                    """INSERT INTO brainhub.parsed_documents
                    (id,workspace_id,book_id,task_id,content,content_sha256,source_file_id,parser_version,structure,created_at)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp())""",
                    (
                        document,
                        wid,
                        bid,
                        tid,
                        text,
                        hashlib.sha256(text.encode()).hexdigest(),
                        row["payload"]["file_id"],
                        parsed["parser_version"],
                        Jsonb(parsed.get("structure", {})),
                    ),
                )
                for ordinal, chunk in enumerate(chunks):
                    c.execute(
                        """INSERT INTO brainhub.parsed_chunks(id,workspace_id,document_id,ordinal,content,locator)
                        VALUES(%s,%s,%s,%s,%s,%s)""",
                        (uuid4(), wid, document, ordinal, chunk["text"], Jsonb(chunk["locator"])),
                    )
            else:
                plan = row["_batch"]
                from brainhub.platform.cloud_model import EvidenceSkippedBatch
                skipped_batch = isinstance(result, EvidenceSkippedBatch)
                if not result and not skipped_batch:
                    raise ProcessingError("EMPTY_MODEL_BATCH")
                metadata = result.metadata if skipped_batch else result[0]
                verify_generation_identity(row.get("_previous_generation"), metadata)
                run = uuid4()
                c.execute(
                    """INSERT INTO brainhub.distillation_runs
                    (id,workspace_id,book_id,task_id,batch_index,status,result) VALUES(%s,%s,%s,%s,%s,'review',%s)""",
                    (
                        run,
                        wid,
                        bid,
                        tid,
                        plan["batch_index"],
                        Jsonb(
                            {
                                **{
                                    k: v
                                    for k, v in metadata.items()
                                    if k not in {"title", "body", "quote", "chunk_id"}
                                },
                                "count": len(result),
                                **plan,
                            }
                        ),
                    ),
                )
                for candidate in result:
                    revision = uuid4()
                    c.execute(
                        """INSERT INTO brainhub.knowledge_revisions
                        (id,workspace_id,book_id,distillation_run_id,title,body,status,created_by)
                        VALUES(%s,%s,%s,%s,%s,%s,'review',%s)""",
                        (
                            revision,
                            wid,
                            bid,
                            run,
                            candidate["title"],
                            candidate["body"],
                            row["created_by"],
                        ),
                    )
                    c.execute(
                        """INSERT INTO brainhub.revision_evidence
                        (id,workspace_id,revision_id,chunk_id,quote,content_sha256)
                        VALUES(%s,%s,%s,%s,%s,%s)""",
                        (
                            uuid4(),
                            wid,
                            revision,
                            candidate["chunk_id"],
                            candidate["quote"],
                            hashlib.sha256(candidate["quote"].encode()).hexdigest(),
                        ),
                    )
                if plan["chunk_end"] < plan["chunks_total"]:
                    progress = max(
                        current["progress"],
                        min(99, 100 * plan["chunk_end"] // plan["chunks_total"]),
                    )
                    c.execute(
                        """UPDATE brainhub.tasks SET status='queued',attempt=0,progress=%s,
                        error_code=NULL,lease_token=NULL,leased_by=NULL,lease_expires_at=NULL,
                        available_at=now(),updated_at=now() WHERE id=%s""",
                        (progress, tid),
                    )
                    self._event(c, current, "queued", progress, "DISTILLATION_BATCH_COMMITTED")
                    return "batch_committed"
            self._terminal(c, current, "succeeded", None)
            return "succeeded"

    def _terminal(self, c, row, state, code):
        progress = 100 if state == "succeeded" else row["progress"]
        c.execute(
            """UPDATE brainhub.tasks SET status=%s,progress=%s,error_code=%s,
            finished_at=now(),updated_at=now(),lease_token=NULL,leased_by=NULL,lease_expires_at=NULL
            WHERE id=%s""",
            (state, progress, code, row["id"]),
        )
        self._event(c, row, state, progress)

    def _failure(self, row, code, permanent=False):
        # New transaction: an SQL exception in _save must not poison failure handling.
        with self._conn() as c:
            current = self._locked(c, row)
            if current["cancel_requested"] or not current["authorized"]:
                self._terminal(c, current, "cancelled", "CANCELLED")
                return "cancelled"
            if permanent or current["attempt"] >= current["max_attempts"]:
                self._terminal(c, current, "failed", code)
                return "failed"
            c.execute(
                """UPDATE brainhub.tasks SET status='queued',error_code=%s,
                lease_token=NULL,leased_by=NULL,lease_expires_at=NULL,updated_at=now(),
                available_at=now()+%s*interval '1 second' WHERE id=%s""",
                (code, min(2 ** current["attempt"], 60), row["id"]),
            )
            self._event(c, current, "retrying", current["progress"])
            return "retrying"

    def _distill(self, row, source):
        mode = row.get("payload", {}).get("model_backend") or os.environ.get("BRAINHUB_DISTILLATION_BACKEND", "local-ollama")
        previous = row.get("_previous_generation")
        if mode == "extractive":
            result = prepare_candidates(source)
            verify_generation_identity(previous, result[0])
            return result
        if mode not in {"local-ollama", "authorized-cloud"}:
            raise ProcessingError("INVALID_MODEL_BACKEND")
        if mode == "authorized-cloud":
            from brainhub.platform.cloud_model import AuthorizedCloudModel, prepare_sources

            consent_verified = False
            if row.get("payload", {}).get("model_backend") == "authorized-cloud":
                with self._conn() as c:
                    self._locked(c, row)
                    consent_verified = c.execute("SELECT brainhub.cloud_task_authorized(%s,%s) AS ok",
                        (row["id"], row.get("_batch", {}).get("document_sha256"))).fetchone()["ok"]
                if not consent_verified:
                    raise ProcessingError("CLOUD_CONSENT_REVOKED")
            model = AuthorizedCloudModel(
                row.get("_batch", {}).get("document_sha256"),
                task_consent_verified=consent_verified,
                timeout_seconds=min(55, max(1, self.lease_seconds - 10)),
            )
            verify_generation_identity(previous, model.identity())
            # Validate evidence before reserving budget. All-empty batches are local checkpoints.
            if not prepare_sources(source):
                return model.distill(source)
            with self._conn() as c:
                self._locked(c, row)
                if not c.execute(
                    "SELECT brainhub.reserve_model_budget(%s,%s,%s) AS ok",
                    (row["id"], row["lease_token"], 9728),
                ).fetchone()["ok"]:
                    raise ProcessingError("MODEL_BUDGET_EXHAUSTED")
            return model.distill(source)
        from brainhub.platform.local_model import LocalModel

        # Reserve before computation; even crashed/failed attempts count against budget.
        with self._conn() as c:
            self._locked(c, row)
            if not c.execute(
                "SELECT brainhub.reserve_model_budget(%s,%s,%s) AS ok",
                (row["id"], row["lease_token"], 9728),
            ).fetchone()["ok"]:
                raise ProcessingError("MODEL_BUDGET_EXHAUSTED")
        # Metadata and generation share one budget, leaving time to commit the lease.
        model = LocalModel(timeout_seconds=min(55, max(1, self.lease_seconds - 10)))
        if previous:
            verify_generation_identity(
                previous,
                {
                    "method": "local-ollama-v1",
                    "model": model.model,
                    "model_fingerprint": model.ensure_local(),
                    "prompt_version": model.prompt_version,
                },
            )
        return model.distill(source)

    def _correct_blocks(self, row, source):
        from brainhub.parsers.corrections import corrected_document
        from brainhub.chunker.service import chunk_document
        data = self.storage.read_bytes(source["object_key"])
        if hashlib.sha256(data).hexdigest() != source["sha256"]:
            raise ProcessingError("SOURCE_HASH_MISMATCH")
        try:
            parsed = corrected_document(
                source["_block_document"], row["payload"]["changes"], actor_id=row["created_by"],
                reason=row["payload"]["reason"], structure_version=row["payload"]["structure_version"],
            )
        except ValueError as exc:
            raise ProcessingError(str(exc)) from None
        chunks = chunk_document(parsed, str(source["id"]), source["sha256"])
        if not chunks:
            raise ProcessingError("NO_EXTRACTABLE_TEXT")
        return parsed, chunks

    def run_once(self, task_id=None):
        row = self.claim(task_id) if task_id is not None else self.claim()
        if not row:
            return None
        try:
            if not self.checkpoint(
                row, max(row["progress"], 10) if row["kind"] == "parse" else row["progress"]
            ):
                return "cancelled"
            if row.get('payload',{}).get('purpose') in ('chapter-summary','book-synthesis','knowledge-extraction'):
                from brainhub.worker.book_analysis import run_analysis
                return run_analysis(self,row)
            source = self._input(row)
            if row["kind"] == "parse":
                result = (
                    self._correct_blocks(row, source)
                    if row["payload"].get("purpose") == "source-block-correction"
                    else parse_source(self.storage, source)
                )
            else:
                result = self._distill(row, source)
            if not self.checkpoint(row, 80 if row["kind"] == "parse" else row["progress"]):
                return "cancelled"
            return self._save(row, result)
        except LeaseLost:
            return "lease_lost"
        except ProcessingError as exc:
            from brainhub.platform.local_model import TRANSIENT_MODEL_ERRORS

            try:
                return self._failure(
                    row, str(exc), permanent=str(exc) not in TRANSIENT_MODEL_ERRORS
                )
            except LeaseLost:
                return "lease_lost"
        except Exception:
            try:
                return self._failure(row, "PROCESSING_FAILED")
            except LeaseLost:
                return "lease_lost"

    def run_forever(self, interval=1):
        while True:
            try:
                self.run_once()
            except (psycopg.Error, OSError):
                # No SQL, DSN, document text or driver exception is logged.
                time.sleep(5)
            time.sleep(interval)
