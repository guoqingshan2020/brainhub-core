"""Exercise the service transaction boundaries with scripted DB results.

These tests verify control flow only; live PostgreSQL tests remain separate.
"""

from contextlib import contextmanager
from unittest.mock import Mock
from uuid import uuid4

import pytest

pytest.importorskip("psycopg")

from brainhub.platform.errors import PlatformError
from brainhub.platform.security import hash_password, token_hash, new_token
from brainhub.platform.service import PlatformService
from brainhub.platform.settings import PlatformSettings


class ScriptedConnection:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.calls = []

    def execute(self, query, params=()):
        self.calls.append((query, params))
        row = next(self.rows)
        result = Mock()
        result.fetchone.return_value = row
        result.fetchall.return_value = row
        return result


@pytest.fixture
def script(monkeypatch):
    def install(rows):
        conn = ScriptedConnection(rows)
        outcome = []

        @contextmanager
        def tx(*args):
            try:
                yield conn
            except Exception:
                outcome.append("rollback")
                raise
            else:
                outcome.append("commit")

        monkeypatch.setattr("brainhub.platform.service.transaction", tx)
        return conn, outcome

    return install


def service():
    return PlatformService(PlatformSettings("unused-business", "unused-auth"))


def test_wrong_password_commits_failure_counter_and_audit_before_401(script):
    user_id = uuid4()
    conn, outcome = script(
        [
            {
                "id": user_id,
                "status": "active",
                "password_hash": hash_password("Fixture-pass-123"),
                "throttled": False,
                "cooldown_finished": False,
                "failed_attempts": 4,
            },
            None,
            None,
        ]
    )
    with pytest.raises(PlatformError) as error:
        service().login("fixture_user", "Wrong-password-123", "req_fixture")
    assert error.value.status == 401
    assert outcome == ["commit"]
    assert conn.calls[1][1] == (5, 5, user_id)
    assert conn.calls[2][1][2] == "login_failed"
    assert "Wrong-password" not in str(conn.calls)


def test_missing_session_never_queries_workspace_data(script):
    conn, outcome = script([{"id": None}])
    with pytest.raises(PlatformError) as error:
        service().workspaces("", 20, None)
    assert error.value.status == 401
    assert len(conn.calls) == 1 and outcome == ["rollback"]


def test_write_role_is_checked_before_idempotent_response(script):
    conn, _ = script([{"id": uuid4()}, [{"role": "admin"}]])
    with pytest.raises(PlatformError) as error:
        service().rename_workspace("hash", uuid4(), "Fixture", 1, "key", "req_test")
    assert error.value.status == 403
    assert len(conn.calls) == 0


def test_idempotent_replay_is_after_resource_authorization(script):
    conn, _ = script([{"id": uuid4()}, [{"role": "user"}], None])
    with pytest.raises(PlatformError) as error:
        service().rename_workspace("hash", uuid4(), "Fixture", 1, "key", "req_test")
    assert error.value.status == 403
    assert len(conn.calls) == 0


def test_logout_never_takes_a_user_id_from_client(script):
    user_id = uuid4()
    conn, outcome = script([{"user_id": user_id}, None])
    hashed = token_hash(new_token())
    service().logout(hashed, "req_logout")
    assert conn.calls[0][1] == (hashed,)
    assert conn.calls[1][1][1] == user_id
    assert outcome == ["commit"]


def test_service_scopes_workspace_queries_even_with_rls(script):
    actor_id = uuid4()
    conn, _ = script([{"id": actor_id}, [{"role": "admin"}], []])
    assert service().workspaces("hash", 20, None)["items"] == []
    query, params = conn.calls[2]
    assert "w.owner_user_id=%s" not in query
    assert "brainhub.memberships" in query and "m.status='active'" in query
    assert params[:3] == (actor_id, False, actor_id)
