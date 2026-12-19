"""Real direct user management and multi-user workspace grants in temporary DBs."""
from uuid import uuid4
import pytest
from test_postgres import pg as postgres_fixture, login
from brainhub.api.contracts import UserRole
from brainhub.platform.admin import provision_user

pg = postgres_fixture
pytestmark = pytest.mark.postgres


def manage(client, headers, action, target, payload, version=1):
    return client.post("/api/v1/admin/management", headers=headers, json={
        "target_id": target, "action": action, "payload": payload, "expected_version": version})


def operator(pg, client):
    provision_user(pg.admin_dsn, "fictional_ops", "Fixture-password-123", {UserRole.OPS})
    return login(client, "fictional_ops")[0]


def test_admin_and_ops_create_directly_eight_char_password_force_change(pg):
    client = pg.client()
    admin, _ = login(client, "fixture_admin")
    ops = operator(pg, client)
    for index, headers in enumerate([admin, ops]):
        response = client.post("/api/v1/admin/users", headers=headers, json={
            "login_name": f"fictional_new_{index}", "display_name": "Fictional learner",
            "roles": ["user"], "temporary_password": "Eight123"})
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["status"] == "applied" and data["workspace_id"]
        login_response = client.post("/api/v1/auth/login", json={"login_name": f"fictional_new_{index}", "password": "Eight123"})
        token = login_response.json()["data"]["access_token"]
        user = {"Authorization": "Bearer " + token}
        assert client.get("/api/v1/auth/me", headers=user).json()["data"]["must_change_password"]
        assert client.get("/api/v1/workspaces", headers=user).status_code == 403
        changed = client.post("/api/v1/auth/password", headers=user, json={"current_password": "Eight123", "new_password": "Other123"})
        assert changed.status_code == 204, changed.text
        assert client.get("/api/v1/auth/me", headers=user).status_code == 401
    assert pg.execute("SELECT count(*) FROM brainhub.governance_requests")[0][0] == 0
    assert pg.execute("SELECT count(*) FROM brainhub.credential_proposals")[0][0] == 0


def test_reset_directly_revokes_sessions_and_checks_version(pg):
    client = pg.client()
    ops = operator(pg, client)
    user, _ = login(client)
    target = pg.first["user_id"]
    path = f"/api/v1/admin/users/{target}/password-reset"
    response = client.post(path, headers=ops, json={"temporary_password": "Eight123", "expected_version": 1})
    assert response.status_code == 200 and response.json()["data"]["status"] == "applied"
    assert client.get("/api/v1/auth/me", headers=user).status_code == 401
    assert client.post(path, headers=ops, json={"temporary_password": "Other123", "expected_version": 1}).status_code == 409
    assert "Eight123" not in client.get("/api/v1/admin/users", headers=ops).text


def test_workspace_grant_multiple_users_revocation_and_isolation(pg):
    client = pg.client()
    ops = operator(pg, client)
    first, _ = login(client)
    second, _ = login(client, "fixture_beta")
    wid, target = pg.first["workspace_id"], pg.second["user_id"]
    assert client.get(f"/api/v1/workspaces/{wid}", headers=second).status_code == 404
    response = manage(client, ops, "workspace.member", wid, {"user_id": target, "status": "active"})
    assert response.status_code == 200, response.text
    spaces = client.get("/api/v1/workspaces", headers=second).json()["data"]["items"]
    assert len(spaces) == 2
    assert client.get(f"/api/v1/workspaces/{wid}", headers=second).status_code == 200
    created = client.post(f"/api/v1/workspaces/{wid}/books", headers=second, json={"title": "Fictional member book"})
    assert created.status_code == 200, created.text
    assert len(client.get(f"/api/v1/workspaces/{wid}/books", headers=first).json()["data"]["items"]) == 1
    response = manage(client, ops, "workspace.member", wid, {"user_id": target, "status": "removed"}, 2)
    assert response.status_code == 200
    assert client.get(f"/api/v1/workspaces/{wid}/books", headers=second).status_code == 404
    assert len(client.get("/api/v1/workspaces", headers=second).json()["data"]["items"]) == 1
    assert client.get(f"/api/v1/workspaces/{pg.second['workspace_id']}", headers=first).status_code == 404
    assert manage(client, ops, "workspace.member", wid, {"user_id": pg.first["user_id"], "status": "removed"}, 3).status_code == 422
    assert manage(client, ops, "workspace.member", wid, {"user_id": target, "status": "active"}, 1).status_code == 409


def test_nonoperators_cannot_manage_or_grant_and_last_admin_protected(pg):
    client = pg.client()
    ops = operator(pg, client)
    for role in [UserRole.USER, UserRole.REVIEWER, UserRole.AUDITOR]:
        name = "fictional_" + role.value
        provision_user(pg.admin_dsn, name, "Fixture-password-123", {role})
        headers, _ = login(client, name)
        assert client.get("/api/v1/admin/users", headers=headers).status_code == 403
        assert client.get("/api/v1/admin/workspaces", headers=headers).status_code == 403
        assert manage(client, headers, "user.profile", pg.first["user_id"], {"display_name": "Unauthorized"}).status_code == 403
        assert manage(client, headers, "workspace.member", pg.first["workspace_id"], {"user_id": pg.second["user_id"], "status": "active"}).status_code == 403
    assert manage(client, ops, "user.status", pg.admin_user["user_id"], {"status": "disabled"}).status_code == 403
    assert client.get(f"/api/v1/admin/users/{uuid4()}", headers=ops).status_code == 404


def test_direct_edit_status_roles_space_management_and_no_user_approvals(pg):
    client = pg.client()
    ops = operator(pg, client)
    admin, _ = login(client, "fixture_admin")
    target, wid = pg.first["user_id"], pg.first["workspace_id"]
    assert manage(client, ops, "user.profile", target, {"display_name": "Edited"}).status_code == 200
    assert manage(client, ops, "user.roles", target, {"roles": ["user", "reviewer"]}, 2).status_code == 200
    assert manage(client, ops, "workspace.profile", wid, {"name": "Renamed"}).status_code == 200
    assert manage(client, ops, "workspace.status", wid, {"status": "suspended"}, 2).status_code == 200
    assert manage(client, ops, "workspace.status", wid, {"status": "active"}, 3).status_code == 200
    assert client.post("/api/v1/admin/approvals", headers=admin, json={"target_id": target, "action": "user.status", "payload": {"status": "disabled"}}).status_code == 403
    detail = client.get(f"/api/v1/admin/workspaces/{wid}", headers=ops)
    assert detail.status_code == 200 and "object_key" not in detail.text


def test_password_minimum_and_unknown_roles_rejected_without_secret_echo(pg):
    client = pg.client()
    ops = operator(pg, client)
    for extra in [{"temporary_password": "Short12"}, {"roles": ["superadmin"]}, {"roles": []}, {"roles": ["user", "user"]}]:
        response = client.post("/api/v1/admin/users", headers=ops, json={"login_name": "fictional_invalid", "roles": ["user"], "temporary_password": "Eight123", **extra})
        assert response.status_code == 422 and "Eight123" not in response.text
