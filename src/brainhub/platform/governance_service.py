"""Metadata-only governance entry points; no support impersonation or body access."""

from brainhub.platform.db import transaction
from brainhub.platform.errors import PlatformError
from brainhub.platform.service import PlatformService


class GovernanceService:
    def __init__(self, settings):
        self.settings = settings

    def _read(self, session, roles, query, many=False):
        with transaction(self.settings.business_dsn, "app", session) as c:
            _, actual = PlatformService._actor(c)
            if not set(roles) & set(actual):
                raise PlatformError(403, "FORBIDDEN", "Required operational role is missing")
            result = c.execute(query)
            return (
                {"items": result.fetchall(), "next_cursor": None}
                if many
                else result.fetchone()["data"]
            )

    def overview(self, session):
        return self._read(session, {"admin", "ops"}, "SELECT brainhub.platform_overview() AS data")

    def tasks(self, session):
        return self._read(
            session, {"admin", "ops"}, "SELECT * FROM brainhub.operational_tasks()", True
        )

    def audit(self, session):
        return self._read(session, {"auditor"}, "SELECT * FROM brainhub.audit_metadata()", True)

    def users(self, session):
        return self.managed(session, "users")

    def approvals(self, session):
        return self._read(session, {"admin"}, "SELECT * FROM brainhub.governance_queue()", True)

    def health(self, session):
        data = self._read(session, {"admin", "ops"}, "SELECT brainhub.runtime_health() AS data")
        data["alerts"] = [
            code
            for code, present in (
                ("EXPIRED_WORKER_LEASE", data["expired_leases"] > 0),
                ("QUEUE_AGE", data["oldest_queued_seconds"] > 300),
                ("PROCESSING_FAILURE", data["failed_last_hour"] > 0),
                ("UNSCANNED_OBJECTS", data["unscanned_objects"] > 0),
            )
            if present
        ]
        return data

    def governance_events(self, session):
        return self._read(session, {"auditor"}, "SELECT * FROM brainhub.governance_audit()", True)

    def archive_gaps(self, session):
        return self._read(session, {"admin", "ops"}, "SELECT * FROM brainhub.archive_gaps()", True)

    def propose(self, session, target, action, payload, expected_version=None):
        from uuid import uuid4
        from psycopg.types.json import Jsonb
        import psycopg

        try:
            with transaction(self.settings.business_dsn, "app", session) as c:
                _, roles = PlatformService._actor(c)
                if "admin" not in roles:
                    raise PlatformError(403, "FORBIDDEN", "Admin role required")
                if expected_version is None:
                    statement = "SELECT brainhub.request_governance(%s,%s,%s,%s) AS id"
                    params = (uuid4(), target, action, Jsonb(payload))
                else:
                    statement = "SELECT brainhub.request_versioned_governance(%s,%s,%s,%s,%s) AS id"
                    params = (uuid4(), target, action, Jsonb(payload), expected_version)
                result = c.execute(statement, params).fetchone()
                return {"id": result["id"], "status": "pending", "version": 1}
        except psycopg.errors.InsufficientPrivilege:
            raise PlatformError(403, "FORBIDDEN", "Governance request forbidden") from None
        except psycopg.errors.SerializationFailure:
            raise PlatformError(409, "VERSION_CONFLICT", "Target metadata changed; refresh before proposing") from None
        except psycopg.Error:
            raise PlatformError(
                422, "INVALID_GOVERNANCE_REQUEST", "Target or governance payload invalid"
            ) from None

    def decide(self, session, request, version, decision):
        import psycopg

        try:
            with transaction(self.settings.business_dsn, "app", session) as c:
                _, roles = PlatformService._actor(c)
                if "admin" not in roles:
                    raise PlatformError(403, "FORBIDDEN", "Admin role required")
                return c.execute(
                    "SELECT brainhub.decide_governance(%s,%s,%s) AS data",
                    (request, version, decision),
                ).fetchone()["data"]
        except psycopg.errors.InsufficientPrivilege:
            raise PlatformError(
                403, "APPROVAL_FORBIDDEN", "Two independent authorized administrators required"
            ) from None
        except psycopg.Error:
            raise PlatformError(
                409, "APPROVAL_CONFLICT", "Request expired, stale or invalid"
            ) from None


    def managed(self, session, kind, wanted=None):
        from brainhub.platform.errors import not_found
        function = {"users": "managed_users", "workspaces": "managed_workspaces"}[kind]
        with transaction(self.settings.business_dsn, "app", session) as c:
            _, roles = PlatformService._actor(c)
            if not {"admin", "ops"} & set(roles):
                raise PlatformError(403, "FORBIDDEN", "Admin or ops role required")
            rows = c.execute("SELECT brainhub." + function + "(%s) AS data", (wanted,)).fetchall()
            items = [row["data"] for row in rows]
            if wanted is not None:
                if not items:
                    raise not_found()
                return items[0]
            return {"items": items, "next_cursor": None}

    def manage(self, session, target, action, payload, password=None, expected_version=None):
        from psycopg.types.json import Jsonb
        from brainhub.platform.security import hash_password
        import psycopg
        try:
            with transaction(self.settings.business_dsn, "app", session) as conn:
                _, roles = PlatformService._actor(conn)
                if not {"admin", "ops"} & set(roles):
                    raise PlatformError(403, "FORBIDDEN", "Admin or ops role required")
                encoded = hash_password(password) if password is not None else None
                return conn.execute("SELECT brainhub.manage_identity(%s,%s,%s,%s,%s) AS data",
                    (target, action, Jsonb(payload), encoded, expected_version)).fetchone()["data"]
        except psycopg.errors.InsufficientPrivilege:
            raise PlatformError(403, "FORBIDDEN", "Management forbidden or last administrator protected") from None
        except (psycopg.errors.SerializationFailure, psycopg.errors.UniqueViolation):
            raise PlatformError(409, "VERSION_CONFLICT", "Identity or workspace changed; refresh first") from None
        except psycopg.Error:
            raise PlatformError(422, "INVALID_MANAGEMENT_REQUEST", "Invalid account or workspace operation") from None
