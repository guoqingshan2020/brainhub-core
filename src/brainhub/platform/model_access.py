"""Explicit workspace and document-bound cloud consent. Never calls a model."""
import psycopg

from brainhub.platform.db import transaction
from brainhub.platform.errors import PlatformError
from brainhub.platform.resource_service import ResourceService
from brainhub.platform.service import PlatformService


class ModelAccessService(ResourceService):
    def policy(self, session, wid, enabled=None):
        try:
            with transaction(self.settings.business_dsn, "app", session) as c:
                _, roles = PlatformService._actor(c)
                if enabled is not None and not {"admin", "ops"} & set(roles):
                    raise PlatformError(403, "FORBIDDEN", "Admin or ops required")
                return c.execute("SELECT brainhub.model_policy(%s,%s) AS data", (wid, enabled)).fetchone()["data"]
        except psycopg.errors.InsufficientPrivilege:
            raise PlatformError(403, "FORBIDDEN", "Workspace model access denied") from None

    def options(self, session, wid, bid):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            row = c.execute("SELECT d.id,d.content_sha256 FROM brainhub.parsed_documents d WHERE workspace_id=%s AND book_id=%s ORDER BY created_at DESC,id DESC LIMIT 1", (wid, bid)).fetchone()
            if not row:
                raise PlatformError(409, "PARSE_REQUIRED", "请先完成书籍解析")
            policy = c.execute("SELECT brainhub.model_policy(%s) AS data", (wid,)).fetchone()["data"]
            chunks = c.execute("SELECT count(*) AS n FROM brainhub.parsed_chunks WHERE workspace_id=%s AND document_id=%s", (wid, row["id"])).fetchone()["n"]
            quota = c.execute("SELECT daily_model_tokens FROM brainhub.workspace_quotas WHERE workspace_id=%s", (wid,)).fetchone()
            used = c.execute("SELECT coalesce(sum(tokens),0) AS n FROM brainhub.model_reservations WHERE workspace_id=%s AND created_at>=date_trunc('day',now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'", (wid,)).fetchone()["n"]
            batches = (chunks + 5) // 6
            return {**policy, "document_sha256": row["content_sha256"], "local_model": "server-configured",
                    "chunks_total": chunks, "batches_total": batches, "reservation_tokens_total": batches * 9728,
                    "daily_token_limit": quota["daily_model_tokens"] if quota else 100000,
                    "today_reserved_tokens": used}

    def revoke(self, session, wid, tid):
        self.get_task(session, wid, tid)
        with transaction(self.settings.business_dsn, "app", session) as c:
            c.execute("SELECT brainhub.revoke_task_cloud(%s)", (tid,))
