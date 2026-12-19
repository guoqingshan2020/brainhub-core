"""Pure tests: no database or real identities. These do not prove PostgreSQL RLS."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("psycopg")

from fastapi.testclient import TestClient

from brainhub.api.app import app, create_app
from brainhub.api.platform import LoginLimiter
from brainhub.platform.errors import PlatformError, not_found, unauthorized
from brainhub.platform.security import hash_password, new_token, token_hash, verify_password
from brainhub.platform.settings import PlatformSettings


class FakeService:
    """HTTP adapter fixture only. Never used by an application entry point."""

    def __init__(self):
        self.token = new_token()
        self.hashed = token_hash(self.token)
        self.revoked = False
        self.space_id = uuid4()
        self.user_id = uuid4()
        self.calls = []

    def login(self, login_name, password, request_id):
        if login_name != "fixture_user" or password != "Fixture-password-123":
            raise unauthorized()
        return {
            "access_token": self.token,
            "token_type": "bearer",
            "expires_at": datetime.now(timezone.utc),
        }

    def _check(self, session):
        if session != self.hashed or self.revoked:
            raise unauthorized()

    def me(self, session):
        self._check(session)
        return {
            "user_id": str(self.user_id),
            "roles": ["user"],
            "workspace_ids": [str(self.space_id)],
        }

    def logout(self, session, request_id):
        self.revoked = True

    def workspaces(self, session, limit, cursor):
        self._check(session)
        return {"items": [self.workspace(session, self.space_id)], "next_cursor": None}

    def workspace(self, session, workspace_id):
        self._check(session)
        if workspace_id != self.space_id:
            raise not_found()
        return {
            "id": str(self.space_id),
            "name": "fixture",
            "type": "personal",
            "status": "active",
            "version": 1,
        }

    def rename_workspace(self, session, wid, name, version, key, rid):
        data = self.workspace(session, wid)
        self.calls.append((wid, name, version, key, rid))
        if version != 1:
            raise PlatformError(409, "VERSION_CONFLICT", "Version conflict")
        return {**data, "name": name, "version": 2}


@pytest.fixture
def http():
    service = FakeService()
    return TestClient(create_app(platform_service=service)), service


def auth(service):
    return {"Authorization": f"Bearer {service.token}"}


def test_default_app_is_still_health_only():
    client = TestClient(app)
    assert client.post("/api/v1/auth/login", json={}).status_code == 404
    assert client.get("/api/v1/health").status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Basic abc"},
        {"Authorization": "Bearer invalid"},
        {"X-User-ID": "fixture_user", "X-Role": "admin"},
    ],
)
def test_untrusted_headers_cannot_become_identity(http, headers):
    client, _ = http
    response = client.get("/api/v1/auth/me", headers=headers)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"


def test_request_id_is_stable_generated_and_bounded(http):
    client, _ = http
    response = client.get("/api/v1/auth/me")
    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]
    response = client.get("/api/v1/auth/me", headers={"X-Request-ID": "x" * 1000})
    assert len(response.headers["x-request-id"]) <= 64
    assert response.headers["cache-control"] == "no-store"


def test_validation_does_not_echo_password_or_unknown_fields(http):
    client, _ = http
    secret = "SECRET_SENTINEL_" * 20
    response = client.post(
        "/api/v1/auth/login",
        json={
            "login_name": "fixture_user",
            "password": secret,
            "roles": ["admin"],
        },
    )
    assert response.status_code == 422
    assert secret not in response.text
    assert "input" not in response.json()["error"]["details"]


def test_body_size_limit_including_streamed_requests(http):
    client, _ = http
    response = client.post("/api/v1/auth/login", content=iter([b"x" * 9000, b"y" * 9000]))
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "BODY_TOO_LARGE"


def test_login_current_user_and_revocation(http):
    client, service = http
    response = client.post(
        "/api/v1/auth/login",
        json={
            "login_name": "fixture_user",
            "password": "Fixture-password-123",
        },
    )
    assert response.status_code == 200
    assert response.json()["data"]["access_token"] == service.token
    assert client.get("/api/v1/auth/me", headers=auth(service)).status_code == 200
    assert client.post("/api/v1/auth/logout", headers=auth(service)).status_code == 204
    assert client.get("/api/v1/auth/me", headers=auth(service)).status_code == 401


def test_workspace_etag_and_patch_contract(http):
    client, service = http
    url = f"/api/v1/workspaces/{service.space_id}"
    response = client.get(url, headers=auth(service))
    assert response.headers["etag"] == '"1"'
    response = client.patch(
        url,
        json={"name": "renamed"},
        headers={
            **auth(service),
            "If-Match": '"1"',
            "Idempotency-Key": "rename_1",
            "X-Request-ID": "req_fixture",
        },
    )
    assert response.status_code == 200
    assert response.headers["etag"] == '"2"'
    assert service.calls[0] == (service.space_id, "renamed", 1, "rename_1", "req_fixture")


@pytest.mark.parametrize(
    "headers,code",
    [
        ({}, 428),
        ({"If-Match": "1"}, 400),
        ({"If-Match": 'W/"1"'}, 400),
        ({"If-Match": '"0"'}, 400),
        ({"If-Match": '"1"'}, 400),
        ({"If-Match": '"1"', "Idempotency-Key": "bad key"}, 400),
    ],
)
def test_patch_requires_valid_preconditions(http, headers, code):
    client, service = http
    response = client.patch(
        f"/api/v1/workspaces/{service.space_id}",
        json={"name": "x"},
        headers={**auth(service), **headers},
    )
    assert response.status_code == code
    assert service.calls == []


@pytest.mark.parametrize(
    "body", [{"name": " "}, {"name": "x\ny"}, {"name": "x", "owner_user_id": "forged"}]
)
def test_patch_rejects_control_characters_and_privilege_fields(http, body):
    client, service = http
    response = client.patch(
        f"/api/v1/workspaces/{service.space_id}",
        json=body,
        headers={**auth(service), "If-Match": '"1"', "Idempotency-Key": "test"},
    )
    assert response.status_code == 422
    assert not service.calls


def test_workspace_invisible_and_unknown_are_same_response(http):
    client, service = http
    response = client.get(f"/api/v1/workspaces/{uuid4()}", headers=auth(service))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "RESOURCE_NOT_FOUND"


def test_cursor_and_limit_are_validated(http):
    client, service = http
    assert client.get("/api/v1/workspaces?limit=101", headers=auth(service)).status_code == 422
    assert client.get("/api/v1/workspaces?cursor=invalid", headers=auth(service)).status_code == 422
    assert client.get("/api/v1/workspaces?limit=1", headers=auth(service)).status_code == 200


def test_database_and_configuration_errors_are_sanitized(http):
    import psycopg

    client, service = http

    def failure(*args):
        raise psycopg.OperationalError("DO_NOT_ECHO_DSN_OR_SECRET")

    service.me = failure
    response = client.get("/api/v1/auth/me", headers=auth(service))
    assert response.status_code == 503
    assert "DO_NOT_ECHO" not in response.text


def test_password_hash_salt_and_corruption_checks():
    first = hash_password("Fixture-password-123")
    second = hash_password("Fixture-password-123")
    assert first != second
    assert verify_password("Fixture-password-123", first)
    assert not verify_password("wrong-password", first)
    assert not verify_password("Fixture-password-123", first.replace("32768", "999999999"))
    assert not verify_password("Fixture-password-123", "invalid")
    with pytest.raises(ValueError):
        hash_password("short")


def test_token_is_high_entropy_opaque_and_stored_as_hash():
    first, second = new_token(), new_token()
    assert first != second
    assert len(first) == 43 and len(token_hash(first)) == 64
    assert first not in token_hash(first)
    with pytest.raises(ValueError):
        token_hash("invalid")


def test_settings_never_expose_dsns():
    settings = PlatformSettings("business-secret", "auth-secret")
    assert "secret" not in repr(settings)
    with pytest.raises(ValueError):
        PlatformSettings("", "")


def test_limiter_window_and_bounded_capacity():
    ticks = [0.0]
    limiter = LoginLimiter(clock=lambda: ticks[0])
    for _ in range(5):
        limiter.check("test-peer", "fixture_user")
    with pytest.raises(PlatformError) as error:
        limiter.check("test-peer", "fixture_user")
    assert error.value.status == 429
    ticks[0] = 61.0
    limiter.check("test-peer", "fixture_user")
    for i in range(2100):
        ticks[0] += 61
        limiter.check("test-peer", f"fixture_{i}")
    assert len(limiter.entries) <= 2048


def test_openapi_security_and_no_password_hash_schema(http):
    client, _ = http
    schema = client.app.openapi()
    assert schema["openapi"].startswith("3.1")
    path = schema["paths"]["/api/v1/auth/me"]["get"]
    assert path["security"] == [{"HTTPBearer": []}]
    assert "password_hash" not in str(schema)
    assert UUID(
        schema["components"]["schemas"]["WorkspaceData"]["properties"]["id"].get(
            "example", str(uuid4())
        )
    )


def test_limiter_denials_cannot_expand_unknown_identity_cache():
    limiter = LoginLimiter(clock=lambda: 0)
    for index in range(120):
        limiter.check("peer", f"fixture_{index}")
    for index in range(3000):
        with pytest.raises(PlatformError):
            limiter.check("peer", f"new_fixture_{index}")
    assert len(limiter.entries) == 120
    assert len(limiter.global_attempts) == 120


def test_unexpected_error_still_has_safe_envelope_and_request_id(http):
    client, service = http

    def failure(*args):
        raise ValueError("DO_NOT_ECHO_INTERNAL_VALUES")

    service.me = failure
    safe_client = TestClient(client.app, raise_server_exceptions=False)
    response = safe_client.get("/api/v1/auth/me", headers=auth(service))
    assert response.status_code == 500
    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]
    assert "DO_NOT_ECHO" not in response.text


def test_login_hash_work_is_concurrency_bounded(http):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    client, service = http
    arrived = threading.Barrier(3)
    release = threading.Event()
    original = service.login

    def blocking(*args):
        arrived.wait(timeout=5)
        assert release.wait(timeout=5)
        return original(*args)

    service.login = blocking

    def login_request():
        return TestClient(client.app).post(
            "/api/v1/auth/login",
            json={
                "login_name": "fixture_user",
                "password": "Fixture-password-123",
            },
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(login_request) for _ in range(2)]
        try:
            arrived.wait(timeout=5)
            assert login_request().status_code == 429
        finally:
            release.set()
        assert all(future.result().status_code == 200 for future in futures)


def test_chinese_markdown_command_budget_matches_character_contract(http):
    import json

    client, service = http

    def preview(session, wid, bid, text):
        service._check(session)
        return {"characters": len(text), "target_status": "review"}

    service.import_preview = preview
    payload = {"book_id": str(uuid4()), "title": "虚构标题", "markdown": "学" * 10000}
    encoded = json.dumps(payload, ensure_ascii=True).encode()
    assert 16384 < len(encoded) < 65536
    response = client.post(
        f"/api/v1/workspaces/{service.space_id}/imports/preview",
        headers={**auth(service), "Content-Type": "application/json"},
        content=encoded,
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["characters"] == 10000
    response = client.post(
        f"/api/v1/workspaces/{service.space_id}/imports/preview",
        headers=auth(service),
        content=b"x" * 65537,
    )
    assert response.status_code == 413
