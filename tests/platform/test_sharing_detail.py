"""Offline sharing detail contracts; not live PostgreSQL/RLS acceptance."""
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest

pytest.importorskip("psycopg")
from brainhub.platform.errors import PlatformError, not_found
from brainhub.platform.sharing_service import SharingService


@pytest.fixture
def sharing_detail(monkeypatch):
    actor, wid, sid, shared_id = (uuid4() for _ in range(4))
    calls, checks = [], []
    state = {"found": True, "roles": ["user"]}

    class Connection:
        def execute(self, query, params):
            calls.append((query, params))
            return self

        def fetchone(self):
            return {"id": sid, "snapshot": {"title": "Fictional", "body": "Fictional"}} if state["found"] else None

    @contextmanager
    def transaction(dsn, role, session):
        assert (dsn, role, session) == ("unused", "app", "fictional-session")
        yield Connection()

    monkeypatch.setattr("brainhub.platform.sharing_service.transaction", transaction)
    monkeypatch.setattr("brainhub.platform.sharing_service.PlatformService._actor", lambda c: (actor, state["roles"]))
    service = object.__new__(SharingService)
    service.settings = SimpleNamespace(business_dsn="unused")
    service._identity = lambda c, session: (actor, state["roles"])
    service._ensure_workspace = lambda c, user, workspace: checks.append((user, workspace))
    return service, actor, wid, sid, shared_id, calls, checks, state


def test_submission_detail_binds_workspace_owner_and_exact_id(sharing_detail):
    service, actor, wid, sid, _, calls, checks, _ = sharing_detail
    result = service.submission_detail("fictional-session", wid, sid)
    assert checks == [(actor, wid)]
    query, params = calls[0]
    assert params == (sid, wid, actor)
    assert "id=%s AND workspace_id=%s AND owner_user_id=%s" in query
    assert "snapshot" in query and "brainhub.cards" not in query
    assert result["snapshot"]["title"] == "Fictional"


def test_missing_submission_or_shared_detail_never_falls_back(sharing_detail):
    service, _, wid, sid, shared_id, calls, _, state = sharing_detail
    state["found"] = False
    for method, args in [(service.submission_detail, (wid, sid)), (service.shared_detail, (shared_id,))]:
        calls.clear()
        with pytest.raises(PlatformError) as error:
            method("fictional-session", *args)
        assert error.value.status == 404
        assert len(calls) == 1


def test_revoked_workspace_stops_before_submission_read(sharing_detail):
    service, _, wid, sid, _, calls, _, _ = sharing_detail

    def revoked(*args):
        raise not_found()

    service._ensure_workspace = revoked
    with pytest.raises(PlatformError):
        service.submission_detail("fictional-session", wid, sid)
    assert not calls


def test_shared_detail_reads_only_published_independent_snapshot(sharing_detail):
    service, _, _, _, shared_id, calls, _, state = sharing_detail
    state["roles"] = ["reviewer"]
    service.shared_detail("fictional-session", shared_id)
    query, params = calls[0]
    assert params == (shared_id,)
    assert "c.status='published'" in query
    assert "r.id=c.published_revision_id AND r.card_id=c.id" in query
    assert "knowledge_revisions" not in query and "owner_user_id" not in query


@pytest.mark.parametrize("role", ["admin", "ops", "auditor"])
def test_metadata_roles_do_not_gain_shared_library_access(sharing_detail, role):
    service, _, _, _, shared_id, calls, _, state = sharing_detail
    state["roles"] = [role]
    with pytest.raises(PlatformError) as error:
        service.shared_detail("fictional-session", shared_id)
    assert error.value.status == 403
    assert not calls


def test_detail_routes_require_bearer_and_pass_hashed_identity():
    from fastapi.testclient import TestClient
    from brainhub.api.app import create_app
    from brainhub.platform.security import new_token, token_hash

    token, wid, sid, shared_id = new_token(), uuid4(), uuid4(), uuid4()

    class Service:
        def submission_detail(self, session, workspace, submission):
            assert session == token_hash(token)
            assert (workspace, submission) == (wid, sid)
            return {"id": str(sid)}

        def shared_detail(self, session, resource):
            assert session == token_hash(token)
            assert resource == shared_id
            return {"id": str(shared_id)}

    client = TestClient(create_app(platform_service=Service()))
    for path, resource in [(f"/api/v1/workspaces/{wid}/submissions/{sid}", sid), (f"/api/v1/shared/{shared_id}", shared_id)]:
        assert client.get(path).status_code == 401
        response = client.get(path, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200
        assert response.json()["data"]["id"] == str(resource)
