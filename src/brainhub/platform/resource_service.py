"""Authorized book, upload and task operations."""

from __future__ import annotations
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from psycopg.types.json import Jsonb
from brainhub.platform.db import transaction
from brainhub.platform.errors import PlatformError, not_found
from brainhub.platform.storage import Storage, MAX_OBJECT, configured_storage


class ResourceService:
    def __init__(self, settings, storage: Storage | None = None):
        self.settings, self.storage = settings, storage or configured_storage()

    def _identity(self, conn, session_hash):
        actor_id = conn.execute("SELECT brainhub.actor_id() AS id").fetchone()["id"]
        if actor_id is None:
            raise PlatformError(401, "UNAUTHENTICATED", "Authentication required")
        roles = [
            r["role"]
            for r in conn.execute("SELECT brainhub.actor_roles() AS role ORDER BY role").fetchall()
        ]
        if "user" not in roles:
            raise PlatformError(403, "FORBIDDEN", "User role required")
        return actor_id, roles

    def _book(self, r):
        return {
            k: r[k]
            for k in (
                "id",
                "workspace_id",
                "owner_user_id",
                "title",
                "status",
                "version",
                "created_at",
                "updated_at",
            )
        }

    def create_book(self, session, wid, title, key=None):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            row = c.execute(
                "INSERT INTO brainhub.books(id,workspace_id,owner_user_id,title) VALUES(%s,%s,%s,%s) RETURNING id,workspace_id,owner_user_id,title,status,version,created_at,updated_at",
                (uuid4(), wid, actor, title),
            ).fetchone()
            self._audit(c, wid, actor, "book.created", row["id"])
            return self._book(row)

    def _ensure_workspace(self, c, actor, wid):
        if not c.execute(
            "SELECT 1 FROM brainhub.memberships WHERE workspace_id=%s AND user_id=%s AND status='active'",
            (wid, actor),
        ).fetchone():
            raise not_found()

    def list_books(self, session, wid, limit=20):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            rows = c.execute(
                "SELECT id,workspace_id,owner_user_id,title,status,version,created_at,updated_at FROM brainhub.books WHERE workspace_id=%s ORDER BY created_at DESC LIMIT %s",
                (wid, limit),
            ).fetchall()
            return {"items": [self._book(x) for x in rows], "next_cursor": None}

    def get_book(self, session, wid, bid):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            r = c.execute(
                "SELECT id,workspace_id,owner_user_id,title,status,version,created_at,updated_at FROM brainhub.books WHERE workspace_id=%s AND id=%s",
                (wid, bid),
            ).fetchone()
            if not r:
                raise not_found()
            return self._book(r)

    def create_upload(self, session, wid, bid, filename, content_type, size, sha256_hex):
        from pathlib import Path

        if (
            Path(filename).suffix.lower() not in {".pdf", ".docx", ".md", ".txt"}
            or "/" in filename
            or "\\" in filename
        ):
            raise PlatformError(
                422, "UNSUPPORTED_FORMAT", "Use a PDF, DOCX, Markdown or text filename"
            )
        if size is not None and not 0 < size <= MAX_OBJECT:
            raise PlatformError(422, "UPLOAD_SIZE_LIMIT", "Maximum document size is 32 MiB")
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            if not c.execute(
                "SELECT 1 FROM brainhub.books WHERE workspace_id=%s AND id=%s AND status='active'",
                (wid, bid),
            ).fetchone():
                raise not_found()
            uid = uuid4()
            target = self.storage.create_upload_target(wid, bid, uid, filename)
            expires = datetime.now(timezone.utc) + timedelta(hours=2)
            r = c.execute(
                "INSERT INTO brainhub.upload_sessions(id,workspace_id,book_id,created_by,status,filename,content_type,expected_size,expected_sha256,object_key,expires_at) VALUES(%s,%s,%s,%s,'uploading',%s,%s,%s,%s,%s,%s) RETURNING *",
                (
                    uid,
                    wid,
                    bid,
                    actor,
                    filename,
                    content_type,
                    size,
                    sha256_hex,
                    target.object_key,
                    expires,
                ),
            ).fetchone()
            self._audit(c, wid, actor, "upload.created", uid)
            return {
                "id": r["id"],
                "book_id": r["book_id"],
                "status": r["status"],
                "filename": r["filename"],
                "upload_url": f"/api/v1/workspaces/{wid}/uploads/{uid}/content",
                "expires_at": r["expires_at"],
            }

    def get_upload(self, session, wid, uid):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            r = c.execute(
                "SELECT id,book_id,status,filename,content_type,expected_size,expected_sha256,expires_at FROM brainhub.upload_sessions WHERE workspace_id=%s AND id=%s AND created_by=%s",
                (wid, uid, actor),
            ).fetchone()
            if not r:
                raise not_found()
            return dict(r)

    def cancel_upload(self, session, wid, uid):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            r = c.execute(
                "UPDATE brainhub.upload_sessions SET status='cancelled',updated_at=now() WHERE workspace_id=%s AND id=%s AND created_by=%s AND status IN ('initiated','uploading','verifying') RETURNING id,status",
                (wid, uid, actor),
            ).fetchone()
            if not r:
                raise not_found()
            self._audit(c, wid, actor, "upload.cancelled", uid)
            return dict(r)

    def put_upload_content(self, session, wid, uid, content: bytes):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            row = c.execute(
                "SELECT object_key, status, created_by, expires_at, expected_size FROM brainhub.upload_sessions WHERE workspace_id=%s AND id=%s FOR UPDATE",
                (wid, uid),
            ).fetchone()
            if not row or row["created_by"] != actor:
                raise not_found()
            if row["status"] not in ("initiated", "uploading"):
                raise PlatformError(409, "UPLOAD_NOT_WRITABLE", "Upload is not writable")
            if row["expires_at"] < datetime.now(timezone.utc):
                raise PlatformError(409, "UPLOAD_EXPIRED", "Upload expired")
            if (
                not content
                or len(content) > MAX_OBJECT
                or (row["expected_size"] and len(content) != row["expected_size"])
            ):
                raise PlatformError(422, "UPLOAD_SIZE_MISMATCH", "Invalid object size")
            digest = self.storage.put_bytes(row["object_key"], content)
            c.execute(
                "UPDATE brainhub.upload_sessions SET status='verifying', updated_at=now() WHERE id=%s",
                (uid,),
            )
            return {"id": uid, "status": "verifying", "size_bytes": len(content), "sha256": digest}

    def complete_upload(self, session, wid, uid):
        from brainhub.worker.processing import parse_source

        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            r = c.execute(
                "SELECT * FROM brainhub.upload_sessions WHERE workspace_id=%s AND id=%s FOR UPDATE",
                (wid, uid),
            ).fetchone()
            if not r or r["created_by"] != actor:
                raise not_found()
            if r["status"] == "verified":
                f = c.execute(
                    "SELECT id,sha256,size_bytes FROM brainhub.book_files WHERE workspace_id=%s AND upload_session_id=%s",
                    (wid, uid),
                ).fetchone()
                return {
                    "id": uid,
                    "status": "verified",
                    "file_id": f["id"],
                    "sha256": f["sha256"],
                    "size_bytes": f["size_bytes"],
                }
            if r["expires_at"] < datetime.now(timezone.utc):
                raise PlatformError(409, "UPLOAD_EXPIRED", "Upload expired")
            if r["status"] != "verifying":
                raise PlatformError(409, "UPLOAD_NOT_COMPLETABLE", "Upload is not ready")
            try:
                measured = self.storage.head(r["object_key"])
            except (FileNotFoundError, OSError, ValueError):
                raise PlatformError(
                    422, "UPLOAD_OBJECT_MISSING", "Upload object unavailable"
                ) from None
            size, digest = measured["size_bytes"], measured["sha256"]
            if (
                not 0 < size <= MAX_OBJECT
                or (r["expected_size"] and r["expected_size"] != size)
                or (r["expected_sha256"] and r["expected_sha256"] != digest)
            ):
                raise PlatformError(422, "UPLOAD_HASH_MISMATCH", "Upload verification failed")
            from brainhub.platform.scanning import ScanRejected, scan_upload

            try:
                scan = scan_upload(self.storage.read_bytes(r["object_key"]))
            except ScanRejected:
                raise PlatformError(
                    422, "QUARANTINE_FAILED", "Antivirus scan failed or unavailable"
                ) from None
            try:
                # Structural validation is additional to the configured virus scanner.
                parse_source(self.storage, dict(r, id=uid, sha256=digest))
            except Exception:
                raise PlatformError(
                    422, "STRUCTURAL_CHECK_FAILED", "Invalid or unsupported document"
                ) from None
            key = self.storage.promote(r["object_key"])
            existing = c.execute(
                "SELECT id FROM brainhub.book_files WHERE workspace_id=%s AND book_id=%s AND sha256=%s",
                (wid, r["book_id"], digest),
            ).fetchone()
            if existing:
                raise PlatformError(409, "DUPLICATE_FILE", "This book already contains this file")
            fid = uuid4()
            c.execute(
                "INSERT INTO brainhub.book_files(id,book_id,workspace_id,upload_session_id,object_key,sha256,size_bytes,content_type,quarantine_status,scan_report) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'passed',%s)",
                (fid, r["book_id"], wid, uid, key, digest, size, r["content_type"], Jsonb(scan)),
            )
            c.execute(
                "UPDATE brainhub.upload_sessions SET status='verified',updated_at=now() WHERE id=%s",
                (uid,),
            )
            self._audit(c, wid, actor, "upload.verified", uid)
            return {
                "id": uid,
                "status": "verified",
                "file_id": fid,
                "sha256": digest,
                "size_bytes": size,
                "validation": "clamav+structural-v1"
                if scan["status"] == "clean"
                else "structural-local-v1",
            }

    def create_task(self, session, wid, bid, kind, payload=None, model_backend=None, document_sha256=None, cloud_consent=False):
        if payload:
            raise PlatformError(422, "INVALID_TASK_INPUT", "Task inputs are selected by the server")
        if kind == "distill" and model_backend is None and os.environ.get("BRAINHUB_DISTILLATION_BACKEND") == "authorized-cloud":
            raise PlatformError(422, "MODEL_SELECTION_REQUIRED", "请选择模型并确认资料处理范围")
        if model_backend not in {None, "local-ollama", "authorized-cloud"}:
            raise PlatformError(422, "INVALID_MODEL_BACKEND", "Choose local or cloud")
        if model_backend == "authorized-cloud" and not cloud_consent:
            raise PlatformError(422, "CLOUD_CONSENT_REQUIRED", "请明确确认本书的云端处理授权")
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            if not c.execute(
                "SELECT 1 FROM brainhub.books WHERE workspace_id=%s AND id=%s AND status='active' FOR UPDATE",
                (wid, bid),
            ).fetchone():
                raise not_found()
            if kind == "parse":
                source = c.execute(
                    "SELECT id FROM brainhub.book_files WHERE workspace_id=%s AND book_id=%s AND quarantine_status='passed' ORDER BY created_at DESC,id LIMIT 1",
                    (wid, bid),
                ).fetchone()
                if not source:
                    raise PlatformError(
                        409, "VERIFIED_SOURCE_REQUIRED", "Upload a verified source first"
                    )
                inputs = {"file_id": str(source["id"])}
            elif kind == "distill":
                source = c.execute(
                    "SELECT id,content_sha256 FROM brainhub.parsed_documents WHERE workspace_id=%s AND book_id=%s ORDER BY created_at DESC,id DESC LIMIT 1",
                    (wid, bid),
                ).fetchone()
                if not source:
                    raise PlatformError(409, "PARSE_REQUIRED", "Parse this book first")
                inputs = {"document_id": str(source["id"])}
                if model_backend is not None:
                    inputs["model_backend"] = model_backend
                if model_backend == "authorized-cloud":
                    if source["content_sha256"] != document_sha256:
                        raise PlatformError(409, "DOCUMENT_CHANGED", "书籍解析版本已改变，请重新确认授权")
                    policy = c.execute("SELECT brainhub.model_policy(%s) AS data", (wid,)).fetchone()["data"]
                    if not policy["cloud_enabled"]:
                        raise PlatformError(403, "CLOUD_WORKSPACE_DISABLED", "管理员或运维尚未允许此空间使用云模型")
            else:
                raise PlatformError(422, "INVALID_TASK_KIND", "Unknown task kind")
            previous = c.execute(
                "SELECT * FROM brainhub.tasks WHERE workspace_id=%s AND book_id=%s AND created_by=%s AND kind=%s AND payload=%s AND status IN ('queued','running') ORDER BY created_at LIMIT 1",
                (wid, bid, actor, kind, Jsonb(inputs)),
            ).fetchone()
            if previous:
                return dict(previous)
            tid = uuid4()
            row = c.execute(
                "INSERT INTO brainhub.tasks(id,workspace_id,book_id,created_by,kind,payload) VALUES(%s,%s,%s,%s,%s,%s) RETURNING *",
                (tid, wid, bid, actor, kind, Jsonb(inputs)),
            ).fetchone()
            if kind == "distill" and model_backend == "authorized-cloud":
                c.execute("SELECT brainhub.grant_task_cloud(%s,%s)", (tid, document_sha256))
            self._event(c, wid, tid, "queued", 0, "queued")
            self._audit(c, wid, actor, "task.created", tid)
            return dict(row)

    def get_task(self, session, wid, tid):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            r = c.execute(
                "SELECT * FROM brainhub.tasks WHERE workspace_id=%s AND id=%s", (wid, tid)
            ).fetchone()
            if not r:
                raise not_found()
            result = dict(r)
            if r["kind"] == "distill":
                coverage = c.execute(
                    """SELECT batch_index,result FROM brainhub.distillation_runs
                    WHERE task_id=%s AND workspace_id=%s ORDER BY batch_index DESC LIMIT 1""",
                    (tid, wid),
                ).fetchone()
                if coverage and coverage["result"].get("scheduler") == "document-chunk-batches-v1":
                    saved = coverage["result"]
                    result["coverage"] = {
                        key: saved[key]
                        for key in (
                            "scheduler",
                            "chunks_total",
                            "chunks_processed",
                            "batches_total",
                            "coverage",
                            "quality_status",
                        )
                    }
                    result["coverage"]["batches_completed"] = coverage["batch_index"] + 1
                else:
                    result["coverage"] = {
                        "coverage": "not-recorded",
                        "quality_status": "not-evaluated",
                    }
                runs = c.execute(
                    """SELECT batch_index,result,created_at FROM brainhub.distillation_runs
                    WHERE workspace_id=%s AND task_id=%s ORDER BY batch_index DESC LIMIT 20""",
                    (wid, tid),
                ).fetchall()
                result["coverage"]["candidates_total"] = c.execute(
                    """SELECT count(*) AS n FROM brainhub.knowledge_revisions r
                    JOIN brainhub.distillation_runs dr ON dr.id=r.distillation_run_id
                    AND dr.workspace_id=r.workspace_id
                    WHERE r.workspace_id=%s AND dr.task_id=%s AND r.created_by=%s""",
                    (wid, tid, actor),
                ).fetchone()["n"]
                result["coverage"]["recent_batches"] = [
                    {"batch_index": run["batch_index"], "created_at": run["created_at"],
                     **{key: run["result"].get(key) for key in (
                         "chunk_start", "chunk_end", "count", "skipped_source_indices",
                         "skip_reason", "prompt_tokens", "completion_tokens")}}
                    for run in runs
                ]
            return result

    def list_tasks(self, session, wid, limit=50):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            return {
                "items": [
                    dict(x)
                    for x in c.execute(
                        "SELECT * FROM brainhub.tasks WHERE workspace_id=%s ORDER BY created_at DESC LIMIT %s",
                        (wid, limit),
                    ).fetchall()
                ],
                "next_cursor": None,
            }

    def cancel_task(self, session, wid, tid):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            r = c.execute(
                "UPDATE brainhub.tasks SET cancel_requested=true, status=CASE WHEN status='queued' THEN 'cancelled' ELSE status END, finished_at=CASE WHEN status='queued' THEN now() ELSE finished_at END, updated_at=now() WHERE workspace_id=%s AND id=%s AND status IN ('queued','running') RETURNING *",
                (wid, tid),
            ).fetchone()
            if not r:
                raise not_found()
            if r["status"] == "cancelled":
                self._event(c, wid, tid, "cancelled", r["progress"], "cancelled")
            self._audit(c, wid, actor, "task.cancel_requested", tid)
            return dict(r)

    def retry_task(self, session, wid, tid):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            r = c.execute(
                "UPDATE brainhub.tasks SET status='queued',attempt=0,cancel_requested=false,error_code=NULL,finished_at=NULL,lease_token=NULL,leased_by=NULL,lease_expires_at=NULL,available_at=now(),updated_at=now() WHERE workspace_id=%s AND id=%s AND status IN ('failed','cancelled') RETURNING *",
                (wid, tid),
            ).fetchone()
            if not r:
                raise PlatformError(409, "TASK_NOT_RETRYABLE", "Task is not retryable")
            self._event(c, wid, tid, "queued", r["progress"], "queued")
            self._audit(c, wid, actor, "task.retried", tid)
            return dict(r)

    def events(self, session, wid, tid, after=0):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            if not c.execute(
                "SELECT id FROM brainhub.tasks WHERE workspace_id=%s AND id=%s AND created_by=%s",
                (wid, tid, actor),
            ).fetchone():
                raise not_found()
            return [
                dict(x)
                for x in c.execute(
                    "SELECT sequence,event_type,progress,message_code,created_at FROM brainhub.task_events WHERE workspace_id=%s AND task_id=%s AND sequence>%s ORDER BY sequence LIMIT 200",
                    (wid, tid, after),
                ).fetchall()
            ]

    def candidates(self, session, wid, task_id=None, offset=0):
        if task_id is not None:
            self.get_task(session, wid, task_id)
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            rows = c.execute(
                "SELECT r.id,r.book_id,r.title,r.body,r.status,r.version,r.created_at,dr.task_id,dr.batch_index,dr.result AS generation FROM brainhub.knowledge_revisions r LEFT JOIN brainhub.distillation_runs dr ON dr.id=r.distillation_run_id AND dr.workspace_id=r.workspace_id WHERE r.workspace_id=%s AND r.created_by=%s AND (%s::uuid IS NULL OR dr.task_id=%s) ORDER BY r.created_at DESC,r.id LIMIT 101 OFFSET %s",
                (wid, actor, task_id, task_id, offset),
            ).fetchall()
            more = len(rows) > 100
            rows = rows[:100]
            evidence_by_revision = {row["id"]: [] for row in rows}
            if rows:
                evidence_rows = c.execute(
                    """SELECT e.revision_id,e.quote,e.content_sha256,ch.locator
                    FROM brainhub.revision_evidence e JOIN brainhub.parsed_chunks ch
                    ON ch.id=e.chunk_id AND ch.workspace_id=e.workspace_id
                    WHERE e.workspace_id=%s AND e.revision_id=ANY(%s) ORDER BY e.id""",
                    (wid, list(evidence_by_revision)),
                ).fetchall()
                for evidence in evidence_rows:
                    evidence_by_revision[evidence.pop("revision_id")].append(evidence)
            for row in rows:
                row["evidence"] = evidence_by_revision[row["id"]]
            return {"items": rows, "next_cursor": str(offset + 100) if more else None}

    def _event(self, c, wid, tid, typ, progress, code):
        c.execute(
            "SELECT id FROM brainhub.tasks WHERE id=%s AND workspace_id=%s FOR UPDATE", (tid, wid)
        ).fetchone()
        seq = c.execute(
            "SELECT coalesce(max(sequence),0)+1 AS n FROM brainhub.task_events WHERE task_id=%s",
            (tid,),
        ).fetchone()["n"]
        c.execute(
            "INSERT INTO brainhub.task_events(id,task_id,workspace_id,sequence,event_type,progress,message_code) VALUES(%s,%s,%s,%s,%s,%s,%s)",
            (uuid4(), tid, wid, seq, typ, progress, code),
        )

    @staticmethod
    def _audit(c, wid, actor, action, resource_id, version=1):
        c.execute(
            "INSERT INTO brainhub.domain_events(id,workspace_id,actor_id,action,resource_id,resource_version) VALUES(%s,%s,%s,%s,%s,%s)",
            (uuid4(), wid, actor, action, resource_id, version),
        )
