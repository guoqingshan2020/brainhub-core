"""Explicit schema22->23 local upgrade with a full isolated restore drill.

Never starts workers, invokes models, prints credentials, or touches the Vault.
Backups and verification reports stay in the ignored local acceptance directory.
"""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from brainhub.platform.admin import migrate, migration_sources

DIRECTORY = Path(__file__).resolve().parents[1] / ".local/book-acceptance"
DOCKER = ["wsl", "-d", "DevHub-Ubuntu", "--", "docker", "exec"]
CONTAINER = "deploy-postgres-1"
NEW_TABLES = {"book_unit_reviews", "book_unit_review_events", "book_unit_merges", "book_merge_states"}


def versions(conn):
    return [row[0] for row in conn.execute(
        "SELECT version FROM brainhub.schema_migrations ORDER BY version")]


def fingerprints(conn):
    tables = [row[0] for row in conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname='brainhub' ORDER BY tablename")]
    result = {}
    for table in tables:
        digest, count = hashlib.sha256(), 0
        with conn.cursor(name="snapshot_" + uuid4().hex) as cursor:
            cursor.execute(sql.SQL(
                "SELECT md5(row_to_json(t)::text) FROM brainhub.{} t ORDER BY 1"
            ).format(sql.Identifier(table)))
            for row in cursor:
                digest.update(row[0].encode("ascii"))
                count += 1
        result[table] = {"count": count, "sha256": digest.hexdigest()}
    return result


def preserved(before, after):
    return all(after.get(key) == value for key, value in before.items()
               if key != "schema_migrations") and set(after) - set(before) == NEW_TABLES


def tool(arguments, data=None):
    command = DOCKER + (["-i"] if data is not None else []) + [CONTAINER] + arguments
    result = subprocess.run(command, input=data, capture_output=True, check=False, timeout=180)
    if result.returncode:
        raise RuntimeError("Local database utility failed; private diagnostics suppressed")
    return result.stdout


def main():
    if sys.argv[1:] != ["--confirm-local-schema23-upgrade"]:
        raise ValueError("Explicit schema23 confirmation required")
    if [v for v, _ in migration_sources()] != list(range(1, 24)):
        raise ValueError("This procedure is pinned to migrations 1 through 23")
    state = json.loads((DIRECTORY / "state.json").read_text(encoding="utf-8"))
    dsn = state["admin_dsn"]
    info = conninfo_to_dict(dsn)
    database = info.get("dbname", "")
    if (info.get("host") not in {"127.0.0.1", "localhost", "::1"}
            or info.get("port") != "55432" or database != state["database"]
            or not database.startswith("brainhub_test_book_")):
        raise ValueError("Only the existing pinned local acceptance database is allowed")
    # Keep callers quiescent for the entire backup/drill/migration interval.
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        if versions(conn) != list(range(1, 23)):
            raise ValueError("Expected exactly schema22; no repeated upgrade")
        if conn.execute("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                        "AND pid<>pg_backend_pid()").fetchone()[0]:
            raise ValueError("Stop API/Worker and all other database sessions first")
        if conn.execute("SELECT count(*) FROM brainhub.tasks WHERE status IN ('queued','running')").fetchone()[0]:
            raise ValueError("Pending tasks require separate inspection")
        before = fingerprints(conn)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backups = DIRECTORY / "backups"
    backups.mkdir(exist_ok=True)
    archive = tool(["pg_dump", "-U", info["user"], "-Fc", "-d", database])
    if not archive.startswith(b"PGDMP"):
        raise RuntimeError("Invalid backup archive")
    destination = backups / ("before-knowledge23-" + stamp + ".dump")
    with destination.open("xb") as stream:
        stream.write(archive)
    archive = destination.read_bytes()
    tool(["pg_restore", "--list"], archive)
    report = {"schema_before": 22, "schema_after": 23, "backup": destination.name,
              "backup_sha256": hashlib.sha256(archive).hexdigest(),
              "restore_drill_completed": False, "applied": False,
              "scope": "existing-local-isolated-acceptance", "tables_before": before}
    report_path = backups / ("knowledge23-" + stamp + ".json")
    # Persist before touching the source DB; partial failures remain diagnosable locally.
    def save():
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    save()
    drill = "brainhub_test_restore23_" + uuid4().hex
    drill_dsn = make_conninfo(dsn, dbname=drill)
    created = False
    try:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(drill)))
            created = True
        tool(["pg_restore", "-U", info["user"], "--exit-on-error", "-d", drill], archive)
        with psycopg.connect(drill_dsn) as conn:
            if versions(conn) != list(range(1, 23)) or fingerprints(conn) != before:
                raise RuntimeError("Restored schema22 snapshot differs")
        migrate(drill_dsn)
        with psycopg.connect(drill_dsn) as conn:
            if versions(conn) != list(range(1, 24)) or not preserved(before, fingerprints(conn)):
                raise RuntimeError("Restore drill migration changed existing data")
        report["restore_drill_completed"] = True
        save()
        print("BACKUP_RESTORED_AND_SCHEMA23_DRILL_VERIFIED", flush=True)
    finally:
        # Only the exact generated test database is eligible for deletion.
        if created:
            if not drill.startswith("brainhub_test_restore23_") or drill == database:
                raise RuntimeError("Unsafe cleanup target")
            with psycopg.connect(dsn, autocommit=True) as conn:
                conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(drill)))
            report["temporary_restore_database_removed"] = True
            save()
    with psycopg.connect(dsn) as conn:
        if versions(conn) != list(range(1, 23)) or fingerprints(conn) != before:
            raise RuntimeError("Source changed during drill; migration cancelled")
    migrate(dsn)
    with psycopg.connect(dsn) as conn:
        after = fingerprints(conn)
        if versions(conn) != list(range(1, 24)) or not preserved(before, after):
            raise RuntimeError("Post-migration verification failed; retain archive for investigation")
    report.update(applied=True, existing_data_preserved=True, tables_after=after)
    save()
    print("SCHEMA23_APPLIED_EXISTING_DATA_PRESERVED")
    print("NO_WORKER_MODEL_OR_VAULT_ACTIONS")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("SCHEMA23_UPGRADE_STOPPED_PRIVATE_DIAGNOSTICS_SUPPRESSED")
        sys.exit(1)
