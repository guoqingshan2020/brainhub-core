"""Offline detail contract tests. Not a substitute for PostgreSQL RLS acceptance."""
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest

pytest.importorskip("psycopg")
from brainhub.platform.knowledge_service import KnowledgeService
from brainhub.platform.errors import PlatformError, not_found


@pytest.fixture
def detail(monkeypatch):
    actor, wid, cid, revision = (uuid4() for _ in range(4))
    row = {"id": cid, "book_id": uuid4(), "title": "Fictional card", "body": "Fictional body",
           "version": 3, "status": "active", "current_revision_id": revision,
           "published_revision_id": None, "verified_version": 3, "updated_at": None}
    calls = []

    class Connection:
        def execute(self, query, params):
            calls.append((query, params))
            return self

        def fetchone(self):
            return dict(row) if calls[-1][1] == (wid, actor, cid) else None

        def fetchall(self):
            return [{"quote": "Fictional evidence", "locator": {"page": 2}}]

    @contextmanager
    def transaction(dsn, role, session):
        assert (dsn, role, session) == ("unused", "app", "fictional-session")
        yield Connection()

    monkeypatch.setattr("brainhub.platform.knowledge_service.transaction", transaction)
    service = object.__new__(KnowledgeService)
    service.settings = SimpleNamespace(business_dsn="unused")
    service._identity = lambda conn, session: (actor, ["user"])
    checks = []
    service._ensure_workspace = lambda conn, user, workspace: checks.append((user, workspace))
    return service, actor, wid, cid, revision, calls, checks


def test_detail_binds_actor_workspace_and_exact_card_before_evidence(detail):
    service, actor, wid, cid, revision, calls, checks = detail
    result = service.get_card("fictional-session", wid, cid)
    assert checks == [(actor, wid)]
    assert calls[0][1] == (wid, actor, cid)
    assert "ca.owner_user_id=%s AND ca.id=%s" in calls[0][0]
    assert "ca.workspace_id=%s" in calls[0][0]
    assert "r.workspace_id=ca.workspace_id" in calls[0][0]
    assert calls[1][1] == (wid, revision)
    assert result["verified_version"] == 3
    assert result["evidence"][0]["locator"]["page"] == 2


def test_missing_or_foreign_card_is_not_found_and_does_not_read_evidence(detail):
    service, _, wid, _, _, calls, _ = detail
    with pytest.raises(PlatformError) as error:
        service.get_card("fictional-session", wid, uuid4())
    assert error.value.status == 404
    assert len(calls) == 1


def test_revoked_workspace_fails_before_card_query(detail):
    service, _, wid, cid, _, calls, _ = detail

    def revoked(*args):
        raise not_found()

    service._ensure_workspace = revoked
    with pytest.raises(PlatformError):
        service.get_card("fictional-session", wid, cid)
    assert not calls


def test_get_card_route_requires_bearer_and_passes_only_hashed_identity():
    from fastapi.testclient import TestClient
    from brainhub.api.app import create_app
    from brainhub.platform.security import new_token, token_hash

    token, wid, cid = new_token(), uuid4(), uuid4()

    class Service:
        def get_card(self, session, workspace_id, card_id):
            assert session == token_hash(token)
            assert (workspace_id, card_id) == (wid, cid)
            return {"id": str(cid), "title": "Fictional"}

    client = TestClient(create_app(platform_service=Service()))
    url = f"/api/v1/workspaces/{wid}/cards/{cid}"
    assert client.get(url).status_code == 401
    response = client.get(url, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json()["data"]["id"] == str(cid)
