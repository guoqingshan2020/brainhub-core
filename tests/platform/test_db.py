"""Driver boundary guard tests; use no database and make no live-RLS assertion."""

from unittest.mock import MagicMock

import pytest

pytest.importorskip("psycopg")

from brainhub.platform.db import TENANT_RLS_TABLES, transaction


def role(**changes):
    values = {
        "rolsuper": False,
        "rolbypassrls": False,
        "rolcreatedb": False,
        "rolcreaterole": False,
        "owner_member": False,
        "app_member": True,
        "auth_member": False,
    }
    return {**values, **changes}


def connection(monkeypatch, results):
    conn = MagicMock()
    conn.__enter__.return_value = conn
    conn.execute.return_value.fetchone.side_effect = results
    monkeypatch.setattr("brainhub.platform.db.psycopg.connect", lambda *a, **kw: conn)
    return conn


@pytest.mark.parametrize(
    "unsafe",
    [
        {"rolsuper": True},
        {"rolreplication": True},
        {"rolbypassrls": True},
        {"rolcreatedb": True},
        {"rolcreaterole": True},
        {"owner_member": True},
        {"worker_member": True},
        {"archive_member": True},
        {"auth_member": True},
        {"app_member": False},
    ],
)
def test_privileged_or_combined_role_never_gets_a_business_connection(monkeypatch, unsafe):
    conn = connection(monkeypatch, [role(**unsafe)])
    with pytest.raises(RuntimeError, match="unsafe platform database role"):
        with transaction("unused", "app"):
            pytest.fail("unsafe connection yielded")
    assert conn.execute.call_count == 1


def test_missing_forced_rls_fails_before_tenant_queries(monkeypatch):
    connection(monkeypatch, [role(), {"count": 5, "safe": False}])
    with pytest.raises(RuntimeError, match="row security"):
        with transaction("unused", "app"):
            pytest.fail("unsafe connection yielded")


def test_session_hash_is_transaction_local_parameter_not_sql_interpolation(monkeypatch):
    conn = connection(
        monkeypatch, [role(), {"count": len(TENANT_RLS_TABLES), "safe": True}]
    )
    with transaction("unused", "app", "fixture_hash"):
        pass
    calls = [(c.args[0], c.args[1:]) for c in conn.execute.call_args_list]
    assert ("SELECT set_config('brainhub.session_hash', %s, true)", (("fixture_hash",),)) in calls
    catalog_params = [params for sql, params in calls if "relrowsecurity" in sql][0][0][0]
    assert set(catalog_params) == set(TENANT_RLS_TABLES)
    assert {
        "credential_proposals",
        "workspace_model_policies",
        "task_cloud_consents",
    } <= set(catalog_params)


@pytest.mark.parametrize("count", [5, 21, 28, 30, 37])
def test_incomplete_or_unexpected_rls_catalog_is_rejected(monkeypatch, count):
    connection(monkeypatch, [role(), {"count": count, "safe": True}])
    with pytest.raises(RuntimeError, match="row security"):
        with transaction("unused", "app"):
            pytest.fail("partial catalog was accepted")
