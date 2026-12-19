"""Regression checks for the opt-in migration's security contract (not live RLS)."""

import pytest

pytest.importorskip("psycopg")

from brainhub.platform.admin import migration_source


def test_identity_migration_is_packaged_and_has_no_public_data_privileges():
    sql = migration_source()
    assert "REVOKE ALL ON ALL FUNCTIONS IN SCHEMA brainhub FROM PUBLIC" in sql
    assert "GRANT SELECT ON brainhub.users TO brainhub_auth" in sql
    assert "GRANT SELECT ON brainhub.users TO brainhub_app" not in sql
    for table in (
        "workspaces",
        "memberships",
        "workspace_events",
        "outbox_events",
        "idempotency_keys",
    ):
        assert f"ALTER TABLE brainhub.{table} FORCE ROW LEVEL SECURITY" in sql
    assert "current_setting('brainhub.session_hash',true)" in sql
    assert "SECURITY DEFINER SET search_path = pg_catalog, brainhub" in sql


def test_migration_catalog_contains_ordered_m3_asset_tables():
    from brainhub.platform.admin import migration_sources

    migrations = migration_sources()
    assert [version for version, _ in migrations] == list(range(1, 24))
    sql = migrations[1][1]
    for table in ("books", "upload_sessions", "book_files", "tasks", "task_events"):
        assert f"CREATE TABLE brainhub.{table}" in sql
        assert f"ALTER TABLE brainhub.{table} FORCE ROW LEVEL SECURITY" in sql
    assert "expected_sha256 text" in sql
    assert "quarantine_status" in sql
    assert "status IN ('queued','running','succeeded','failed','cancelled')" in sql
    assert "GRANT SELECT ON brainhub.users TO brainhub_app" not in sql
