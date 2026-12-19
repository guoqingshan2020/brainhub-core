"""Back up and explicitly upgrade only the existing local book-acceptance DB."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import psycopg
from psycopg.conninfo import conninfo_to_dict

from brainhub.platform.admin import migrate

DIRECTORY = Path(__file__).resolve().parents[1] / ".local/book-acceptance"


def main():
    if sys.argv[1:] != ["--confirm-local-flow-upgrade"]:
        raise ValueError("Explicit confirmation required")
    state = json.loads((DIRECTORY / "state.json").read_text(encoding="utf-8"))
    dsn = state["admin_dsn"]
    info = conninfo_to_dict(dsn)
    if info.get("host") not in {"127.0.0.1", "localhost", "::1"} or info.get("port") != "55432":
        raise ValueError("Unexpected database endpoint")
    database = info.get("dbname", "")
    if not database.startswith("brainhub_test_book_") or database != state["database"]:
        raise ValueError("Only the existing isolated acceptance database is allowed")
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        versions = [row[0] for row in conn.execute("SELECT version FROM brainhub.schema_migrations ORDER BY version")]
    if versions not in (list(range(1, 19)), list(range(1, 20)), list(range(1, 21)), list(range(1, 22))):
        raise ValueError("Expected schema 18, 19, 20 or 21; no automatic repeated upgrade")
    docker = ["wsl", "-d", "DevHub-Ubuntu", "--", "docker", "exec"]
    dumped = subprocess.run(docker + ["deploy-postgres-1", "pg_dump", "-U", info["user"], "-Fc", "-d", database],
                            capture_output=True, check=False)
    if dumped.returncode or not dumped.stdout.startswith(b"PGDMP"):
        raise RuntimeError("Backup failed")
    verified = subprocess.run(docker + ["-i", "deploy-postgres-1", "pg_restore", "--list"],
                              input=dumped.stdout, capture_output=True, check=False)
    if verified.returncode:
        raise RuntimeError("Backup catalog verification failed")
    backups = DIRECTORY / "backups"
    backups.mkdir(exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    destination = backups / ("before-flow22-" + timestamp + ".dump")
    with destination.open("xb") as out:
        out.write(dumped.stdout)
    backup_hash = hashlib.sha256(dumped.stdout).hexdigest()
    changed = migrate(dsn)
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        assert conn.execute("SELECT max(version) FROM brainhub.schema_migrations").fetchone()[0] == 22
    result = {"schema": 22, "changed": changed, "backup": destination.name,
              "backup_sha256": backup_hash, "backup_catalog_verified": True,
              "restore_drill_completed": False, "scope": "existing-local-isolated-acceptance"}
    with (backups / ("flow22-" + timestamp + ".json")).open("x", encoding="utf-8") as out:
        json.dump(result, out, indent=2)
    print("BACKUP_CATALOG_VERIFIED_AND_SCHEMA_22_APPLIED")
    print("NO_WORKER_CLOUD_OR_VAULT_ACTIONS")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("IDENTITY_UPGRADE_STOPPED_NO_PRIVATE_DIAGNOSTICS")
        sys.exit(1)
