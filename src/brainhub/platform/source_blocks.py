"""Bounded block inspection and queued immutable corrections, within workspace RLS."""

from uuid import uuid4
from psycopg.types.json import Jsonb

from brainhub.parsers.corrections import validate_changes
from brainhub.platform.book_workbench import effective_structure

from brainhub.platform.db import transaction
from brainhub.platform.errors import PlatformError, not_found
from brainhub.platform.resource_service import ResourceService


def block_page(structure, offset=0, page=None, noise_only=False):
    if type(offset) is not int or not 0 <= offset <= 50000:
        raise PlatformError(422, "INVALID_BLOCK_OFFSET", "块分页范围无效")
    if page is not None and (type(page) is not int or not 1 <= page <= 1000):
        raise PlatformError(422, "INVALID_BLOCK_PAGE", "物理页范围无效")
    if structure.get("source_blocks_version") != "source-blocks-v1":
        raise PlatformError(
            409,
            "SOURCE_BLOCKS_UNAVAILABLE",
            "旧快照未保存完整原始块，请显式重新解析；不能用片段冒充",
        )
    blocks = [
        b
        for b in structure["source_blocks"]
        if (page is None or b["locator"].get("page_start") == page)
        and (not noise_only or b["locator"].get("excluded_from_distillation") is True)
    ]
    items = []
    budget = 24000
    for block in blocks[offset : offset + 20]:
        text = block["text"][: min(4000, budget)]
        if not text:
            break
        budget -= len(text)
        # Table arrays may be large and describe more than the text preview.
        locator = {k: v for k, v in block["locator"].items() if k != "table_cells"}
        items.append(
            {
                "id": block["id"],
                "sha256": block["sha256"],
                "text": text,
                "text_length": len(block["text"]),
                "truncated": len(text) < len(block["text"]),
                "locator": locator,
            }
        )
    end = offset + len(items)
    return {
        "items": items,
        "total": len(blocks),
        "next_offset": end if end < len(blocks) else None,
        "read_only": True,
    }


class SourceBlocksService(ResourceService):
    def list(self, session, wid, bid, document_id, offset=0, page=None, noise_only=False):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            doc = c.execute(
                "SELECT structure FROM brainhub.parsed_documents WHERE id=%s AND workspace_id=%s AND book_id=%s",
                (document_id, wid, bid),
            ).fetchone()
            if not doc:
                raise not_found()
            return {
                "document_id": document_id,
                **block_page(doc["structure"], offset, page, noise_only),
            }

    def correct(self, session, wid, bid, document_id, expected_structure_version, changes, reason):
        reason = reason.strip()
        if not 1 <= len(reason) <= 200:
            raise PlatformError(422, "INVALID_CORRECTION_REASON", "请填写1–200字校正原因")
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            c.execute("SELECT brainhub.lock_accessible_workspace(%s)", (wid,))
            if not c.execute(
                "SELECT id FROM brainhub.books WHERE id=%s AND workspace_id=%s AND status='active'",
                (bid, wid),
            ).fetchone():
                raise not_found()
            c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,32))", (str(bid),))
            doc = c.execute(
                "SELECT id,workspace_id,structure,source_file_id FROM brainhub.parsed_documents WHERE workspace_id=%s AND book_id=%s ORDER BY created_at DESC,id DESC LIMIT 1",
                (wid, bid),
            ).fetchone()
            if not doc:
                raise not_found()
            if str(doc["id"]) != str(document_id):
                raise PlatformError(409, "DOCUMENT_CHANGED", "解析版本已改变，请重新加载后校正")
            c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,22))", (str(document_id),))
            version, _ = effective_structure(c, doc)
            if version != expected_structure_version:
                raise PlatformError(409, "STRUCTURE_CHANGED", "章节已被修改，请重新加载后校正")
            try:
                clean = validate_changes(doc["structure"], changes)
            except ValueError as exc:
                raise PlatformError(422, str(exc), "原始块、哈希或纳入/排除决定无效") from None
            if c.execute(
                "SELECT id FROM brainhub.tasks WHERE workspace_id=%s AND book_id=%s AND payload->>'purpose'='source-block-correction' AND status IN ('queued','running') LIMIT 1",
                (wid, bid),
            ).fetchone():
                raise PlatformError(
                    409, "BLOCK_CORRECTION_PENDING", "已有校正任务，请等待完成后重新加载"
                )
            payload = {
                "purpose": "source-block-correction",
                "file_id": str(doc["source_file_id"]),
                "base_document_id": str(document_id),
                "structure_version": version,
                "changes": [{k: d[k] for k in ("block_id", "sha256", "included")} for d in clean],
                "reason": reason,
            }
            tid = uuid4()
            task = c.execute(
                "INSERT INTO brainhub.tasks(id,workspace_id,book_id,created_by,kind,payload) VALUES(%s,%s,%s,%s,'parse',%s) RETURNING *",
                (tid, wid, bid, actor, Jsonb(payload)),
            ).fetchone()
            self._event(c, wid, tid, "queued", 0, "queued")
            self._audit(c, wid, actor, "book.source_blocks.correction_requested", tid)
            return {"id": task["id"], "status": task["status"], "base_document_id": document_id}

    def history(self, session, wid, bid, offset=0):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            if not c.execute(
                "SELECT id FROM brainhub.books WHERE workspace_id=%s AND id=%s", (wid, bid)
            ).fetchone():
                raise not_found()
            rows = c.execute(
                """SELECT t.id,t.created_by,t.created_at,t.finished_at,t.status,t.error_code,t.payload,d.id AS document_id,d.created_at AS committed_at,
                d.structure->'block_correction' AS correction
                FROM brainhub.tasks t LEFT JOIN brainhub.parsed_documents d ON d.task_id=t.id AND d.workspace_id=t.workspace_id
                WHERE t.workspace_id=%s AND t.book_id=%s AND t.payload->>'purpose'='source-block-correction'
                ORDER BY t.created_at DESC,t.id DESC LIMIT 21 OFFSET %s""",
                (wid, bid, offset),
            ).fetchall()
            items = [
                {
                    "id": r["id"],
                    "actor_id": r["created_by"],
                    "created_at": r["created_at"],
                    "finished_at": r["finished_at"],
                    "committed_at": r["committed_at"],
                    "status": r["status"],
                    "error_code": r["error_code"],
                    "document_id": r["document_id"],
                    "base_document_id": r["payload"]["base_document_id"],
                    "reason": r["payload"]["reason"],
                    "changes": r["payload"]["changes"],
                    "revision": (r["correction"] or {}).get("revision"),
                }
                for r in rows[:20]
            ]
            return {"items": items, "next_offset": offset + 20 if len(rows) > 20 else None}
