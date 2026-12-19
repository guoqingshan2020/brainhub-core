-- Identity and personal Workspace foundation. Applied only by the explicit migration tool.
DO $roles$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'brainhub_owner') THEN
        CREATE ROLE brainhub_owner NOLOGIN NOSUPERUSER NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'brainhub_app') THEN
        CREATE ROLE brainhub_app NOLOGIN NOSUPERUSER NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'brainhub_auth') THEN
        CREATE ROLE brainhub_auth NOLOGIN NOSUPERUSER NOBYPASSRLS;
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_roles
        WHERE rolname IN ('brainhub_owner', 'brainhub_app', 'brainhub_auth')
          AND (rolsuper OR rolbypassrls OR rolcanlogin)
    ) THEN
        RAISE EXCEPTION 'unsafe predefined role';
    END IF;
END;
$roles$;
-- Deliberately fail on an unrelated existing schema instead of taking ownership.
CREATE SCHEMA brainhub AUTHORIZATION brainhub_owner;
SET LOCAL ROLE brainhub_owner;
REVOKE ALL ON SCHEMA brainhub FROM PUBLIC;
GRANT USAGE ON SCHEMA brainhub TO brainhub_app, brainhub_auth;
ALTER DEFAULT PRIVILEGES IN SCHEMA brainhub REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;

CREATE TABLE brainhub.schema_migrations (
    version integer PRIMARY KEY,
    checksum text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE brainhub.users (
    id uuid PRIMARY KEY,
    login_name text UNIQUE NOT NULL CHECK (login_name ~ '^[a-z0-9][a-z0-9_.-]{2,63}$'),
    password_hash text NOT NULL,
    status text NOT NULL CHECK (status IN ('invited','active','locked','disabled')),
    failed_attempts integer NOT NULL DEFAULT 0 CHECK (failed_attempts >= 0),
    locked_until timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE brainhub.user_roles (
    user_id uuid NOT NULL REFERENCES brainhub.users(id),
    role_code text NOT NULL CHECK (role_code IN ('user','reviewer','admin','ops','auditor')),
    PRIMARY KEY (user_id, role_code)
);
CREATE TABLE brainhub.sessions (
    token_hash text PRIMARY KEY CHECK (token_hash ~ '^[a-f0-9]{64}$'),
    user_id uuid NOT NULL REFERENCES brainhub.users(id),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX sessions_user_id_idx ON brainhub.sessions(user_id);
CREATE TABLE brainhub.auth_events (
    id uuid PRIMARY KEY,
    actor_id uuid REFERENCES brainhub.users(id),
    action text NOT NULL CHECK (action IN ('provisioned','login_succeeded','login_failed','logout')),
    request_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE brainhub.workspaces (
    id uuid PRIMARY KEY,
    owner_user_id uuid NOT NULL REFERENCES brainhub.users(id),
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
    type text NOT NULL DEFAULT 'personal' CHECK (type = 'personal'),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended','archived')),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(owner_user_id)
);
CREATE TABLE brainhub.memberships (
    workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id),
    user_id uuid NOT NULL REFERENCES brainhub.users(id),
    role text NOT NULL CHECK (role = 'owner'),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','removed')),
    PRIMARY KEY(workspace_id,user_id)
);
CREATE TABLE brainhub.workspace_events (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id),
    actor_id uuid NOT NULL REFERENCES brainhub.users(id),
    action text NOT NULL CHECK (action = 'workspace.renamed'),
    version integer NOT NULL,
    request_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE brainhub.outbox_events (
    id uuid PRIMARY KEY REFERENCES brainhub.workspace_events(id),
    workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id),
    schema_version integer NOT NULL DEFAULT 1 CHECK (schema_version=1),
    event_type text NOT NULL CHECK (event_type = 'workspace.renamed'),
    resource_id uuid NOT NULL,
    resource_version integer NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE brainhub.idempotency_keys (
    actor_id uuid NOT NULL REFERENCES brainhub.users(id),
    workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id),
    key text NOT NULL CHECK (length(key) BETWEEN 1 AND 128),
    request_hash text NOT NULL,
    response_json jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(actor_id,workspace_id,key)
);

-- Identity tables have no direct business-role privileges. Only the auth connection
-- can read credentials or create/revoke sessions. Functions fix search_path.
CREATE FUNCTION brainhub.actor_id() RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, brainhub AS $$
    SELECT s.user_id FROM brainhub.sessions s JOIN brainhub.users u ON u.id=s.user_id
    WHERE s.token_hash = current_setting('brainhub.session_hash',true)
      AND s.revoked_at IS NULL AND s.expires_at > statement_timestamp() AND u.status='active'
$$;
CREATE FUNCTION brainhub.has_role(wanted text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, brainhub AS $$
    SELECT EXISTS(SELECT 1 FROM brainhub.user_roles
                  WHERE user_id=brainhub.actor_id() AND role_code=wanted)
$$;
CREATE FUNCTION brainhub.can_access_workspace(wanted uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, brainhub AS $$
    SELECT EXISTS(
        SELECT 1 FROM brainhub.workspaces w JOIN brainhub.memberships m ON m.workspace_id=w.id
        WHERE w.id=wanted AND w.status='active' AND m.status='active'
          AND brainhub.has_role('user')
          AND w.owner_user_id=brainhub.actor_id() AND m.user_id=brainhub.actor_id()
    )
$$;
CREATE FUNCTION brainhub.actor_roles() RETURNS SETOF text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, brainhub AS $$
    SELECT role_code FROM brainhub.user_roles WHERE user_id=brainhub.actor_id()
$$;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA brainhub FROM PUBLIC;
GRANT EXECUTE ON FUNCTION brainhub.actor_id(),brainhub.has_role(text),
    brainhub.can_access_workspace(uuid),brainhub.actor_roles() TO brainhub_app;

ALTER TABLE brainhub.workspaces ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.workspaces FORCE ROW LEVEL SECURITY;
ALTER TABLE brainhub.memberships ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.memberships FORCE ROW LEVEL SECURITY;
ALTER TABLE brainhub.workspace_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.workspace_events FORCE ROW LEVEL SECURITY;
ALTER TABLE brainhub.outbox_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.outbox_events FORCE ROW LEVEL SECURITY;
ALTER TABLE brainhub.idempotency_keys ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.idempotency_keys FORCE ROW LEVEL SECURITY;
-- NOLOGIN owner policy lets the fixed definer helper inspect membership without
-- recursively invoking its own RLS policy. Runtime logins must never inherit owner.
CREATE POLICY owner_internal ON brainhub.workspaces TO brainhub_owner USING(true) WITH CHECK(true);
CREATE POLICY owner_internal ON brainhub.memberships TO brainhub_owner USING(true) WITH CHECK(true);
CREATE POLICY owner_internal ON brainhub.workspace_events TO brainhub_owner USING(true) WITH CHECK(true);
CREATE POLICY owner_internal ON brainhub.outbox_events TO brainhub_owner USING(true) WITH CHECK(true);
CREATE POLICY owner_internal ON brainhub.idempotency_keys TO brainhub_owner USING(true) WITH CHECK(true);
CREATE POLICY workspace_read ON brainhub.workspaces FOR SELECT TO brainhub_app
    USING(brainhub.can_access_workspace(id));
CREATE POLICY workspace_update ON brainhub.workspaces FOR UPDATE TO brainhub_app
    USING(brainhub.can_access_workspace(id) AND brainhub.has_role('user'))
    WITH CHECK(brainhub.can_access_workspace(id) AND brainhub.has_role('user'));
CREATE POLICY membership_read ON brainhub.memberships FOR SELECT TO brainhub_app
    USING(user_id=brainhub.actor_id() AND status='active'
          AND brainhub.can_access_workspace(workspace_id));
CREATE POLICY event_append ON brainhub.workspace_events FOR INSERT TO brainhub_app
    WITH CHECK(actor_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id)
               AND brainhub.has_role('user'));
CREATE POLICY outbox_append ON brainhub.outbox_events FOR INSERT TO brainhub_app
    WITH CHECK(brainhub.can_access_workspace(workspace_id) AND brainhub.has_role('user'));
CREATE POLICY idempotency_read ON brainhub.idempotency_keys FOR SELECT TO brainhub_app
    USING(actor_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id));
CREATE POLICY idempotency_append ON brainhub.idempotency_keys FOR INSERT TO brainhub_app
    WITH CHECK(actor_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id)
               AND brainhub.has_role('user'));

GRANT SELECT ON brainhub.workspaces,brainhub.memberships,brainhub.idempotency_keys TO brainhub_app;
GRANT UPDATE(name,version,updated_at) ON brainhub.workspaces TO brainhub_app;
GRANT INSERT ON brainhub.workspace_events,brainhub.outbox_events,brainhub.idempotency_keys
    TO brainhub_app;
GRANT SELECT ON brainhub.users TO brainhub_auth;
GRANT UPDATE(failed_attempts,locked_until) ON brainhub.users TO brainhub_auth;
GRANT SELECT,INSERT ON brainhub.sessions TO brainhub_auth;
GRANT UPDATE(revoked_at) ON brainhub.sessions TO brainhub_auth;
GRANT INSERT ON brainhub.auth_events TO brainhub_auth;
