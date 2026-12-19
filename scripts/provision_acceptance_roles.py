"""Explicit local-only acceptance identities; never migrate or overwrite users."""
import json
from pathlib import Path
import secrets
import sys

from psycopg.conninfo import conninfo_to_dict
import psycopg

from brainhub.api.contracts import UserRole
from brainhub.platform.admin import provision_user

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / ".local/book-acceptance"
OUTPUT = DIRECTORY / "role-accounts.json"
ACCOUNTS = {
    "acceptance_admin": "admin",
    "acceptance_admin_approver": "admin",
    "acceptance_user": "user",
    "acceptance_reviewer": "reviewer",
    "acceptance_ops": "ops",
    "acceptance_auditor": "auditor",
}


def main():
    if sys.argv[1:] != ["--confirm-local-acceptance"]:
        raise ValueError("Explicit local confirmation required")
    state = json.loads((DIRECTORY / "state.json").read_text(encoding="utf-8"))
    dsn = state["admin_dsn"]
    info = conninfo_to_dict(dsn)
    if info.get("host") not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Local database required")
    if not info.get("dbname", "").startswith("brainhub_test_book_"):
        raise ValueError("Isolated acceptance database required")
    if OUTPUT.exists():
        raise ValueError("Credentials already exist; no reset allowed")
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        existing = conn.execute(
            "SELECT login_name FROM brainhub.users WHERE login_name=ANY(%s)",
            (list(ACCOUNTS),),
        ).fetchall()
        if existing:
            raise ValueError("Existing accounts must not be overwritten")
    # Save each random credential before creating its identity, allowing manual
    # recovery from partial failure without resetting any existing password.
    record = {"url": "http://127.0.0.1:15174/", "scope": "isolated-local-acceptance",
              "accounts": []}
    with OUTPUT.open("x", encoding="utf-8") as output:
        json.dump(record, output, ensure_ascii=False, indent=2)
    for login, role in ACCOUNTS.items():
        entry = {"login_name": login, "role": role,
                 "password": secrets.token_urlsafe(24), "state": "pending"}
        record["accounts"].append(entry)
        OUTPUT.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        entry.update(provision_user(dsn, login, entry["password"], {UserRole(role)}))
        entry["state"] = "created"
        OUTPUT.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        print("CREATED " + login + " ROLE " + role)
    print("LOCAL_CREDENTIALS_SAVED_NO_SECRETS_PRINTED")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("PROVISIONING_STOPPED_NO_PRIVATE_DIAGNOSTICS")
        sys.exit(1)
