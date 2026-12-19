"""Isolated authorized real-book acceptance; never publish or synchronize."""

import hashlib
import json
import os
from pathlib import Path
import secrets
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / ".local/book-acceptance"
STATE = DIRECTORY / "state.json"
PDF = Path.home() / "Documents/C程序设计案例实训教程20230909附目录new.pdf"
PDF_HASH = "b4e304e81d16846f8bd6927c76c5c282714583a6a52603d90417adbf7b2fa669"


def configure():
    state = json.loads(STATE.read_text(encoding="utf-8"))
    for line in (ROOT / ".local/services/runtime.env").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            key, value = line.split("=", 1)
            if key.startswith(("BRAINHUB_S3_", "BRAINHUB_LOCAL_MODEL")) or key in {
                    "BRAINHUB_STORAGE_BACKEND", "BRAINHUB_CLAMD_HOST", "BRAINHUB_CLAMD_PORT"}:
                os.environ[key] = value
    os.environ.update(BRAINHUB_PLATFORM_DSN=state["business_dsn"],
        BRAINHUB_AUTH_DSN=state["auth_dsn"], BRAINHUB_WORKER_DSN=state["worker_dsn"],
        BRAINHUB_AV_MODE="required", BRAINHUB_DISTILLATION_BACKEND="authorized-cloud",
        BRAINHUB_CLOUD_ENABLED="explicit-authorized-document",
        BRAINHUB_CLOUD_AUTHORIZED_DOCUMENT_SHA256=state.get("authorized_hash", ""),
        BRAINHUB_CLOUD_KEY_FILE=str(ROOT / ".local/services/cloud-api-key.txt"))
    return state


def initialize():
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    from brainhub.platform.admin import migrate, provision_user
    from brainhub.api.contracts import UserRole

    if STATE.exists() or hashlib.sha256(PDF.read_bytes()).hexdigest() != PDF_HASH:
        raise RuntimeError("BOOK_SOURCE_OR_STATE_INVALID")
    settings = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            settings[key.strip()] = value.strip().strip("\"'")
    dsn = settings["BRAINHUB_MIGRATION_DSN"]
    if conninfo_to_dict(dsn).get("host") not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("LOCAL_DATABASE_REQUIRED")
    suffix = uuid4().hex[:16]
    database = "brainhub_test_book_" + suffix
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    admin = make_conninfo(dsn, dbname=database)
    migrate(admin)
    state = {"admin_dsn": admin, "database": database}
    with psycopg.connect(admin, autocommit=True) as conn:
        for name, group in (("business", "brainhub_app"), ("auth", "brainhub_auth"),
                            ("worker", "brainhub_task_worker")):
            role, password = "bh_book_" + name + "_" + suffix, secrets.token_urlsafe(32)
            conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOBYPASSRLS "
                                 "NOCREATEDB NOCREATEROLE NOREPLICATION").format(
                                     sql.Identifier(role), sql.Literal(password)))
            conn.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(group),
                                                         sql.Identifier(role)))
            state[name + "_dsn"] = make_conninfo(admin, user=role, password=password)
    password = secrets.token_urlsafe(24)
    first = provision_user(admin, "book_tester", password, {UserRole.USER})
    provision_user(admin, "isolated_tester", password, {UserRole.USER})
    state.update(login_name="book_tester", login_password=password,
                 workspace_id=first["workspace_id"])
    DIRECTORY.mkdir(exist_ok=True)
    with STATE.open("x", encoding="utf-8") as out:
        json.dump(state, out)
    print("ISOLATED_DATABASE_AND_TWO_USERS_READY_CREDENTIALS_NOT_PRINTED")


def api():
    configure()
    import uvicorn
    from brainhub.api.app import create_platform_app
    uvicorn.run(create_platform_app(), host="127.0.0.1", port=18090, access_log=False)


def web():
    import subprocess
    env = dict(os.environ, PORT="15174", BRAINHUB_API_ORIGIN="http://127.0.0.1:18090")
    subprocess.run(["node", "web/server.mjs"], cwd=ROOT, env=env, check=True)


def access():
    state = json.loads(STATE.read_text(encoding="utf-8"))
    with (DIRECTORY / "login.json").open("x", encoding="utf-8") as out:
        json.dump({"url": "http://127.0.0.1:15174", "login_name": state["login_name"],
                   "password": state["login_password"],
                   "scope": "isolated-test-only"}, out, indent=2)
    print("LOCAL_LOGIN_FILE_READY_NO_CREDENTIALS_PRINTED")


def worker():
    state = configure()
    from brainhub.worker.runtime import TaskWorker
    # Only the explicitly pinned excerpt document may leave this process for cloud inference.
    TaskWorker(state["worker_dsn"], worker_id="authorized-book-local-worker").run_forever()


def platform_worker():
    # OS releases the lock after a crash; repeated launch requests do not duplicate workers.
    with (DIRECTORY / "platform-worker.lock").open("a+b") as lock:
        lock.write(b"0")
        lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("PLATFORM_WORKER_ALREADY_RUNNING")
            return
        state = configure()
        from brainhub.worker.runtime import TaskWorker
        # No legacy default-cloud replay. Every new cloud task requires DB consent.
        TaskWorker(state["worker_dsn"], worker_id="local-platform-worker",
                   explicit_models_only=True).run_forever()


if __name__ == "__main__":
    try:
        {"initialize": initialize, "api": api, "web": web,
         "access": access, "worker": worker, "platform-worker": platform_worker}[sys.argv[1]]()
    except Exception:
        print("AUTHORIZED_BOOK_OPERATION_FAILED_NO_PRIVATE_DIAGNOSTICS")
        sys.exit(1)
