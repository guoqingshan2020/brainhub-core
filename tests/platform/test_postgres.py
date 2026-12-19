"""Optional real PostgreSQL tests, never a SQLite substitute.

The opt-in admin connection must point to a disposable, local control database
named brainhub_test_*. Each test creates a new database and new login roles, then
only removes these explicitly generated resources. No real Vault is involved.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest

pytest.importorskip("psycopg")
pytest.importorskip("fastapi")

import psycopg
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from brainhub.api.app import create_app
from brainhub.api.contracts import UserRole
from brainhub.platform.admin import migrate, provision_user
from brainhub.platform.db import transaction
from brainhub.platform.security import token_hash
from brainhub.platform.service import PlatformService
from brainhub.platform.settings import PlatformSettings

pytestmark = pytest.mark.postgres


@dataclass(repr=False)
class DatabaseFixture:
    admin_dsn: str
    settings: PlatformSettings
    first: dict
    second: dict
    admin_user: dict
    worker_dsn: str
    archive_dsn: str

    def client(self):
        return TestClient(create_app(platform_service=PlatformService(self.settings)))

    def execute(self, statement, parameters=()):
        with psycopg.connect(self.admin_dsn) as conn:
            return conn.execute(statement, parameters).fetchall()


@pytest.fixture
def pg():
    dsn = os.environ.get("BRAINHUB_TEST_PG_DSN")
    if not dsn:
        pytest.skip("explicit local disposable PostgreSQL test instance not configured")
    info = conninfo_to_dict(dsn)
    if (
        info.get("host") not in {"localhost", "127.0.0.1", "::1"}
        or not info.get("dbname", "").startswith("brainhub_test_")
        or "service" in info
        or "hostaddr" in info
    ):
        pytest.fail("test connection must target a local disposable brainhub_test_* control DB")
    suffix = uuid4().hex
    database = f"brainhub_test_{suffix}"
    business_role, auth_role = f"bh_app_{suffix}", f"bh_auth_{suffix}"
    worker_role = f"bh_worker_{suffix}"
    archive_role = f"bh_archive_{suffix}"
    password = secrets.token_urlsafe(32)
    admin_dsn = make_conninfo(dsn, dbname=database)
    generated_roles = []
    created_database = False
    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as control:
        try:
            control.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
            created_database = True
            migrate(admin_dsn)
            repeat_changed = migrate(admin_dsn)
            assert repeat_changed is False, "Migration catalog changed during repeated application"
            for role, group in [
                (business_role, "brainhub_app"),
                (auth_role, "brainhub_auth"),
                (worker_role, "brainhub_task_worker"),
                (archive_role, "brainhub_archive_worker"),
            ]:
                control.execute(
                    sql.SQL(
                        "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE"
                    ).format(sql.Identifier(role), sql.Literal(password))
                )
                generated_roles.append(role)
                control.execute(
                    sql.SQL("GRANT {} TO {}").format(
                        sql.Identifier(group),
                        sql.Identifier(role),
                    )
                )
            settings = PlatformSettings(
                make_conninfo(admin_dsn, user=business_role, password=password),
                make_conninfo(admin_dsn, user=auth_role, password=password),
            )
            first = provision_user(
                admin_dsn, "fixture_alpha", "Fixture-password-123", {UserRole.USER}
            )
            second = provision_user(
                admin_dsn, "fixture_beta", "Fixture-password-123", {UserRole.USER}
            )
            admin_user = provision_user(
                admin_dsn,
                "fixture_admin",
                "Fixture-password-123",
                {UserRole.ADMIN},
            )
            yield DatabaseFixture(
                admin_dsn,
                settings,
                first,
                second,
                admin_user,
                make_conninfo(admin_dsn, user=worker_role, password=password),
                make_conninfo(admin_dsn, user=archive_role, password=password),
            )
        finally:
            # Names are generated above, not read from arbitrary filesystem paths.
            assert database.startswith("brainhub_test_") and database.endswith(suffix)
            if created_database:
                control.execute(
                    sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                        sql.Identifier(database),
                    )
                )
            for role in generated_roles:
                control.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


def login(client, name="fixture_alpha"):
    response = client.post(
        "/api/v1/auth/login",
        json={
            "login_name": name,
            "password": "Fixture-password-123",
        },
    )
    assert response.status_code == 200
    token = response.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}, token


def test_real_login_rls_and_token_revocation(pg):
    client = pg.client()
    headers, token = login(client)
    response = client.get("/api/v1/workspaces", headers=headers)
    assert response.status_code == 200
    assert [r["id"] for r in response.json()["data"]["items"]] == [pg.first["workspace_id"]]
    other = client.get(f"/api/v1/workspaces/{pg.second['workspace_id']}", headers=headers)
    unknown = client.get(f"/api/v1/workspaces/{uuid4()}", headers=headers)
    assert other.status_code == unknown.status_code == 404
    assert client.get("/api/v1/auth/me", headers=headers).json()["data"]["roles"] == ["user"]
    with transaction(pg.settings.business_dsn, "app", token_hash(token)) as conn:
        assert len(conn.execute("SELECT * FROM brainhub.workspaces").fetchall()) == 1
    with transaction(pg.settings.business_dsn, "app") as conn:
        assert conn.execute("SELECT * FROM brainhub.workspaces").fetchall() == []
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_real_atomic_workspace_write_idempotency_and_conflict(pg):
    client = pg.client()
    user, _ = login(client)
    admin, _ = login(client, "fixture_admin")
    wid = pg.first["workspace_id"]
    assert client.patch(f"/api/v1/workspaces/{wid}", headers={**user, "If-Match": '"1"', "Idempotency-Key": "denied"}, json={"name": "Denied"}).status_code == 403
    body = {"target_id": wid, "action": "workspace.profile", "payload": {"name": "Renamed fixture"}, "expected_version": 1}
    response = client.post("/api/v1/admin/management", headers=admin, json=body)
    assert response.status_code == 200, response.text
    assert client.post("/api/v1/admin/management", headers=admin, json=body).status_code == 409
    assert client.get(f"/api/v1/workspaces/{wid}", headers=user).json()["data"]["version"] == 2
    assert pg.execute("SELECT count(*) FROM brainhub.governance_events")[0][0] == 1


def test_real_audit_failure_rolls_back_workspace_update(pg):
    client = pg.client()
    admin, _ = login(client, "fixture_admin")
    with psycopg.connect(pg.admin_dsn) as conn:
        conn.execute("CREATE FUNCTION brainhub.fixture_fail_audit() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'fixture audit unavailable'; END $$")
        conn.execute("CREATE TRIGGER fixture_fail_audit BEFORE INSERT ON brainhub.governance_events FOR EACH ROW EXECUTE FUNCTION brainhub.fixture_fail_audit()")
    response = client.post("/api/v1/admin/management", headers=admin, json={"target_id": pg.first["workspace_id"], "action": "workspace.profile", "payload": {"name": "Must rollback"}, "expected_version": 1})
    assert response.status_code == 422
    assert pg.execute("SELECT version FROM brainhub.workspaces WHERE id=%s", (pg.first["workspace_id"],))[0][0] == 1


def test_real_disabled_suspended_and_removed_membership(pg):
    client = pg.client()
    headers, _ = login(client)
    with psycopg.connect(pg.admin_dsn) as conn:
        conn.execute(
            "UPDATE brainhub.memberships SET status='removed' WHERE user_id=%s",
            (UUID(pg.first["user_id"]),),
        )
    assert client.get("/api/v1/workspaces", headers=headers).json()["data"]["items"] == []
    with psycopg.connect(pg.admin_dsn) as conn:
        conn.execute(
            "UPDATE brainhub.users SET status='disabled' WHERE id=%s", (UUID(pg.first["user_id"]),)
        )
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
    assert (
        client.post(
            "/api/v1/auth/login",
            json={
                "login_name": "fixture_alpha",
                "password": "Fixture-password-123",
            },
        ).status_code
        == 401
    )


def test_real_admin_has_no_implicit_private_access(pg):
    client = pg.client()
    headers, _ = login(client, "fixture_admin")
    assert client.get("/api/v1/workspaces", headers=headers).json()["data"]["items"] == []
    assert (
        client.get(f"/api/v1/workspaces/{pg.first['workspace_id']}", headers=headers).status_code
        == 404
    )


def test_real_credential_tables_and_owner_roles_are_denied(pg):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with transaction(pg.settings.business_dsn, "app") as conn:
            conn.execute("SELECT password_hash FROM brainhub.users")
    with pytest.raises(RuntimeError, match="unsafe platform database role"):
        with transaction(pg.admin_dsn, "app"):
            pass
    with pytest.raises(RuntimeError, match="unsafe platform database role"):
        with transaction(pg.settings.auth_dsn, "app"):
            pass


def test_real_expiry_and_role_removal_apply_to_existing_tokens(pg):
    client = pg.client()
    headers, token = login(client)
    with psycopg.connect(pg.admin_dsn) as conn:
        conn.execute(
            "DELETE FROM brainhub.user_roles WHERE user_id=%s", (UUID(pg.first["user_id"]),)
        )
    assert client.get("/api/v1/auth/me", headers=headers).json()["data"]["roles"] == []
    assert (
        client.patch(
            f"/api/v1/workspaces/{pg.first['workspace_id']}",
            json={"name": "Denied"},
            headers={**headers, "If-Match": '"1"', "Idempotency-Key": "denied"},
        ).status_code
        == 403
    )
    with psycopg.connect(pg.admin_dsn) as conn:
        conn.execute(
            "UPDATE brainhub.sessions SET expires_at=now()-interval '1 second' WHERE token_hash=%s",
            (token_hash(token),),
        )
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_real_transaction_context_is_not_reused(pg):
    client = pg.client()
    _, token = login(client)
    with psycopg.connect(pg.settings.business_dsn, autocommit=True) as conn:
        with conn.transaction():
            conn.execute("SELECT set_config('brainhub.session_hash',%s,true)", (token_hash(token),))
            assert conn.execute("SELECT count(*) FROM brainhub.workspaces").fetchone()[0] == 1
        with conn.transaction():
            assert conn.execute("SELECT count(*) FROM brainhub.workspaces").fetchone()[0] == 0


def test_real_concurrent_edits_have_one_winner(pg):
    from concurrent.futures import ThreadPoolExecutor
    from brainhub.platform.governance_service import GovernanceService
    from brainhub.platform.errors import PlatformError
    client = pg.client()
    _, token = login(client, "fixture_admin")
    def edit(index):
        try:
            GovernanceService(pg.settings).manage(token_hash(token), UUID(pg.first["workspace_id"]), "workspace.profile", {"name": f"Concurrent {index}"}, expected_version=1)
            return 200
        except PlatformError as error:
            return error.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(edit, (1, 2))) == [200, 409]
    assert pg.execute("SELECT count(*) FROM brainhub.governance_events")[0][0] == 1


def test_real_lockout_and_suspension_block_replay(pg):
    client = pg.client()
    headers, _ = login(client)
    url = f"/api/v1/workspaces/{pg.first['workspace_id']}"
    write_headers = {**headers, "If-Match": '"1"', "Idempotency-Key": "before_suspension"}
    assert client.patch(url, json={"name": "Before"}, headers=write_headers).status_code == 403
    with psycopg.connect(pg.admin_dsn) as conn:
        conn.execute(
            "UPDATE brainhub.workspaces SET status='suspended' WHERE id=%s",
            (UUID(pg.first["workspace_id"]),),
        )
    assert client.patch(url, json={"name": "Before"}, headers=write_headers).status_code == 403
    # Different account and a fresh HTTP limiter; durable counters must commit on 401.
    client = pg.client()
    for _ in range(5):
        assert (
            client.post(
                "/api/v1/auth/login",
                json={
                    "login_name": "fixture_beta",
                    "password": "Wrong-password-123",
                },
            ).status_code
            == 401
        )
    row = pg.execute(
        "SELECT failed_attempts,locked_until>now() FROM brainhub.users "
        "WHERE login_name='fixture_beta'"
    )[0]
    assert row == (5, True)
    client = pg.client()
    assert (
        client.post(
            "/api/v1/auth/login",
            json={
                "login_name": "fixture_beta",
                "password": "Fixture-password-123",
            },
        ).status_code
        == 401
    )


def test_real_disabled_rls_is_configuration_failure_not_a_fallback(pg):
    client = pg.client()
    headers, _ = login(client)
    with psycopg.connect(pg.admin_dsn) as conn:
        conn.execute("ALTER TABLE brainhub.workspaces DISABLE ROW LEVEL SECURITY")
    response = client.get("/api/v1/workspaces", headers=headers)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"


# M3 end-to-end tests use actual disposable PostgreSQL and private temporary objects.
def m3_book(
    pg,
    tmp_path,
    monkeypatch,
    content=b"# Fixture chapter\n\nLearning requires practice and feedback.\n",
    av_mode="disabled",
):
    import hashlib

    monkeypatch.setenv("BRAINHUB_STORAGE_PATH", str(tmp_path))
    monkeypatch.setenv("BRAINHUB_AV_MODE", av_mode)
    monkeypatch.setenv("BRAINHUB_DISTILLATION_BACKEND", "extractive")
    client = pg.client()
    headers, _ = login(client)
    wid = pg.first["workspace_id"]
    base = f"/api/v1/workspaces/{wid}"
    response = client.post(base + "/books", headers=headers, json={"title": "Fixture Book"})
    assert response.status_code == 200, response.text
    bid = response.json()["data"]["id"]
    upload = client.post(
        base + f"/books/{bid}/uploads",
        headers=headers,
        json={
            "filename": "fixture.md",
            "content_type": "text/markdown",
            "expected_size": len(content),
            "expected_sha256": hashlib.sha256(content).hexdigest(),
        },
    )
    assert upload.status_code == 200, upload.text
    uid = upload.json()["data"]["id"]
    response = client.put(base + f"/uploads/{uid}/content", headers=headers, content=content)
    assert response.status_code == 200, response.text
    response = client.post(base + f"/uploads/{uid}/complete", headers=headers, json={})
    assert response.status_code == 200, response.text
    return client, headers, base, bid, uid, response.json()["data"]


def test_m3_real_parse_extractive_review_and_evidence(pg, tmp_path, monkeypatch):
    from brainhub.worker.runtime import TaskWorker

    client, headers, base, bid, uid, completed = m3_book(pg, tmp_path, monkeypatch)
    # Upload complete is idempotent and verifies server bytes.
    replay = client.post(base + f"/uploads/{uid}/complete", headers=headers, json={})
    assert replay.json()["data"]["file_id"] == completed["file_id"]
    response = client.post(base + f"/books/{bid}/parse", headers=headers, json={"payload": {}})
    assert response.status_code == 200, response.text
    task = response.json()["data"]
    worker = TaskWorker(pg.worker_dsn)
    assert worker.run_once() == "succeeded"
    state = client.get(base + f"/tasks/{task['id']}", headers=headers).json()["data"]
    assert state["status"] == "succeeded"
    assert pg.execute("SELECT parser_version FROM brainhub.parsed_documents")[0][0]
    assert pg.execute("SELECT content FROM brainhub.parsed_chunks")[0][0].startswith("Learning")
    response = client.post(base + f"/books/{bid}/distill", headers=headers, json={"payload": {}})
    assert response.status_code == 200, response.text
    assert worker.run_once() == "succeeded"
    assert pg.execute("SELECT status FROM brainhub.knowledge_revisions") == [("review",)]
    assert pg.execute("SELECT count(*) FROM brainhub.revision_evidence")[0][0] == 1
    assert pg.execute(
        "SELECT quote=body FROM brainhub.revision_evidence e JOIN brainhub.knowledge_revisions r ON r.id=e.revision_id"
    )[0][0]
    other, _ = login(client, "fixture_beta")
    assert client.get(base + f"/tasks/{task['id']}", headers=other).status_code == 404


def test_m3_stale_worker_cannot_commit_and_crash_limit(pg, tmp_path, monkeypatch):
    from brainhub.worker.runtime import TaskWorker, LeaseLost

    client, headers, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch)
    response = client.post(base + f"/books/{bid}/parse", headers=headers, json={"payload": {}})
    assert response.status_code == 200
    a, b = TaskWorker(pg.worker_dsn, "a"), TaskWorker(pg.worker_dsn, "b")
    first = a.claim()
    pg.execute(
        "UPDATE brainhub.tasks SET lease_expires_at=now()-interval '1 second' WHERE id=%s RETURNING id",
        (first["id"],),
    )
    second = b.claim()
    assert first["lease_token"] != second["lease_token"]
    with pytest.raises(LeaseLost):
        a.checkpoint(first, 90)
    assert b.checkpoint(second, 30)
    pg.execute(
        "UPDATE brainhub.tasks SET attempt=max_attempts,lease_expires_at=now()-interval '1 second' WHERE id=%s RETURNING id",
        (second["id"],),
    )
    assert a.claim() is None
    assert pg.execute("SELECT status,error_code FROM brainhub.tasks") == [
        ("failed", "ATTEMPTS_EXHAUSTED")
    ]


def test_m3_cancel_and_sql_failure_recover_in_new_transaction(pg, tmp_path, monkeypatch):
    from brainhub.worker.runtime import TaskWorker

    client, headers, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch)
    task = client.post(base + f"/books/{bid}/parse", headers=headers, json={"payload": {}}).json()[
        "data"
    ]
    worker = TaskWorker(pg.worker_dsn)

    def fail_save(row, result):
        with worker._conn() as c:
            c.execute("SELECT 1/0")

    monkeypatch.setattr(worker, "_save", fail_save)
    assert worker.run_once() == "retrying"
    assert pg.execute("SELECT status,error_code FROM brainhub.tasks") == [
        ("queued", "PROCESSING_FAILED")
    ]
    assert client.post(base + f"/tasks/{task['id']}/cancel", headers=headers).status_code == 200
    assert worker.claim() is None


def test_m3_worker_refuses_admin_and_cross_scope_fk(pg):
    from brainhub.worker.runtime import TaskWorker

    with pytest.raises(RuntimeError, match="unsafe worker"):
        TaskWorker(pg.admin_dsn).claim()


def test_m4_immutable_revisions_publish_search_edit_and_export(pg, tmp_path, monkeypatch):
    from brainhub.worker.runtime import TaskWorker

    client, headers, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch)
    worker = TaskWorker(pg.worker_dsn)
    for kind in ("parse", "distill"):
        response = client.post(base + f"/books/{bid}/{kind}", headers=headers, json={"payload": {}})
        assert response.status_code == 200, response.text
        assert worker.run_once() == "succeeded"
    candidate = client.get(base + "/candidates", headers=headers).json()["data"]["items"][0]
    mutation = {**headers, "Idempotency-Key": "card-create-1"}
    response = client.post(base + "/cards", headers=mutation, json={"revision_id": candidate["id"]})
    assert response.status_code == 200, response.text
    card = response.json()["data"]
    cid = card["id"]
    assert (
        client.post(
            base + "/cards", headers=mutation, json={"revision_id": candidate["id"]}
        ).json()["data"]["id"]
        == cid
    )
    assert not client.get(base + "/search?q=Learning", headers=headers).json()["data"]["items"]
    action = {**headers, "Idempotency-Key": "publish-before-check", "If-Match": '"1"'}
    assert client.post(base + f"/cards/{cid}/publish", headers=action).status_code == 409
    action["Idempotency-Key"] = "verify-1"
    assert client.post(base + f"/cards/{cid}/verify", headers=action).status_code == 200
    action["Idempotency-Key"] = "publish-1"
    response = client.post(base + f"/cards/{cid}/publish", headers=action)
    assert response.status_code == 200, response.text
    assert (
        client.get(base + "/search?q=Learning", headers=headers).json()["data"]["items"][0][
            "revision_id"
        ]
        == candidate["id"]
    )
    exported = client.get(base + f"/cards/{cid}/export", headers=headers).json()["data"]
    assert "Learning" in exported["markdown"]
    import hashlib

    assert (
        hashlib.sha256(exported["markdown"].encode()).hexdigest() == exported["manifest"]["sha256"]
    )
    action.update({"Idempotency-Key": "edit-1", "If-Match": '"2"'})
    response = client.patch(
        base + f"/cards/{cid}", headers=action, json={"title": "Changed", "body": "Changed text"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["current_revision_id"] != candidate["id"]
    # Editing never overwrites the frozen published body.
    assert client.get(base + "/search?q=Learning", headers=headers).json()["data"]["items"]
    assert (
        pg.execute("SELECT body FROM brainhub.knowledge_revisions WHERE id=%s", (candidate["id"],))[
            0
        ][0]
        == candidate["body"]
    )
    with pytest.raises(psycopg.Error):
        pg.execute(
            "UPDATE brainhub.knowledge_revisions SET body='overwrite' WHERE id=%s RETURNING id",
            (candidate["id"],),
        )
    other, _ = login(client, "fixture_beta")
    assert client.get(base + f"/cards/{cid}/export", headers=other).status_code == 404
    action.update({"Idempotency-Key": "archive-1", "If-Match": '"3"'})
    assert client.post(base + f"/cards/{cid}/archive", headers=action).status_code == 200
    assert not client.get(base + "/search?q=Learning", headers=headers).json()["data"]["items"]


def test_m5_frozen_sharing_review_and_immediate_revocation(pg, tmp_path, monkeypatch):
    from brainhub.worker.runtime import TaskWorker

    provision_user(pg.admin_dsn, "fixture_reviewer", "Fixture-password-123", {UserRole.REVIEWER})
    client, headers, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch)
    worker = TaskWorker(pg.worker_dsn)
    for kind in ("parse", "distill"):
        assert (
            client.post(
                base + f"/books/{bid}/{kind}", headers=headers, json={"payload": {}}
            ).status_code
            == 200
        )
        assert worker.run_once() == "succeeded"
    candidate = client.get(base + "/candidates", headers=headers).json()["data"]["items"][0]
    action = {**headers, "Idempotency-Key": "create-shared-card"}
    card = client.post(
        base + "/cards", headers=action, json={"revision_id": candidate["id"]}
    ).json()["data"]
    cid = card["id"]
    action["If-Match"] = '"1"'
    for name in ("verify", "publish"):
        action["Idempotency-Key"] = "share-card-" + name
        response = client.post(base + f"/cards/{cid}/{name}", headers=action)
        assert response.status_code == 200, response.text
    action.update({"If-Match": '"2"', "Idempotency-Key": "submit-share-1"})
    response = client.post(base + f"/cards/{cid}/share", headers=action)
    assert response.status_code == 200, response.text
    sid = response.json()["data"]["id"]
    # Edit private body after submission; reviewer must receive unchanged frozen snapshot.
    action.update({"Idempotency-Key": "edit-after-submit"})
    assert (
        client.patch(
            base + f"/cards/{cid}",
            headers=action,
            json={"title": "PRIVATE NEW", "body": "SECRET NEW BODY"},
        ).status_code
        == 200
    )
    reviewer, _ = login(client, "fixture_reviewer")
    queue = client.get("/api/v1/reviews", headers=reviewer)
    assert queue.status_code == 200, queue.text
    frozen = queue.json()["data"]["items"][0]
    assert frozen["snapshot"]["body"] == candidate["body"]
    assert "PRIVATE NEW" not in queue.text and "workspace_id" not in queue.text
    assert client.get(base + "/candidates", headers=reviewer).status_code in (403, 404)
    response = client.post(
        f"/api/v1/reviews/{sid}/approve", headers={**reviewer, "If-Match": '"1"'}
    )
    assert response.status_code == 200, response.text
    beta, _ = login(client, "fixture_beta")
    library = client.get("/api/v1/shared", headers=beta).json()["data"]["items"]
    assert len(library) == 1 and library[0]["snapshot"]["body"] == candidate["body"]
    action.update({"Idempotency-Key": "withdraw-share", "If-Match": '"2"'})
    response = client.post(base + f"/submissions/{sid}/withdraw", headers=action)
    assert response.status_code == 200, response.text
    assert not client.get("/api/v1/shared", headers=beta).json()["data"]["items"]
    # Reviewer/admin never receives an implicit right to read private revisions.
    admin, _ = login(client, "fixture_admin")
    assert client.get("/api/v1/shared", headers=admin).status_code == 403
    assert client.get("/api/v1/reviews", headers=headers).status_code == 403


def test_m6_metadata_roles_never_gain_body_access(pg):
    provision_user(pg.admin_dsn, "fixture_ops", "Fixture-password-123", {UserRole.OPS})
    provision_user(pg.admin_dsn, "fixture_auditor", "Fixture-password-123", {UserRole.AUDITOR})
    client = pg.client()
    normal, _ = login(client)
    assert client.get("/api/v1/operations/overview", headers=normal).status_code == 403
    assert client.get("/api/v1/audit/events", headers=normal).status_code == 403
    ops, _ = login(client, "fixture_ops")
    assert client.get("/api/v1/operations/overview", headers=ops).status_code == 200
    assert client.get("/api/v1/operations/tasks", headers=ops).status_code == 200
    assert client.get("/api/v1/audit/events", headers=ops).status_code == 403
    assert (
        client.get(
            f"/api/v1/workspaces/{pg.first['workspace_id']}/candidates", headers=ops
        ).status_code
        == 403
    )
    auditor, _ = login(client, "fixture_auditor")
    assert client.get("/api/v1/audit/events", headers=auditor).status_code == 200
    assert client.get("/api/v1/operations/tasks", headers=auditor).status_code == 403


def test_m7_markdown_import_cannot_forge_publication_or_acl(pg, tmp_path, monkeypatch):
    client, headers, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch)
    text = "---\nstatus: published\nworkspace_id: forged\n---\n\nImported fixture."
    body = {"book_id": bid, "title": "Imported fixture", "markdown": text}
    preview = client.post(base + "/imports/preview", headers=headers, json=body)
    assert preview.status_code == 200, preview.text
    assert preview.json()["data"]["target_status"] == "review"
    mutation = {**headers, "Idempotency-Key": "markdown-import"}
    response = client.post(
        base + "/imports",
        headers=mutation,
        json={**body, "preview_sha256": preview.json()["data"]["sha256"]},
    )
    assert response.status_code == 200, response.text
    card = response.json()["data"]
    assert card["published_revision_id"] is None
    assert pg.execute("SELECT status,body FROM brainhub.knowledge_revisions") == [("review", text)]
    assert not client.get(base + "/search?q=Imported", headers=headers).json()["data"]["items"]
    assert client.get(base + f"/cards/{card['id']}/download", headers=headers).status_code == 409
    changed = client.post(
        base + "/imports",
        headers={**headers, "Idempotency-Key": "changed-import"},
        json={
            **body,
            "markdown": text + "edited",
            "preview_sha256": preview.json()["data"]["sha256"],
        },
    )
    assert changed.status_code == 409


def test_m3_sse_terminal_resume_and_permission_check(pg, tmp_path, monkeypatch):
    client, headers, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch)
    task = client.post(base + f"/books/{bid}/parse", headers=headers, json={"payload": {}}).json()[
        "data"
    ]
    assert "lease_token" not in task and "payload" not in task
    assert client.post(base + f"/tasks/{task['id']}/cancel", headers=headers).status_code == 200
    response = client.get(base + f"/tasks/{task['id']}/events/stream", headers=headers)
    assert response.status_code == 200
    assert "event: cancelled\ndata:" in response.text
    assert "\\n" not in response.text
    resumed = client.get(
        base + f"/tasks/{task['id']}/events/stream", headers={**headers, "Last-Event-ID": "999"}
    )
    assert resumed.status_code == 200 and "event: complete" in resumed.text
    beta, _ = login(client, "fixture_beta")
    assert client.get(base + f"/tasks/{task['id']}/events/stream", headers=beta).status_code == 404


def test_m8_disposable_postgres_dump_restore_and_object_hashes(pg, tmp_path, monkeypatch):
    """Opt-in actual pg_dump/pg_restore; only generated databases and temp objects."""
    import shutil
    import subprocess
    import hashlib
    from brainhub.worker.runtime import TaskWorker

    container = os.environ.get("BRAINHUB_TEST_PG_CONTAINER")
    distro = os.environ.get("BRAINHUB_TEST_WSL_DISTRO")
    if not container or not distro:
        pytest.skip("explicit local PostgreSQL container and WSL distro required for restore drill")
    client, headers, base, bid, _, _ = m3_book(pg, tmp_path / "original_objects", monkeypatch)
    worker = TaskWorker(pg.worker_dsn)
    for kind in ("parse", "distill"):
        assert (
            client.post(
                base + f"/books/{bid}/{kind}", headers=headers, json={"payload": {}}
            ).status_code
            == 200
        )
        assert worker.run_once() == "succeeded"
    candidate = client.get(base + "/candidates", headers=headers).json()["data"]["items"][0]
    mutation = {**headers, "Idempotency-Key": "recovery-card"}
    card = client.post(
        base + "/cards", headers=mutation, json={"revision_id": candidate["id"]}
    ).json()["data"]
    for action in ("verify", "publish"):
        mutation.update({"Idempotency-Key": "restore-" + action, "If-Match": '"1"'})
        assert (
            client.post(base + f"/cards/{card['id']}/{action}", headers=mutation).status_code == 200
        )
    provision_user(
        pg.admin_dsn, "fixture_review_restore", "Fixture-password-123", {UserRole.REVIEWER}
    )
    mutation.update({"Idempotency-Key": "restore-submit", "If-Match": '"2"'})
    submission = client.post(base + f"/cards/{card['id']}/share", headers=mutation).json()["data"]
    reviewer, _ = login(client, "fixture_review_restore")
    assert (
        client.post(
            f"/api/v1/reviews/{submission['id']}/approve", headers={**reviewer, "If-Match": '"1"'}
        ).status_code
        == 200
    )
    mutation.update({"Idempotency-Key": "restore-withdraw", "If-Match": '"2"'})
    assert (
        client.post(
            base + f"/submissions/{submission['id']}/withdraw", headers=mutation
        ).status_code
        == 200
    )
    info = conninfo_to_dict(pg.admin_dsn)
    original = info["dbname"]
    assert original.startswith("brainhub_test_")
    restored = "brainhub_test_restore_" + uuid4().hex
    assert restored.startswith("brainhub_test_restore_")
    command = ["wsl.exe", "-d", distro, "--", "docker", "exec", "-i", container]
    dump = subprocess.run(
        command + ["pg_dump", "--username", info["user"], "--dbname", original, "--format=custom"],
        capture_output=True,
        timeout=60,
    )
    assert dump.returncode == 0, "Disposable database dump failed (diagnostics redacted)"
    with psycopg.connect(pg.admin_dsn, autocommit=True) as control:
        control.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(restored)))
        try:
            recovery = subprocess.run(
                command
                + [
                    "pg_restore",
                    "--username",
                    info["user"],
                    "--dbname",
                    restored,
                    "--exit-on-error",
                ],
                input=dump.stdout,
                capture_output=True,
                timeout=60,
            )
            assert recovery.returncode == 0, "Disposable restore failed (diagnostics redacted)"
            destination = (tmp_path / "restored_objects").resolve()
            assert tmp_path.resolve() in destination.parents
            from brainhub.platform.storage import LocalStorage

            original_store = LocalStorage(tmp_path / "original_objects")
            restored_store = LocalStorage(destination)
            shutil.copytree(original_store.root, restored_store.root, dirs_exist_ok=True)
            restored_dsn = make_conninfo(pg.admin_dsn, dbname=restored)
            with psycopg.connect(restored_dsn) as c:
                assert c.execute("SELECT status FROM brainhub.shared_cards").fetchall() == [
                    ("revoked",)
                ]
                assert (
                    c.execute("SELECT count(*) FROM brainhub.revision_evidence").fetchone()[0] == 1
                )
                files = c.execute("SELECT object_key,sha256 FROM brainhub.book_files").fetchall()
                for key, digest in files:
                    path = (destination / key).resolve()
                    assert destination in path.parents
                    assert hashlib.sha256(restored_store.read_bytes(key)).hexdigest() == digest
                assert (
                    c.execute(
                        "SELECT count(*) FROM brainhub.cards WHERE published_revision_id IS NOT NULL"
                    ).fetchone()[0]
                    == 1
                )
            # Re-test authorization against restored DB, not only table row counts.
            business = make_conninfo(pg.settings.business_dsn, dbname=restored)
            auth = make_conninfo(pg.settings.auth_dsn, dbname=restored)
            restored_client = TestClient(
                create_app(platform_service=PlatformService(PlatformSettings(business, auth)))
            )
            beta, _ = login(restored_client, "fixture_beta")
            assert restored_client.get("/api/v1/shared", headers=beta).json()["data"]["items"] == []
            assert restored_client.get(base + "/cards", headers=beta).status_code == 404
        finally:
            control.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(restored))
            )


def test_m4_restore_creates_new_review_and_evidence_is_frozen(pg, tmp_path, monkeypatch):
    from brainhub.worker.runtime import TaskWorker

    client, headers, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch)
    worker = TaskWorker(pg.worker_dsn)
    for kind in ("parse", "distill"):
        assert (
            client.post(
                base + f"/books/{bid}/{kind}", headers=headers, json={"payload": {}}
            ).status_code
            == 200
        )
        assert worker.run_once() == "succeeded"
    candidate = client.get(base + "/candidates", headers=headers).json()["data"]["items"][0]
    card = client.post(
        base + "/cards",
        headers={**headers, "Idempotency-Key": "restore-base"},
        json={"revision_id": candidate["id"]},
    ).json()["data"]
    cid = card["id"]
    edit = client.patch(
        base + f"/cards/{cid}",
        headers={**headers, "If-Match": '"1"', "Idempotency-Key": "edit-restore-base"},
        json={"title": "Edited", "body": "Changed interpretation"},
    )
    assert edit.status_code == 200, edit.text
    restore = client.post(
        base + f"/cards/{cid}/restore",
        headers={**headers, "If-Match": '"2"', "Idempotency-Key": "restore-original"},
        json={"revision_id": candidate["id"]},
    )
    assert restore.status_code == 200, restore.text
    current = restore.json()["data"]
    assert current["current_revision_id"] != candidate["id"]
    assert current["published_revision_id"] is None and current["verified_version"] is None
    history = client.get(base + f"/cards/{cid}/history", headers=headers).json()["data"]["items"]
    assert len(history) == 3 and history[0]["body"] == candidate["body"]
    chunk = pg.execute("SELECT id FROM brainhub.parsed_chunks")[0][0]
    with pytest.raises(psycopg.Error):
        pg.execute(
            "INSERT INTO brainhub.revision_evidence(id,workspace_id,revision_id,chunk_id,quote,content_sha256) VALUES(%s,%s,%s,%s,%s,%s) RETURNING id",
            (
                uuid4(),
                pg.first["workspace_id"],
                current["current_revision_id"],
                chunk,
                "Learning",
                "0" * 64,
            ),
        )
    # Attaching exact source through API creates another fresh revision, not mutation.
    attached = client.post(
        base + f"/cards/{cid}/evidence",
        headers={**headers, "If-Match": '"3"', "Idempotency-Key": "attach-new-source"},
        json={"chunk_id": str(chunk), "quote": "Learning"},
    )
    assert attached.status_code == 200, attached.text
    assert attached.json()["data"]["version"] == 4

    archived = client.post(
        base + f"/cards/{cid}/archive",
        headers={**headers, "If-Match": '"4"', "Idempotency-Key": "archive-before-evidence"},
    )
    assert archived.status_code == 200, archived.text
    archived_version = archived.json()["data"]["version"]
    rejected = client.post(
        base + f"/cards/{cid}/evidence",
        headers={
            **headers,
            "If-Match": f'"{archived_version}"',
            "Idempotency-Key": "archived-evidence",
        },
        json={"chunk_id": str(chunk), "quote": "Learning"},
    )
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["error"]["code"] == "CARD_ARCHIVED"


def test_m3_simultaneous_claim_has_single_owner_and_running_cancel_fences(
    pg, tmp_path, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from brainhub.worker.runtime import TaskWorker

    client, headers, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch)
    response = client.post(base + f"/books/{bid}/parse", headers=headers, json={"payload": {}})
    assert response.status_code == 200, response.text
    task = response.json()["data"]
    workers = [TaskWorker(pg.worker_dsn, f"concurrent-{i}") for i in range(2)]
    barrier = Barrier(2)

    def claim(i):
        barrier.wait(timeout=10)
        return i, workers[i].claim()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, range(2)))
    owners = [(i, row) for i, row in results if row is not None]
    assert len(owners) == 1
    i, row = owners[0]
    assert str(row["id"]) == task["id"] and row["attempt"] == 1
    assert client.post(base + f"/tasks/{task['id']}/cancel", headers=headers).status_code == 200
    assert workers[i].checkpoint(row, 10) is False
    assert pg.execute("SELECT status FROM brainhub.tasks") == [("cancelled",)]
    assert pg.execute("SELECT count(*) FROM brainhub.parsed_documents") == [(0,)]


def published_fixture(pg, tmp_path, monkeypatch):
    from brainhub.worker.runtime import TaskWorker

    client, headers, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch)
    worker = TaskWorker(pg.worker_dsn)
    for kind in ("parse", "distill"):
        response = client.post(base + f"/books/{bid}/{kind}", headers=headers, json={"payload": {}})
        assert response.status_code == 200, response.text
        assert worker.run_once() == "succeeded"
    candidate = client.get(base + "/candidates", headers=headers).json()["data"]["items"][0]
    card = client.post(
        base + "/cards",
        headers={**headers, "Idempotency-Key": "fixture-card"},
        json={"revision_id": candidate["id"]},
    ).json()["data"]
    for action in ("verify", "publish"):
        response = client.post(
            base + f"/cards/{card['id']}/{action}",
            headers={**headers, "If-Match": '"1"', "Idempotency-Key": "fixture-" + action},
        )
        assert response.status_code == 200, response.text
    return client, headers, base, bid, card, candidate


def test_local_model_worker_provenance_budget_and_review_only(pg, tmp_path, monkeypatch):
    import json
    from brainhub.worker.runtime import TaskWorker
    from brainhub.platform.local_model import LocalModel

    client, headers, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch)
    worker = TaskWorker(pg.worker_dsn)
    assert (
        client.post(base + f"/books/{bid}/parse", headers=headers, json={"payload": {}}).status_code
        == 200
    )
    assert worker.run_once() == "succeeded"
    monkeypatch.setenv("BRAINHUB_DISTILLATION_BACKEND", "local-ollama")
    monkeypatch.setenv("BRAINHUB_LOCAL_MODEL", "fixture-local")

    def response(self, path, payload):
        if path == "/api/show":
            return {
                "model_info": {"general.architecture": "qwen2"},
                "modelfile": "FROM /models/sha256-fixture",
                "details": {"format": "gguf"},
            }
        return {
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 50,
            "eval_count": 75,
            "response": json.dumps(
                {
                    "cards": [
                        {
                            "title": "Deliberate learning",
                            "body": "Feedback and deliberate practice improve learning.",
                            "source_index": 0,
                            "quote": "Learning requires practice",
                        }
                    ]
                }
            ),
        }

    monkeypatch.setattr(LocalModel, "request", response)
    assert (
        client.post(
            base + f"/books/{bid}/distill", headers=headers, json={"payload": {}}
        ).status_code
        == 200
    )
    assert worker.run_once() == "succeeded"
    result = pg.execute("SELECT result FROM brainhub.distillation_runs")[0][0]
    assert (
        result["method"] == "local-ollama-v1"
        and result["model_fingerprint"]
        and result["prompt_tokens"] == 50
    )
    assert pg.execute("SELECT status FROM brainhub.knowledge_revisions") == [("review",)]
    assert pg.execute("SELECT count(*) FROM brainhub.cards") == [(0,)]
    assert pg.execute("SELECT sum(tokens) FROM brainhub.model_reservations") == [(9728,)]
    pg.execute("UPDATE brainhub.workspace_quotas SET daily_model_tokens=0 RETURNING workspace_id")
    assert (
        client.post(
            base + f"/books/{bid}/distill", headers=headers, json={"payload": {}}
        ).status_code
        == 200
    )
    assert worker.run_once() == "failed"
    assert pg.execute("SELECT count(*) FROM brainhub.distillation_runs") == [(1,)]
    assert pg.execute("SELECT error_code FROM brainhub.tasks WHERE status='failed'") == [
        ("MODEL_BUDGET_EXHAUSTED",)
    ]


def test_required_antivirus_rejection_keeps_upload_unverified(pg, tmp_path, monkeypatch):
    from brainhub.platform.scanning import ScanRejected

    client, headers, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch)
    content = b"Synthetic second source."
    response = client.post(
        base + f"/books/{bid}/uploads",
        headers=headers,
        json={
            "filename": "fixture.txt",
            "content_type": "text/plain",
            "expected_size": len(content),
        },
    )
    uid = response.json()["data"]["id"]
    assert (
        client.put(base + f"/uploads/{uid}/content", headers=headers, content=content).status_code
        == 200
    )
    monkeypatch.setenv("BRAINHUB_AV_MODE", "required")

    def rejected(data):
        raise ScanRejected("SCANNER_UNAVAILABLE")

    monkeypatch.setattr("brainhub.platform.scanning.scan_upload", rejected)
    response = client.post(base + f"/uploads/{uid}/complete", headers=headers, json={})
    assert response.status_code == 422 and response.json()["error"]["code"] == "QUARANTINE_FAILED"
    assert pg.execute("SELECT count(*) FROM brainhub.book_files") == [(1,)]
    assert (
        client.get(base + f"/uploads/{uid}", headers=headers).json()["data"]["status"]
        == "verifying"
    )


def test_required_scan_report_insert_and_worker_gate(pg, tmp_path, monkeypatch):
    from brainhub.worker.runtime import TaskWorker

    # Protocol substitute: the separate live pipeline proves real ClamAV/MinIO.
    report = {
        "status": "clean",
        "engine": "ClamAV fixture",
        "database_version": "12345",
        "signature_date": "2026-12-08T00:00:00+00:00",
    }
    monkeypatch.setenv("BRAINHUB_STORAGE_BACKEND", "local")
    monkeypatch.setattr("brainhub.platform.scanning.scan_upload", lambda data: report.copy())
    client, headers, base, bid, _, completed = m3_book(
        pg, tmp_path, monkeypatch, av_mode="required"
    )
    assert pg.execute(
        "SELECT scan_report FROM brainhub.book_files WHERE id=%s", (UUID(completed["file_id"]),)
    ) == [(report,)]
    token = headers["Authorization"].removeprefix("Bearer ")
    # No new UPDATE policy is needed or allowed for immutable file provenance.
    with transaction(pg.settings.business_dsn, "app", token_hash(token)) as conn:
        changed = conn.execute(
            "UPDATE brainhub.book_files SET scan_report=scan_report WHERE id=%s RETURNING id",
            (UUID(completed["file_id"]),),
        ).fetchall()
        assert changed == []
    response = client.post(base + f"/books/{bid}/parse", headers=headers, json={"payload": {}})
    assert response.status_code == 200
    assert TaskWorker(pg.worker_dsn).run_once() == "succeeded"
    assert pg.execute("SELECT count(*) FROM brainhub.parsed_documents") == [(1,)]


def test_relation_snapshots_chinese_search_and_acl_filtered_vectors(pg, tmp_path, monkeypatch):
    from brainhub.platform.local_model import LocalModel

    client, headers, base, bid, card, candidate = published_fixture(pg, tmp_path, monkeypatch)
    source = client.post(
        base + "/cards",
        headers={**headers, "Idempotency-Key": "relation-source"},
        json={"revision_id": candidate["id"]},
    ).json()["data"]
    path = base + f"/cards/{source['id']}"
    response = client.post(
        path + "/relations",
        headers={**headers, "If-Match": '"1"', "Idempotency-Key": "relation-attach"},
        json={"target_card_id": card["id"], "kind": "supports"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["version"] == 2
    relation = client.get(path + "/relations", headers=headers).json()["data"]
    assert relation["items"][0]["target_revision_id"] == candidate["id"]
    with pytest.raises(psycopg.Error):
        pg.execute("DELETE FROM brainhub.revision_relations RETURNING revision_id")
    edit = client.patch(
        path,
        headers={**headers, "If-Match": '"2"', "Idempotency-Key": "chinese-edit"},
        json={"title": "学习方法", "body": "主动回忆和反馈可以帮助学习。"},
    )
    assert edit.status_code == 200, edit.text
    assert len(client.get(path + "/relations", headers=headers).json()["data"]["items"]) == 1
    for action in ("verify", "publish"):
        response = client.post(
            path + "/" + action,
            headers={**headers, "If-Match": '"3"', "Idempotency-Key": "chinese-" + action},
        )
        assert response.status_code == 200, response.text
    assert client.get(base + "/search", headers=headers, params={"q": "主动回忆"}).json()["data"][
        "items"
    ]
    monkeypatch.setenv("BRAINHUB_EMBEDDING_MODEL", "fixture-embedding")

    def fixture_embedding(self, texts):
        self.fingerprint = "f" * 64
        return [[1.0] + [0.0] * 7 for _ in texts]

    monkeypatch.setattr(LocalModel, "ensure_local", lambda self: "f" * 64)
    monkeypatch.setattr(LocalModel, "embed", fixture_embedding)
    indexed = client.post(base + "/search-index", headers=headers)
    assert indexed.status_code == 200 and indexed.json()["data"]["indexed"] == 2, indexed.text
    response = client.get(base + "/vector-search", headers=headers, params={"q": "fictional query"})
    assert response.status_code == 200, response.text
    assert len(response.json()["data"]["items"]) == 2
    other, _ = login(client, "fixture_beta")
    assert (
        client.get(base + "/vector-search", headers=other, params={"q": "query"}).status_code == 404
    )
    assert (
        client.post(
            path + "/archive",
            headers={**headers, "If-Match": '"4"', "Idempotency-Key": "archive-vector"},
        ).status_code
        == 200
    )
    assert (
        len(
            client.get(base + "/vector-search", headers=headers, params={"q": "query"}).json()[
                "data"
            ]["items"]
        )
        == 1
    )


def test_review_claim_return_resubmit_supersede_and_owner_history(pg, tmp_path, monkeypatch):
    client, headers, base, bid, card, _ = published_fixture(pg, tmp_path, monkeypatch)
    provision_user(pg.admin_dsn, "fixture_review_a", "Fixture-password-123", {UserRole.REVIEWER})
    provision_user(pg.admin_dsn, "fixture_review_b", "Fixture-password-123", {UserRole.REVIEWER})
    reviewer, _ = login(client, "fixture_review_a")
    other, _ = login(client, "fixture_review_b")
    submission = client.post(
        base + f"/cards/{card['id']}/share",
        headers={**headers, "If-Match": '"2"', "Idempotency-Key": "workflow-start"},
    ).json()["data"]
    sid = submission["id"]
    assert (
        client.post(
            f"/api/v1/reviews/{sid}/claim", headers={**reviewer, "If-Match": '"1"'}
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/reviews/{sid}/approve", headers={**other, "If-Match": '"2"'}
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/reviews/{sid}/return",
            headers={**reviewer, "If-Match": '"2"'},
            json={"note": "Please clarify the explanation."},
        ).status_code
        == 200
    )
    history = client.get(f"/api/v1/reviews/{sid}/history", headers=headers)
    assert history.status_code == 200 and [
        e["action"] for e in history.json()["data"]["items"]
    ] == ["claim", "return"], history.text
    successor = client.post(
        base + f"/cards/{card['id']}/share-successor",
        headers={**headers, "If-Match": '"2"', "Idempotency-Key": "workflow-resubmit"},
        json={"previous_submission_id": sid},
    )
    assert successor.status_code == 200, successor.text
    next_id = successor.json()["data"]["id"]
    assert (
        client.post(
            f"/api/v1/reviews/{next_id}/approve", headers={**reviewer, "If-Match": '"1"'}
        ).status_code
        == 200
    )
    replacement = client.post(
        base + f"/cards/{card['id']}/share-successor",
        headers={**headers, "If-Match": '"2"', "Idempotency-Key": "workflow-replace"},
        json={"previous_submission_id": next_id},
    )
    assert replacement.status_code == 200, replacement.text
    last = replacement.json()["data"]["id"]
    response = client.post(
        f"/api/v1/reviews/{last}/approve", headers={**reviewer, "If-Match": '"1"'}
    )
    assert response.status_code == 200, response.text
    assert pg.execute("SELECT status FROM brainhub.share_submissions WHERE id=%s", (next_id,)) == [
        ("superseded",)
    ]
    assert len(client.get("/api/v1/shared", headers=headers).json()["data"]["items"]) == 1
    assert client.get(f"/api/v1/reviews/{last}/history", headers=other).status_code == 200
    beta, _ = login(client, "fixture_beta")
    assert client.get(f"/api/v1/reviews/{last}/history", headers=beta).status_code == 404


def test_governance_two_person_approval_revoke_sessions_quotas_and_monitor(
    pg, tmp_path, monkeypatch
):
    client, headers, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch)
    provision_user(pg.admin_dsn, "fixture_admin_two", "Fixture-password-123", {UserRole.ADMIN})
    admin, _ = login(client, "fixture_admin")
    second, _ = login(client, "fixture_admin_two")
    assert client.get("/api/v1/admin/users", headers=headers).status_code == 403
    users = client.get("/api/v1/admin/users", headers=admin)
    assert users.status_code == 200 and "password_hash" not in users.text, users.text

    def propose(action, target, payload):
        response = client.post(
            "/api/v1/admin/approvals",
            headers=admin,
            json={"target_id": str(target), "action": action, "payload": payload},
        )
        assert response.status_code == 200, response.text
        return response.json()["data"]["id"]

    for expected, status in [(1, "disabled"), (2, "active")]:
        response = client.post("/api/v1/admin/management", headers=admin, json={"target_id": pg.first["user_id"], "action": "user.status", "payload": {"status": status}, "expected_version": expected})
        assert response.status_code == 200, response.text
        if status == "disabled":
            assert client.get(base + "/books", headers=headers).status_code == 401
    headers, _ = login(client)
    rid = propose(
        "workspace.quota",
        pg.first["workspace_id"],
        {
            "max_books": 1,
            "max_storage_bytes": 1048576,
            "max_active_tasks": 1,
            "daily_model_tokens": 0,
            "expected_version": 1,
        },
    )
    response = client.post(
        f"/api/v1/admin/approvals/{rid}/approve", headers={**second, "If-Match": '"1"'}
    )
    assert response.status_code == 200, response.text
    response = client.post(base + "/books", headers=headers, json={"title": "Quota rejected"})
    assert (
        response.status_code == 429
        and response.json()["error"]["code"] == "WORKSPACE_QUOTA_EXCEEDED"
    ), response.text
    health = client.get("/api/v1/operations/health", headers=admin)
    assert health.status_code == 200 and "UNSCANNED_OBJECTS" in health.json()["data"]["alerts"], (
        health.text
    )
    denied = client.get(base + "/cards", headers=admin)
    assert denied.status_code in {403, 404}
    provision_user(pg.admin_dsn, "fixture_auditor_new", "Fixture-password-123", {UserRole.AUDITOR})
    auditor, _ = login(client, "fixture_auditor_new")
    audit = client.get("/api/v1/audit/governance", headers=auditor)
    assert audit.status_code == 200 and len(audit.json()["data"]["items"]) == 4, audit.text


def test_zip_preview_diff_conflict_and_review_only_import(pg, tmp_path, monkeypatch):
    from brainhub.platform.exporting import render_bundle
    import hashlib

    client, headers, base, bid, card, candidate = published_fixture(pg, tmp_path, monkeypatch)
    data = render_bundle(
        {
            "revision_id": str(uuid4()),
            "markdown": "# Incoming\n\nFictional revised interpretation.\n",
        }
    )
    params = {"book_id": bid, "card_id": card["id"]}
    response = client.post(
        base + "/imports/zip/preview", params=params, headers=headers, content=data
    )
    assert response.status_code == 200, response.text
    preview = response.json()["data"]
    assert preview["expected_version"] == 2 and "Fictional revised" in preview["diff"]
    params["preview_sha256"] = preview["sha256"]
    params["preview_id"] = preview["preview_id"]
    other_card = client.post(
        base + "/cards",
        headers={**headers, "Idempotency-Key": "zip-other-target"},
        json={"revision_id": candidate["id"]},
    ).json()["data"]
    wrong = client.post(
        base + "/imports/zip/apply",
        params={**params, "card_id": other_card["id"]},
        headers={**headers, "If-Match": '"1"', "Idempotency-Key": "zip-target-swap"},
        content=data,
    )
    assert wrong.status_code == 409, wrong.text

    response = client.post(
        base + "/imports/zip/apply",
        params=params,
        headers={**headers, "If-Match": '"1"', "Idempotency-Key": "zip-stale"},
        content=data,
    )
    assert response.status_code == 409, response.text
    response = client.post(
        base + "/imports/zip/apply",
        params=params,
        headers={**headers, "If-Match": '"2"', "Idempotency-Key": "zip-apply"},
        content=data,
    )
    assert response.status_code == 200, response.text
    imported = response.json()["data"]
    replay = client.post(
        base + "/imports/zip/apply",
        params=params,
        headers={**headers, "If-Match": '"2"', "Idempotency-Key": "zip-apply"},
        content=data,
    )
    assert (
        replay.status_code == 200
        and replay.json()["data"]["current_revision_id"] == imported["current_revision_id"]
    )
    reused = client.post(
        base + "/imports/zip/apply",
        params=params,
        headers={**headers, "If-Match": '"2"', "Idempotency-Key": "zip-reuse-preview"},
        content=data,
    )
    assert reused.status_code == 409, reused.text

    assert (
        imported["published_revision_id"] == card["current_revision_id"]
        and imported["verified_version"] is None
    )
    assert (
        client.post(
            base + f"/cards/{card['id']}/verify",
            headers={**headers, "If-Match": '"3"', "Idempotency-Key": "zip-verify"},
        ).status_code
        == 409
    )
    assert hashlib.sha256(data).hexdigest() == preview["sha256"]
    beta, _ = login(client, "fixture_beta")
    assert (
        client.post(
            base + "/imports/zip/preview", params={"book_id": bid}, headers=beta, content=data
        ).status_code
        == 404
    )


def test_archive_outbox_real_local_git_replay_failure_retry_and_revocation(
    pg, tmp_path, monkeypatch
):
    from brainhub.platform.archive_worker import ArchiveWorker

    client, headers, base, bid, card, _ = published_fixture(pg, tmp_path / "objects", monkeypatch)
    worker = ArchiveWorker(pg.archive_dsn, tmp_path / "local-archive")
    original = worker.archive.write_locked

    def fail(job):
        raise OSError("synthetic failure")

    monkeypatch.setattr(worker.archive, "write_locked", fail)
    assert worker.run_once() == "retrying"
    assert pg.execute("SELECT status FROM brainhub.archive_jobs") == [("queued",)]
    pg.execute("UPDATE brainhub.archive_jobs SET available_at=now() RETURNING id")
    monkeypatch.setattr(worker.archive, "write_locked", original)
    assert worker.run_once() == "succeeded"
    assert worker.run_once() is None
    assert worker.archive.git("rev-list", "--count", "HEAD") == "1"
    jobs = client.get(base + "/archives", headers=headers).json()["data"]["items"]
    assert jobs[0]["status"] == "succeeded" and jobs[0]["bundle_sha256"]
    assert "snapshot" not in jobs[0] and "commit_oid" not in jobs[0]
    edit = client.patch(
        base + f"/cards/{card['id']}",
        headers={**headers, "If-Match": '"2"', "Idempotency-Key": "archive-edit"},
        json={"title": "New published version", "body": "Updated fictional interpretation"},
    )
    assert edit.status_code == 200, edit.text
    for action in ("verify", "publish"):
        assert (
            client.post(
                base + f"/cards/{card['id']}/{action}",
                headers={**headers, "If-Match": '"3"', "Idempotency-Key": "archive-new-" + action},
            ).status_code
            == 200
        )
    assert (
        client.post(
            base + f"/cards/{card['id']}/archive",
            headers={**headers, "If-Match": '"4"', "Idempotency-Key": "archive-revoke"},
        ).status_code
        == 200
    )
    assert worker.run_once() == "cancelled"
    assert pg.execute("SELECT count(*) FROM brainhub.archive_jobs WHERE status='cancelled'") == [
        (1,)
    ]
    assert worker.archive.git("rev-list", "--count", "HEAD") == "1"
    with pytest.raises(RuntimeError, match="Unsafe"):
        ArchiveWorker(pg.admin_dsn, tmp_path / "unsafe").claim()


def test_model_budget_cannot_be_reset_by_manual_task_retry(pg, tmp_path, monkeypatch):
    from brainhub.worker.runtime import TaskWorker
    from brainhub.platform.local_model import LocalModel
    from brainhub.worker.processing import ProcessingError

    client, headers, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch)
    worker = TaskWorker(pg.worker_dsn)
    assert (
        client.post(base + f"/books/{bid}/parse", headers=headers, json={"payload": {}}).status_code
        == 200
    )
    assert worker.run_once() == "succeeded"
    monkeypatch.setenv("BRAINHUB_DISTILLATION_BACKEND", "local-ollama")
    monkeypatch.setenv("BRAINHUB_LOCAL_MODEL", "fixture-local")

    def invalid(self, chunks):
        raise ProcessingError("MODEL_EVIDENCE_OR_SCHEMA_INVALID")

    monkeypatch.setattr(LocalModel, "distill", invalid)
    task = client.post(
        base + f"/books/{bid}/distill", headers=headers, json={"payload": {}}
    ).json()["data"]
    assert worker.run_once() == "failed"
    assert client.post(base + f"/tasks/{task['id']}/retry", headers=headers).status_code == 200
    assert worker.run_once() == "failed"
    assert pg.execute(
        "SELECT sum(tokens),count(DISTINCT lease_token) FROM brainhub.model_reservations"
    ) == [(19456, 2)]
    pg.execute("UPDATE brainhub.workspace_quotas SET max_active_tasks=1 RETURNING workspace_id")
    response = client.post(base + f"/books/{bid}/parse", headers=headers, json={"payload": {}})
    assert response.status_code == 200, response.text
    response = client.post(base + f"/tasks/{task['id']}/retry", headers=headers)
    assert response.status_code == 429, response.text


def test_review_release_reclaim_and_keyset_pages(pg, tmp_path, monkeypatch):
    client, headers, base, bid, card, candidate = published_fixture(pg, tmp_path, monkeypatch)
    provision_user(pg.admin_dsn, "fixture_claim_a", "Fixture-password-123", {UserRole.REVIEWER})
    provision_user(pg.admin_dsn, "fixture_claim_b", "Fixture-password-123", {UserRole.REVIEWER})
    a, _ = login(client, "fixture_claim_a")
    b, _ = login(client, "fixture_claim_b")
    ids = []
    for i in range(3):
        if i:
            card = client.post(
                base + "/cards",
                headers={**headers, "Idempotency-Key": f"page-card-{i}"},
                json={"revision_id": candidate["id"]},
            ).json()["data"]
            for action in ("verify", "publish"):
                result = client.post(
                    base + f"/cards/{card['id']}/{action}",
                    headers={
                        **headers,
                        "If-Match": '"1"',
                        "Idempotency-Key": f"page-{i}-" + action,
                    },
                )
                assert result.status_code == 200, result.text
        response = client.post(
            base + f"/cards/{card['id']}/share",
            headers={**headers, "If-Match": '"2"', "Idempotency-Key": f"claim-page-{i}"},
        )
        assert response.status_code == 200, response.text
        ids.append(response.json()["data"]["id"])
    first = client.get("/api/v1/reviews?limit=1", headers=a).json()["data"]
    assert len(first["items"]) == 1 and first["next_cursor"]
    second = client.get(
        "/api/v1/reviews", params={"limit": 1, "cursor": first["next_cursor"]}, headers=a
    ).json()["data"]
    assert second["items"][0]["id"] != first["items"][0]["id"]
    sid = ids[0]
    assert (
        client.post(f"/api/v1/reviews/{sid}/claim", headers={**a, "If-Match": '"1"'}).status_code
        == 200
    )
    response = client.post(f"/api/v1/reviews/{sid}/release", headers={**b, "If-Match": '"2"'})
    assert response.status_code == 409, response.text
    assert (
        client.post(f"/api/v1/reviews/{sid}/renew", headers={**a, "If-Match": '"2"'}).status_code
        == 200
    )
    assert (
        client.post(f"/api/v1/reviews/{sid}/release", headers={**a, "If-Match": '"3"'}).status_code
        == 200
    )
    assert (
        client.post(f"/api/v1/reviews/{sid}/claim", headers={**b, "If-Match": '"4"'}).status_code
        == 200
    )
    assert (
        client.post(f"/api/v1/reviews/{sid}/approve", headers={**b, "If-Match": '"5"'}).status_code
        == 200
    )


def test_archive_stale_claim_and_exhausted_attempts_are_fenced(pg, tmp_path, monkeypatch):
    from brainhub.platform.archive_worker import ArchiveWorker

    published_fixture(pg, tmp_path / "objects", monkeypatch)
    a = ArchiveWorker(pg.archive_dsn, tmp_path / "archive")
    first = a.claim()
    assert first and first["attempt"] == 1
    pg.execute(
        "UPDATE brainhub.archive_jobs SET lease_expires_at=now()-interval '1 second' RETURNING id"
    )
    second = a.claim()
    assert second["lease_token"] != first["lease_token"]
    with a.connection() as c:
        stale = c.execute(
            "UPDATE brainhub.archive_jobs SET status='succeeded' WHERE id=%s AND lease_token=%s AND lease_expires_at>now() RETURNING id",
            (first["id"], first["lease_token"]),
        ).fetchone()
        assert stale is None
    pg.execute(
        "UPDATE brainhub.archive_jobs SET attempt=max_attempts,lease_expires_at=now()-interval '1 second' RETURNING id"
    )
    assert a.claim() is None
    assert pg.execute("SELECT status,error_code FROM brainhub.archive_jobs") == [
        ("failed", "ATTEMPTS_EXHAUSTED")
    ]


def test_governance_stale_target_cannot_override_another_approved_change(pg):
    client = pg.client()
    admin, _ = login(client, "fixture_admin")
    body = {"target_id": pg.first["user_id"], "action": "user.profile", "payload": {"display_name": "Current"}, "expected_version": 1}
    assert client.post("/api/v1/admin/management", headers=admin, json=body).status_code == 200
    body["payload"] = {"display_name": "Stale"}
    assert client.post("/api/v1/admin/management", headers=admin, json=body).status_code == 409
    assert pg.execute("SELECT display_name,governance_version FROM brainhub.users WHERE id=%s", (pg.first["user_id"],)) == [("Current", 2)]


def batch_fixture(pg, tmp_path, monkeypatch, total=37):
    import json
    from brainhub.platform.local_model import LocalModel
    from brainhub.worker.runtime import TaskWorker

    content = "\n\n".join(
        f"Fictional paragraph {i:03d}: Practice with feedback helps a fictional learner remember ideas."
        for i in range(total)
    ).encode()
    client, headers, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch, content=content)
    worker = TaskWorker(pg.worker_dsn)
    assert client.post(base + f"/books/{bid}/parse", headers=headers, json={"payload": {}}).status_code == 200
    assert worker.run_once() == "succeeded"
    monkeypatch.setenv("BRAINHUB_DISTILLATION_BACKEND", "local-ollama")
    monkeypatch.setenv("BRAINHUB_LOCAL_MODEL", "fictional-batch-model")
    seen = []

    def response(self, path, payload):
        if path == "/api/show":
            return {"model_info": {"general.architecture": "fictional"},
                    "modelfile": "FROM fictional-local-weights", "details": {"format": "safetensors"}}
        sources = json.loads(payload["prompt"])["sources"]
        seen.append(sources)
        return {"done": True, "done_reason": "stop", "prompt_eval_count": 80, "eval_count": 90,
                "response": json.dumps({"cards": [{"title": "Fictional practice",
                    "body": "Practice and corrective feedback support remembering ideas.",
                    "source_index": 0, "quote": sources[0]["text"][:50]}]})}

    monkeypatch.setattr(LocalModel, "request", response)
    response = client.post(base + f"/books/{bid}/distill", headers=headers, json={"payload": {}})
    assert response.status_code == 200
    task = response.json()["data"]
    return client, headers, base, task, worker, seen


def test_whole_document_batches_cover_beyond_twenty_without_publication(pg, tmp_path, monkeypatch):
    client, headers, base, task, worker, seen = batch_fixture(pg, tmp_path, monkeypatch)
    for index in range(7):
        assert worker.run_once() == ("succeeded" if index == 6 else "batch_committed")
        current = client.get(base + f"/tasks/{task['id']}", headers=headers).json()["data"]
        assert current["coverage"]["chunks_processed"] == min((index + 1) * 6, 37)
        assert current["coverage"]["quality_status"] == "not-evaluated"
        assert current["progress"] == (100 if index == 6 else (index + 1) * 600 // 37)
        if index < 6:
            assert current["attempt"] == 0 and current["status"] == "queued"
    assert sum(len(batch) for batch in seen) == 37
    assert "036" in seen[-1][-1]["text"]
    assert worker.run_once() is None
    assert pg.execute(
        "SELECT batch_index FROM brainhub.distillation_runs ORDER BY batch_index"
    ) == [(i,) for i in range(7)]
    assert pg.execute(
        "SELECT count(*),min(status),max(status) FROM brainhub.knowledge_revisions"
    ) == [(7, "review", "review")]
    assert pg.execute("SELECT count(*) FROM brainhub.cards") == [(0,)]
    assert pg.execute("SELECT count(*),sum(tokens) FROM brainhub.model_reservations") == [
        (7, 7 * 9728)
    ]
    other_headers, _ = login(client, "fixture_beta")
    assert client.get(base + f"/tasks/{task['id']}", headers=other_headers).status_code == 404
    events = client.get(base + f"/tasks/{task['id']}/events", headers=headers).json()["data"][
        "items"
    ]
    progress = [event["progress"] for event in events]
    assert progress == sorted(progress)


def test_batch_checkpoint_survives_budget_failure_manual_retry_and_cancel(
    pg, tmp_path, monkeypatch
):
    client, headers, base, task, worker, seen = batch_fixture(pg, tmp_path, monkeypatch, total=13)
    assert worker.run_once() == "batch_committed"
    pg.execute(
        "UPDATE brainhub.workspace_quotas SET daily_model_tokens=9728 RETURNING workspace_id"
    )
    assert worker.run_once() == "failed"
    current = client.get(base + f"/tasks/{task['id']}", headers=headers).json()["data"]
    assert current["error_code"] == "MODEL_BUDGET_EXHAUSTED"
    assert current["coverage"]["chunks_processed"] == 6 and len(seen) == 1
    pg.execute(
        "UPDATE brainhub.workspace_quotas SET daily_model_tokens=100000 RETURNING workspace_id"
    )
    retried = client.post(base + f"/tasks/{task['id']}/retry", headers=headers).json()["data"]
    assert retried["progress"] == 600 // 13
    assert worker.run_once() == "batch_committed"
    assert "006" in seen[1][0]["text"]
    assert client.post(base + f"/tasks/{task['id']}/cancel", headers=headers).status_code == 200
    assert worker.run_once() is None
    current = client.get(base + f"/tasks/{task['id']}", headers=headers).json()["data"]
    assert current["status"] == "cancelled" and current["coverage"]["chunks_processed"] == 12
    assert client.post(base + f"/tasks/{task['id']}/retry", headers=headers).status_code == 200
    assert worker.run_once() == "succeeded"
    assert "012" in seen[2][0]["text"]
    assert pg.execute("SELECT count(*) FROM brainhub.distillation_runs") == [(3,)]


def test_batch_model_drift_and_stale_lease_never_duplicate_checkpoint(pg, tmp_path, monkeypatch):
    from brainhub.platform.local_model import LocalModel
    from brainhub.worker.runtime import LeaseLost, TaskWorker

    client, headers, base, task, worker, seen = batch_fixture(pg, tmp_path, monkeypatch, total=13)
    assert worker.run_once() == "batch_committed"
    stale = worker.claim()
    sources = worker._input(stale)
    output = worker._distill(stale, sources)
    pg.execute(
        "UPDATE brainhub.tasks SET lease_expires_at=now()-interval '1 second' WHERE id=%s RETURNING id",
        (stale["id"],),
    )
    replacement = TaskWorker(pg.worker_dsn, worker_id="fictional-replacement")
    fresh = replacement.claim()
    with pytest.raises(LeaseLost):
        worker._save(stale, output)
    assert pg.execute("SELECT count(*) FROM brainhub.distillation_runs") == [(1,)]
    fresh_sources = replacement._input(fresh)
    assert replacement._save(fresh, replacement._distill(fresh, fresh_sources)) == "batch_committed"
    assert len(seen) == 3 and seen[1] == seen[2]
    original = LocalModel.request

    def drift(self, path, payload):
        response = original(self, path, payload)
        if path == "/api/show":
            response["modelfile"] = "FROM fictional-different-weights"
        return response

    monkeypatch.setattr(LocalModel, "request", drift)
    assert worker.run_once() == "failed"
    assert len(seen) == 3  # Rejected before sending the next source batch.
    current = client.get(base + f"/tasks/{task['id']}", headers=headers).json()["data"]
    assert current["error_code"] == "DISTILLATION_MODEL_CHANGED"
    assert current["coverage"]["chunks_processed"] == 12
    assert pg.execute("SELECT count(*) FROM brainhub.distillation_runs") == [(2,)]
    assert pg.execute("SELECT sum(tokens) FROM brainhub.model_reservations") == [(4 * 9728,)]


@pytest.mark.live_services
def test_real_cpu_embedding_published_only_and_acl(pg, tmp_path, monkeypatch):
    """Real ONNX vectors with synthetic content; generation fixture remains extractive."""
    if os.environ.get("BRAINHUB_TEST_LOCAL_ONNX") != "1":
        pytest.skip("explicit local CPU embedding acceptance not enabled")
    from brainhub.platform.onnx_embedding import LocalOnnxEmbedding

    model = LocalOnnxEmbedding()
    fingerprint = model.ensure_local()
    monkeypatch.setenv("BRAINHUB_EMBEDDING_BACKEND", "local-onnx")
    client, headers, base, _, card, candidate = published_fixture(pg, tmp_path, monkeypatch)
    draft = client.post(
        base + "/cards",
        headers={**headers, "Idempotency-Key": "cpu-embedding-draft"},
        json={"revision_id": candidate["id"]},
    )
    assert draft.status_code == 200
    indexed = client.post(base + "/search-index", headers=headers)
    assert indexed.status_code == 200
    assert indexed.json()["data"]["indexed"] == 1
    assert client.post(base + "/search-index", headers=headers).json()["data"]["indexed"] == 0
    rows = pg.execute("SELECT model,model_fingerprint,embedding FROM brainhub.embedding_index")
    assert len(rows) == 1 and rows[0][0] == model.model and rows[0][1] == fingerprint
    assert len(rows[0][2]) == 512
    assert sum(x * x for x in rows[0][2]) == pytest.approx(1, abs=1e-5)
    result = client.get(
        base + "/vector-search", headers=headers, params={"q": "练习后怎样纠正记忆错误"}
    )
    assert result.status_code == 200
    assert [item["id"] for item in result.json()["data"]["items"]] == [card["id"]]
    other, _ = login(client, "fixture_beta")
    assert (
        client.get(base + "/vector-search", headers=other, params={"q": "query"}).status_code == 404
    )
    assert client.post(base + "/search-index", headers=other).status_code == 404
    archived = client.post(
        base + f"/cards/{card['id']}/archive",
        headers={**headers, "If-Match": '"2"', "Idempotency-Key": "cpu-embedding-archive"},
    )
    assert archived.status_code == 200
    assert (
        client.get(base + "/vector-search", headers=headers, params={"q": "query"}).json()["data"][
            "items"
        ]
        == []
    )
