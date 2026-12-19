"""Explicit privileged setup. Never run on import or during API startup."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import os
from importlib.resources import files
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from brainhub.api.contracts import UserRole
from brainhub.platform.security import hash_password


def migration_sources() -> list[tuple[int, str]]:
    root = files("brainhub.platform").joinpath("migrations")
    sources = []
    for resource in sorted(root.iterdir(), key=lambda item: item.name):
        if not resource.name.endswith(".sql"):
            continue
        try:
            version = int(resource.name.split("_", 1)[0])
        except (IndexError, ValueError):
            continue
        sources.append(
            (
                version,
                resource.read_text(encoding="utf-8-sig").replace("\r\n", "\n"),
            )
        )
    if not sources or sources[0][0] != 1:
        raise RuntimeError("identity migration 0001 is missing")
    return sources


def migration_source() -> str:
    """Compatibility helper used by migration contract tests and operators."""
    return dict(migration_sources())[1]


def migrate(dsn: str) -> bool:
    migrations = migration_sources()
    with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=5) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(824093105)")
        exists = conn.execute(
            "SELECT to_regclass('brainhub.schema_migrations') AS table_name"
        ).fetchone()["table_name"]
        applied = {}
        if exists:
            applied = {
                row["version"]: row["checksum"]
                for row in conn.execute(
                    "SELECT version,checksum FROM brainhub.schema_migrations ORDER BY version"
                ).fetchall()
            }
        changed = False
        for version, source in migrations:
            checksum = hashlib.sha256(source.encode("utf-8")).hexdigest()
            if version in applied:
                if applied[version] != checksum:
                    raise RuntimeError("migration history mismatch")
                continue
            if version != 1 and not applied:
                raise RuntimeError("migration history is incomplete")
            conn.execute(source, prepare=False)
            conn.execute(
                "INSERT INTO brainhub.schema_migrations(version,checksum) VALUES(%s,%s)",
                (version, checksum),
            )
            changed = True
            applied[version] = checksum
        return changed


def provision_user(dsn: str, login_name: str, password: str, roles: set[UserRole]) -> dict:
    """Privileged invitation bootstrap, not a public registration endpoint."""
    import re

    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{2,63}", login_name) or not roles:
        raise ValueError("invalid login or roles")
    password_hash = hash_password(password)
    user_id, workspace_id = uuid4(), uuid4()
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        conn.execute("SET LOCAL ROLE brainhub_owner")
        conn.execute(
            "INSERT INTO brainhub.users(id,login_name,password_hash,status) VALUES(%s,%s,%s,'active')",
            (user_id, login_name, password_hash),
        )
        for role in sorted(roles):
            conn.execute(
                "INSERT INTO brainhub.user_roles(user_id,role_code) VALUES(%s,%s)",
                (user_id, role.value),
            )
        if UserRole.USER in roles:
            conn.execute(
                "INSERT INTO brainhub.workspaces(id,owner_user_id,name) VALUES(%s,%s,%s)",
                (workspace_id, user_id, "我的空间"),
            )
            conn.execute(
                "INSERT INTO brainhub.memberships(workspace_id,user_id,role) VALUES(%s,%s,'owner')",
                (workspace_id, user_id),
            )
        conn.execute(
            """INSERT INTO brainhub.auth_events(id,actor_id,action,request_id)
               VALUES(%s,%s,'provisioned','offline_bootstrap')""",
            (uuid4(), user_id),
        )
    return {
        "user_id": str(user_id),
        "workspace_id": str(workspace_id) if UserRole.USER in roles else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Explicit PostgreSQL platform setup")
    parser.add_argument("command", choices=("migrate", "provision-user"))
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument("--login")
    parser.add_argument("--roles", default="user")
    args = parser.parse_args()
    if not args.confirm:
        parser.error("--confirm is required; setup never runs automatically")
    dsn = os.environ.get("BRAINHUB_MIGRATION_DSN", "")
    if not dsn:
        parser.error("BRAINHUB_MIGRATION_DSN must be set locally")
    try:
        if args.command == "migrate":
            migrate(dsn)
        else:
            roles = {UserRole(value) for value in args.roles.split(",")}
            password = getpass.getpass("New password (not logged): ")
            if password != getpass.getpass("Confirm password: "):
                raise ValueError("password mismatch")
            provision_user(dsn, args.login or "", password, roles)
    except Exception:
        # Never print driver exceptions, connection strings, SQL or password values.
        print("Setup failed. Check configuration and authorized local diagnostics.")
        return 1
    print("Setup completed; no secrets are displayed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
