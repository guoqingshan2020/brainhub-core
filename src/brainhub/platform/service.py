"""PostgreSQL authentication and a small, fully authorized Workspace slice."""

from __future__ import annotations

from uuid import UUID, uuid4


from brainhub.platform.db import transaction
from brainhub.platform.errors import PlatformError, not_found, unauthorized
from brainhub.platform.security import DUMMY_HASH, new_token, token_hash, verify_password
from brainhub.platform.settings import PlatformSettings


# Application scope is explicit even when RLS is present: neither layer alone is
# permission to read all rows. All values below remain bound SQL parameters.
WORKSPACE_SELECT = """SELECT w.id,w.name,w.type,w.status,w.version
    FROM brainhub.workspaces w
    WHERE %s::uuid IS NOT NULL AND w.status='active' AND %s
      AND EXISTS(SELECT 1 FROM brainhub.memberships m WHERE m.workspace_id=w.id
                 AND m.user_id=%s AND m.status='active')"""


def workspace_scope(actor_id, roles):
    return actor_id, "user" in roles, actor_id


class PlatformService:
    def __init__(self, settings: PlatformSettings):
        self.settings = settings

    def login(self, login_name: str, password: str, request_id: str) -> dict:
        result = None
        with transaction(self.settings.auth_dsn, "auth") as conn:
            row = conn.execute(
                """SELECT id,password_hash,status,failed_attempts,
                   coalesce(locked_until > now(),false) AS throttled,
                   coalesce(locked_until <= now(),false) AS cooldown_finished
                   FROM brainhub.users WHERE login_name=%s FOR UPDATE""",
                (login_name,),
            ).fetchone()
            eligible = row and row["status"] == "active" and not row["throttled"]
            valid = verify_password(password, row["password_hash"] if eligible else DUMMY_HASH)
            if eligible and valid:
                token = new_token()
                expiry = conn.execute(
                    """INSERT INTO brainhub.sessions(token_hash,user_id,expires_at)
                       VALUES (%s,%s,now() + %s * interval '1 second') RETURNING expires_at""",
                    (token_hash(token), row["id"], self.settings.session_seconds),
                ).fetchone()["expires_at"]
                conn.execute(
                    "UPDATE brainhub.users SET failed_attempts=0,locked_until=NULL WHERE id=%s",
                    (row["id"],),
                )
                result = {"access_token": token, "token_type": "bearer", "expires_at": expiry}
            elif eligible:
                failures = 1 if row["cooldown_finished"] else row["failed_attempts"] + 1
                conn.execute(
                    """UPDATE brainhub.users SET failed_attempts=%s,
                       locked_until=CASE WHEN %s >= 5 THEN now()+interval '15 minutes'
                                         ELSE NULL END WHERE id=%s""",
                    (failures, failures, row["id"]),
                )
            conn.execute(
                """INSERT INTO brainhub.auth_events(id,actor_id,action,request_id)
                   VALUES (%s,%s,%s,%s)""",
                (
                    uuid4(),
                    row["id"] if row else None,
                    "login_succeeded" if result else "login_failed",
                    request_id,
                ),
            )
        # Failed-attempt counters and audit must commit before returning 401.
        if result is None:
            raise unauthorized()
        return result

    @staticmethod
    def _actor(conn) -> tuple[UUID, list[str]]:
        actor_id = conn.execute("SELECT brainhub.actor_id() AS id").fetchone()["id"]
        if actor_id is None:
            raise unauthorized()
        roles = [
            r["role"]
            for r in conn.execute("SELECT brainhub.actor_roles() AS role ORDER BY role").fetchall()
        ]
        return actor_id, roles

    @staticmethod
    def _workspace(row: dict) -> dict:
        return {
            "id": str(row["id"]),
            "name": row["name"],
            "type": row["type"],
            "status": row["status"],
            "version": row["version"],
        }

    def me(self, session_hash: str) -> dict:
        with transaction(self.settings.business_dsn, "app", session_hash) as conn:
            actor_id, roles = self._actor(conn)
            spaces = conn.execute(
                WORKSPACE_SELECT + " ORDER BY w.id", workspace_scope(actor_id, roles)
            ).fetchall()
            return {
                "user_id": str(actor_id),
                "roles": roles,
                "workspace_ids": [str(s["id"]) for s in spaces],
            }

    def logout(self, session_hash: str, request_id: str) -> None:
        # Idempotent revoke; token owner is resolved from its hash, never a body user_id.
        with transaction(self.settings.auth_dsn, "auth") as conn:
            row = conn.execute(
                """UPDATE brainhub.sessions SET revoked_at=now()
                   WHERE token_hash=%s AND revoked_at IS NULL RETURNING user_id""",
                (session_hash,),
            ).fetchone()
            if row:
                conn.execute(
                    """INSERT INTO brainhub.auth_events(id,actor_id,action,request_id)
                       VALUES(%s,%s,'logout',%s)""",
                    (uuid4(), row["user_id"], request_id),
                )

    def workspaces(self, session_hash: str, limit: int, cursor: UUID | None) -> dict:
        with transaction(self.settings.business_dsn, "app", session_hash) as conn:
            actor_id, roles = self._actor(conn)
            rows = conn.execute(
                WORKSPACE_SELECT
                + " AND (%s::uuid IS NULL OR w.id>%s::uuid) ORDER BY w.id LIMIT %s",
                (*workspace_scope(actor_id, roles), cursor, cursor, limit + 1),
            ).fetchall()
            return {
                "items": [self._workspace(r) for r in rows[:limit]],
                "next_cursor": str(rows[limit - 1]["id"]) if len(rows) > limit else None,
            }

    def workspace(self, session_hash: str, workspace_id: UUID) -> dict:
        with transaction(self.settings.business_dsn, "app", session_hash) as conn:
            actor_id, roles = self._actor(conn)
            row = conn.execute(
                WORKSPACE_SELECT + " AND w.id=%s",
                (*workspace_scope(actor_id, roles), workspace_id),
            ).fetchone()
            if row is None:
                raise not_found()
            return self._workspace(row)

    def rename_workspace(
        self,
        session_hash: str,
        workspace_id: UUID,
        name: str,
        expected_version: int,
        key: str,
        request_id: str,
    ) -> dict:
        raise PlatformError(403, "FORBIDDEN", "Workspace metadata is managed by admin or ops")

    def password_state(self, session_hash):
        with transaction(self.settings.business_dsn, "app", session_hash) as conn:
            self._actor(conn)
            return conn.execute("SELECT brainhub.identity_state() AS data").fetchone()["data"]

    def change_password(self, session_hash, current_password, new_password):
        from brainhub.platform.security import hash_password
        with transaction(self.settings.auth_dsn, "auth") as conn:
            row = conn.execute(
                "SELECT u.password_hash FROM brainhub.users u JOIN brainhub.sessions s ON s.user_id=u.id "
                "WHERE s.token_hash=%s AND s.revoked_at IS NULL AND s.expires_at>now() AND u.status='active'",
                (session_hash,),
            ).fetchone()
            if not row:
                raise unauthorized()
            if not verify_password(current_password, row["password_hash"]):
                raise PlatformError(403, "PASSWORD_INVALID", "Current password is incorrect")
            if verify_password(new_password, row["password_hash"]):
                raise PlatformError(422, "PASSWORD_UNCHANGED", "Choose a different password")
            changed = conn.execute("SELECT brainhub.change_own_password(%s,%s,%s) AS changed",
                (session_hash, row["password_hash"], hash_password(new_password))).fetchone()["changed"]
            if not changed:
                raise PlatformError(409, "PASSWORD_CONFLICT", "Credentials changed; sign in again")
