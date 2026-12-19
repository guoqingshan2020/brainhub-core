"""Short transaction-scoped PostgreSQL connections with least-role checks."""

from __future__ import annotations

from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row


@contextmanager
def transaction(dsn: str, kind: str, session_hash: str = ""):
    if kind not in {"app", "auth"}:
        raise ValueError("unsupported database role")
    with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=5) as conn:
        row = conn.execute(
            """SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole, rolreplication,
                      pg_has_role(current_user,'brainhub_owner','MEMBER') AS owner_member,
                      pg_has_role(current_user,'brainhub_app','MEMBER') AS app_member,
                      pg_has_role(current_user,'brainhub_auth','MEMBER') AS auth_member,
                      coalesce(pg_has_role(current_user,(SELECT oid FROM pg_roles WHERE rolname='brainhub_task_worker'),'MEMBER'),false) AS worker_member,
                      coalesce(pg_has_role(current_user,(SELECT oid FROM pg_roles WHERE rolname='brainhub_archive_worker'),'MEMBER'),false) AS archive_member
               FROM pg_roles WHERE rolname=current_user"""
        ).fetchone()
        if (
            not row
            or row.get("rolreplication", False)
            or row["rolsuper"]
            or row["rolbypassrls"]
            or row["rolcreatedb"]
            or row["rolcreaterole"]
            or row.get("worker_member", False)
            or row.get("archive_member", False)
            or row["owner_member"]
            or not row[f"{kind}_member"]
            or row["auth_member" if kind == "app" else "app_member"]
        ):
            raise RuntimeError("unsafe platform database role")
        if kind == "app":
            policies = conn.execute(
                """SELECT count(*) AS count,
                   bool_and(c.relrowsecurity AND c.relforcerowsecurity AND NOT
                            pg_has_role(current_user,pg_get_userbyid(c.relowner),'MEMBER')) AS safe
                   FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                   WHERE n.nspname='brainhub' AND c.relname=ANY(%s)""",
                (
                    [
                        "workspaces",
                        "memberships",
                        "workspace_events",
                        "outbox_events",
                        "idempotency_keys",
                        "books",
                        "upload_sessions",
                        "book_files",
                        "tasks",
                        "task_events",
                        "parsed_documents",
                        "parsed_chunks",
                        "distillation_runs",
                        "knowledge_revisions",
                        "revision_evidence",
                        "cards",
                        "domain_events",
                        "share_submissions",
                        "shared_cards",
                        "shared_card_revisions",
                        "review_events",
                        "workspace_quotas",
                        "model_reservations",
                        "revision_relations",
                        "embedding_index",
                        "governance_requests",
                        "governance_events",
                        "archive_jobs",
                        "import_previews",
                        "book_structure_revisions",
                        "book_analysis_nodes",
                        "book_summary_reviews",
                        "book_duplicate_decisions",
                        "book_unit_reviews",
                        "book_unit_merges",
                        "book_merge_states",
                        "book_unit_review_events",
                    ],
                ),
            ).fetchone()
            if policies["count"] != 37 or not policies["safe"]:
                raise RuntimeError("required tenant row security is not enabled")
        conn.execute("SET LOCAL statement_timeout = '10s'")
        conn.execute("SET LOCAL row_security = on")
        if kind == "app":
            conn.execute("SELECT set_config('brainhub.session_hash', %s, true)", (session_hash,))
        yield conn
