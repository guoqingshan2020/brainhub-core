"""Versioned structure correction and private, evidence-bound analysis workflow."""

import re
from uuid import uuid4

from psycopg.types.json import Jsonb
from brainhub.platform.db import transaction
from brainhub.platform.errors import PlatformError, not_found
from brainhub.platform.structure_service import StructureService
from brainhub.parsers.structure import contain_candidate_page_ranges


def effective_structure(c, document):
    edit = c.execute(
        "SELECT version,sections FROM brainhub.book_structure_revisions WHERE document_id=%s AND workspace_id=%s ORDER BY version DESC LIMIT 1",
        (document["id"], document["workspace_id"]),
    ).fetchone()
    return (
        (edit["version"], edit["sections"])
        if edit
        else (0, contain_candidate_page_ranges((document["structure"] or {}).get("sections", [])))
    )


class BookWorkbenchService(StructureService):
    def correct(self, session, wid, bid, document_id, expected, sections):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            c.execute("SELECT brainhub.lock_accessible_workspace(%s)", (wid,))
            doc = c.execute(
                "SELECT id,workspace_id,structure FROM brainhub.parsed_documents WHERE id=%s AND workspace_id=%s AND book_id=%s",
                (document_id, wid, bid),
            ).fetchone()
            if not doc:
                raise not_found()
            c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,22))", (str(document_id),))
            version, _ = effective_structure(c, doc)
            if version != expected:
                raise PlatformError(409, "STRUCTURE_CHANGED", "章节结构已被修改，请重新加载后校正")
            bounds = c.execute(
                "SELECT max((locator->>'page_end')::int) AS pages,max((locator->>'paragraph_end')::int) AS paragraphs FROM brainhub.parsed_chunks WHERE document_id=%s AND workspace_id=%s",
                (document_id, wid),
            ).fetchone()
            # Exclusion changes model evidence, not original chapter coordinates.
            # Prefer immutable source limits so excluded trailing pages/paragraphs
            # can still be covered by a corrected chapter tree.
            raw_structure = doc["structure"] or {}
            for key, field in (("pages", "page_count"), ("paragraphs", "paragraphs_total")):
                value = raw_structure.get(field)
                if type(value) is int and value > 0:
                    bounds[key] = max(bounds[key] or 0, value)
            clean = []
            stack = []
            seen = set()
            if not 1 <= len(sections) <= 2000:
                raise PlatformError(422, "INVALID_STRUCTURE", "请保留 1–2000 个章节节点")
            for item in sections:
                sid = item.get("id", "")
                title = item.get("title", "")
                title = title.strip() if isinstance(title, str) else ""
                level = item.get("level")
                kind = item.get("range_precision")
                start = item.get("start")
                end = item.get("end")
                if (
                    not isinstance(sid, str)
                    or not re.fullmatch(r"section-[1-9][0-9]{0,3}", sid)
                    or sid in seen
                    or not 1 <= len(title) <= 200
                    or type(level) is not int
                    or not 1 <= level <= 6
                    or level > len(stack) + 1
                    or kind not in ("physical-page", "paragraph")
                    or type(start) is not int
                    or type(end) is not int
                    or type(item.get("excluded", False)) is not bool
                    or not 1
                    <= start
                    <= end
                    <= (bounds["pages" if kind == "physical-page" else "paragraphs"] or 0)
                ):
                    raise PlatformError(
                        422, "INVALID_STRUCTURE", "章节编号、层级或正文范围无效；页码使用物理页"
                    )
                seen.add(sid)
                stack = stack[: level - 1]
                field = "page" if kind == "physical-page" else "paragraph"
                node = {
                    "id": sid,
                    "title": title,
                    "level": level,
                    "parent_id": stack[-1]["id"] if stack else None,
                    "heading_path": [n["title"] for n in stack] + [title],
                    "range_precision": kind,
                    field + "_start": start,
                    field + "_end": end,
                    "status": "confirmed",
                    "source": "human-corrected",
                    "excluded": item.get("excluded") is True,
                }
                if stack and (
                    kind != stack[-1]["range_precision"]
                    or start < stack[-1][field + "_start"]
                    or end > stack[-1][field + "_end"]
                ):
                    raise PlatformError(422, "INVALID_STRUCTURE",
                        f"子章节 {sid} 范围 {start}–{end} 必须包含在父章节 "
                        f"{stack[-1]['id']} 范围 {stack[-1][field + '_start']}–{stack[-1][field + '_end']} 中")
                clean.append(node)
                stack.append(node)
            c.execute(
                "INSERT INTO brainhub.book_structure_revisions(document_id,workspace_id,version,actor_id,sections) VALUES(%s,%s,%s,%s,%s)",
                (document_id, wid, version + 1, actor, Jsonb(clean)),
            )
            self._audit(c, wid, actor, "book.structure.corrected", document_id, version + 1)
            return {"version": version + 1, "sections": clean}

    def launch(
        self, session, wid, bid, document_id, version, operation, section_id, backend, consent
    ):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            c.execute("SELECT brainhub.lock_accessible_workspace(%s)", (wid,))
            doc = c.execute(
                "SELECT id,workspace_id,structure,content_sha256 FROM brainhub.parsed_documents WHERE id=%s AND workspace_id=%s AND book_id=%s",
                (document_id, wid, bid),
            ).fetchone()
            if not doc:
                raise not_found()
            current, sections = effective_structure(c, doc)
            if version != current or not current:
                raise PlatformError(
                    409, "STRUCTURE_NOT_CONFIRMED", "请先保存并确认章节结构，或重新加载当前版本"
                )
            if operation not in ("chapter-summary", "book-synthesis", "knowledge-extraction") or backend not in (
                "local-ollama",
                "authorized-cloud",
            ):
                raise PlatformError(
                    422, "INVALID_ANALYSIS", "选择章节摘要或全书综合，以及明确的模型"
                )
            if operation == "knowledge-extraction":
                c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,34))", (str(bid),))
                c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,22))", (str(document_id),))
                current, sections = effective_structure(c, doc)
                if version != current:
                    raise PlatformError(409, "STRUCTURE_CHANGED", "章节结构已改变，请刷新后创建抽取任务")
            payload = {
                "document_id": str(document_id),
                "structure_version": version,
                "purpose": operation,
                "model_backend": backend,
            }
            if operation in ("chapter-summary", "knowledge-extraction"):
                node = next(
                    (n for n in sections if n["id"] == section_id and not n.get("excluded")), None
                )
                if not node:
                    raise not_found()
                if operation == "knowledge-extraction" and any(n.get("parent_id") == section_id for n in sections):
                    raise PlatformError(422, "LEAF_SECTION_REQUIRED", "概念/命题按叶章节抽取，请选择最末级章节")
                field = (
                    "page_start"
                    if node["range_precision"] == "physical-page"
                    else "paragraph_start"
                )
                scope = c.execute(
                    "SELECT min(ordinal) AS first,max(ordinal) AS last,count(*) AS n FROM brainhub.parsed_chunks WHERE workspace_id=%s AND document_id=%s AND (locator->>%s)::int BETWEEN %s AND %s",
                    (wid, document_id, field, node[field], node[field.replace("start", "end")]),
                ).fetchone()
                if not scope["n"]:
                    raise PlatformError(409, "EMPTY_SECTION", "该章节没有可提取正文")
                payload.update(
                    section_id=section_id,
                    section_title=node["title"],
                    scope_start=scope["first"],
                    scope_end=scope["last"] + 1,
                    source_count=scope["n"],
                )
            else:
                parents = {n.get("parent_id") for n in sections}
                leaves = [n for n in sections if not n.get("excluded") and n["id"] not in parents]
                if not leaves:
                    raise PlatformError(409, "SUMMARY_REQUIRED", "没有可综合的有效章节")
                tasks = c.execute(
                    """SELECT t.id,t.payload->>'section_id' AS section FROM brainhub.tasks t
                    JOIN brainhub.book_summary_reviews r ON r.task_id=t.id AND r.user_id=t.created_by AND r.status='confirmed'
                    WHERE t.workspace_id=%s AND t.book_id=%s AND t.created_by=%s AND t.status='succeeded'
                    AND t.payload->>'purpose'='chapter-summary' AND t.payload->>'document_id'=%s
                    AND (t.payload->>'structure_version')::int=%s ORDER BY t.created_at DESC,t.id DESC""",
                    (wid, bid, actor, str(document_id), version),
                ).fetchall()
                latest = {}
                for t in tasks:
                    latest.setdefault(t["section"], str(t["id"]))
                missing = [n["id"] for n in leaves if n["id"] not in latest]
                if missing:
                    raise PlatformError(
                        409,
                        "SUMMARY_REQUIRED",
                        f"还有 {len(missing)} 个叶章节没有已确认摘要；请先生成并审核，或明确排除不处理的章节",
                    )
                payload.update(
                    source_task_ids=[latest[n["id"]] for n in leaves], source_count=len(leaves)
                )
            if backend == "authorized-cloud":
                policy = c.execute("SELECT brainhub.model_policy(%s) AS data", (wid,)).fetchone()[
                    "data"
                ]
                if not consent or not policy["cloud_enabled"]:
                    raise PlatformError(
                        403,
                        "CLOUD_CONSENT_REQUIRED",
                        "空间须允许云模型，并明确确认本书本次处理授权",
                    )
            existing = c.execute(
                "SELECT id FROM brainhub.tasks WHERE workspace_id=%s AND created_by=%s AND payload=%s AND status IN ('queued','running')",
                (wid, actor, Jsonb(payload)),
            ).fetchone()
            if existing:
                return {"id": existing["id"]}
            tid = uuid4()
            c.execute(
                "INSERT INTO brainhub.tasks(id,workspace_id,book_id,created_by,kind,payload) VALUES(%s,%s,%s,%s,'distill',%s)",
                (tid, wid, bid, actor, Jsonb(payload)),
            )
            if backend == "authorized-cloud":
                c.execute("SELECT brainhub.grant_task_cloud(%s,%s)", (tid, doc["content_sha256"]))
            self._event(c, wid, tid, "queued", 0, "queued")
            self._audit(c, wid, actor, "book.analysis.created", tid)
            return {"id": tid}

    def analyses(self, session, wid, bid, document_id, version, offset=0, section_id=None):
        self.preview(session, wid, bid, document_id)
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            tasks = c.execute(
                """SELECT t.id,t.status,t.progress,t.error_code,t.created_at,t.payload->>'purpose' AS operation,
                t.payload->>'section_id' AS section_id,t.payload->>'section_title' AS section_title,
                r.status AS review_status,r.version AS review_version
                FROM brainhub.tasks t LEFT JOIN brainhub.book_summary_reviews r ON r.task_id=t.id
                WHERE t.workspace_id=%s AND t.book_id=%s AND t.created_by=%s AND t.payload->>'document_id'=%s
                AND (t.payload->>'structure_version')::int=%s AND t.payload->>'purpose' IN ('chapter-summary','book-synthesis')
                AND (%s::text IS NULL OR t.payload->>'section_id'=%s OR t.payload->>'purpose'='book-synthesis')
                ORDER BY t.created_at DESC,t.id DESC LIMIT 51 OFFSET %s""",
                (wid, bid, actor, str(document_id), version, section_id, section_id, offset),
            ).fetchall()
            more = len(tasks) > 50
            tasks = tasks[:50]
            for task in tasks:
                root = c.execute(
                    "SELECT title,body,evidence,metadata FROM brainhub.book_analysis_nodes WHERE task_id=%s ORDER BY level DESC,position LIMIT 1",
                    (task["id"],),
                ).fetchone()
                task["result"] = root if task["status"] == "succeeded" else None
                task["nodes_completed"] = c.execute(
                    "SELECT count(*) AS n FROM brainhub.book_analysis_nodes WHERE task_id=%s",
                    (task["id"],),
                ).fetchone()["n"]
            return {"items": tasks, "next_offset": offset + 50 if more else None}

    def review(self, session, wid, bid, tid, status, expected):
        if status not in ("confirmed", "rejected"):
            raise PlatformError(422, "INVALID_REVIEW", "请选择确认或拒绝")
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            task = c.execute(
                "SELECT * FROM brainhub.tasks WHERE workspace_id=%s AND book_id=%s AND id=%s AND created_by=%s AND status='succeeded' FOR UPDATE",
                (wid, bid, tid, actor),
            ).fetchone()
            if not task or task["payload"].get("purpose") not in (
                "chapter-summary",
                "book-synthesis",
            ):
                raise not_found()
            old = c.execute(
                "SELECT version FROM brainhub.book_summary_reviews WHERE task_id=%s", (tid,)
            ).fetchone()
            if (old["version"] if old else 0) != expected:
                raise PlatformError(409, "REVIEW_CHANGED", "审核状态已变更，请刷新")
            c.execute(
                "INSERT INTO brainhub.book_summary_reviews(task_id,workspace_id,user_id,status,version) VALUES(%s,%s,%s,%s,%s) ON CONFLICT(task_id) DO UPDATE SET status=excluded.status,version=excluded.version,updated_at=now()",
                (tid, wid, actor, status, expected + 1),
            )
            self._audit(c, wid, actor, "book.summary." + status, tid, expected + 1)
            return {"status": status, "version": expected + 1}

    def duplicates(self, session, wid, bid):
        self.get_book(session, wid, bid)
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            rows = c.execute(
                "SELECT id,title,body FROM brainhub.knowledge_revisions WHERE workspace_id=%s AND book_id=%s AND created_by=%s AND status IN ('draft','review') ORDER BY created_at DESC,id LIMIT 201",
                (wid, bid, actor),
            ).fetchall()
            decisions = c.execute(
                "SELECT candidate_id,other_id,decision FROM brainhub.book_duplicate_decisions WHERE workspace_id=%s AND book_id=%s AND user_id=%s",
                (wid, bid, actor),
            ).fetchall()
            decision_map = {
                (str(d["candidate_id"]), str(d["other_id"])): d["decision"] for d in decisions
            }
            items = []

            def grams(text):
                text = re.sub(r"\W+", "", text).lower()
                return {text[i : i + 2] for i in range(max(0, len(text) - 1))}

            rows = rows[:200]
            features = {r["id"]: grams(r["body"]) for r in rows}
            for i, a in enumerate(rows):
                for b in rows[i + 1 :]:
                    x, y = features[a["id"]], features[b["id"]]
                    score = len(x & y) / len(x | y) if x | y else 0
                    if score >= 0.65:
                        left, right = sorted((str(a["id"]), str(b["id"])))
                        items.append(
                            {
                                "candidate_id": left,
                                "other_id": right,
                                "titles": [a["title"], b["title"]],
                                "bodies": [a["body"], b["body"]],
                                "similarity": round(score, 3),
                                "decision": decision_map.get((left, right)),
                            }
                        )
            return {
                "items": sorted(items, key=lambda x: -x["similarity"])[:100],
                "method": "character-bigram-jaccard",
                "scope": "latest-200-private-drafts",
                "limited": len(rows) >= 200,
            }

    def decide_duplicate(self, session, wid, bid, left, right, decision):
        if left == right or decision not in ("duplicate", "keep-both"):
            raise PlatformError(422, "INVALID_DECISION", "无效去重决定")
        left, right = sorted((str(left), str(right)))
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            c.execute("SELECT brainhub.lock_accessible_workspace(%s)", (wid,))
            rows = c.execute(
                "SELECT id FROM brainhub.knowledge_revisions WHERE workspace_id=%s AND book_id=%s AND created_by=%s AND id=ANY(%s::uuid[]) AND status IN ('draft','review')",
                (wid, bid, actor, [left, right]),
            ).fetchall()
            if len(rows) != 2:
                raise not_found()
            c.execute(
                "INSERT INTO brainhub.book_duplicate_decisions(workspace_id,book_id,user_id,candidate_id,other_id,decision) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(user_id,candidate_id,other_id) DO UPDATE SET decision=excluded.decision,updated_at=now()",
                (wid, bid, actor, left, right, decision),
            )
            self._audit(c, wid, actor, "book.duplicate." + decision, left)
            return {"decision": decision, "deleted": False}
