-- V3-M3 book, upload and task foundation. Applied only by explicit migration tool.
SET LOCAL ROLE brainhub_owner;

CREATE TABLE brainhub.books (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id),
    owner_user_id uuid NOT NULL REFERENCES brainhub.users(id),
    title text NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived')),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id)
);
CREATE INDEX books_workspace_idx ON brainhub.books(workspace_id,id);

CREATE TABLE brainhub.upload_sessions (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id),
    book_id uuid REFERENCES brainhub.books(id),
    created_by uuid NOT NULL REFERENCES brainhub.users(id),
    status text NOT NULL DEFAULT 'initiated'
        CHECK (status IN ('initiated','uploading','verifying','verified','quarantined','rejected','expired','cancelled')),
    filename text NOT NULL CHECK (length(filename) BETWEEN 1 AND 255),
    content_type text NOT NULL CHECK (length(content_type) BETWEEN 1 AND 255),
    expected_size bigint CHECK (expected_size IS NULL OR expected_size > 0),
    expected_sha256 text CHECK (expected_sha256 IS NULL OR expected_sha256 ~ '^[a-f0-9]{64}$'),
    object_key text,
    expires_at timestamptz NOT NULL,
    FOREIGN KEY (workspace_id,book_id) REFERENCES brainhub.books(workspace_id,id),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id)
);
CREATE INDEX upload_sessions_workspace_idx ON brainhub.upload_sessions(workspace_id,created_at DESC);

CREATE TABLE brainhub.book_files (
    id uuid PRIMARY KEY,
    book_id uuid NOT NULL REFERENCES brainhub.books(id),
    workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id),
    upload_session_id uuid NOT NULL REFERENCES brainhub.upload_sessions(id),
    object_key text NOT NULL,
    sha256 text NOT NULL CHECK (sha256 ~ '^[a-f0-9]{64}$'),
    size_bytes bigint NOT NULL CHECK (size_bytes > 0),
    content_type text NOT NULL,
    quarantine_status text NOT NULL CHECK (quarantine_status IN ('pending','passed','failed')),
    FOREIGN KEY (workspace_id,book_id) REFERENCES brainhub.books(workspace_id,id),
    FOREIGN KEY (workspace_id,upload_session_id) REFERENCES brainhub.upload_sessions(workspace_id,id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(book_id,sha256)
);
CREATE INDEX book_files_workspace_idx ON brainhub.book_files(workspace_id,book_id);

CREATE TABLE brainhub.tasks (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id),
    book_id uuid REFERENCES brainhub.books(id),
    created_by uuid NOT NULL REFERENCES brainhub.users(id),
    kind text NOT NULL CHECK (kind IN ('parse','distill')),
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','succeeded','failed','cancelled')),
    attempt integer NOT NULL DEFAULT 0 CHECK (attempt >= 0),
    progress smallint NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    error_code text,
    started_at timestamptz,
    finished_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (workspace_id,book_id) REFERENCES brainhub.books(workspace_id,id),
    UNIQUE(workspace_id,id)
);
CREATE INDEX tasks_workspace_idx ON brainhub.tasks(workspace_id,created_at DESC);
CREATE INDEX tasks_queue_idx ON brainhub.tasks(status,created_at) WHERE status IN ('queued','running');

CREATE TABLE brainhub.task_events (
    id uuid PRIMARY KEY,
    task_id uuid NOT NULL REFERENCES brainhub.tasks(id),
    workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id),
    sequence bigint NOT NULL CHECK (sequence > 0),
    event_type text NOT NULL CHECK (event_type IN ('queued','started','progress','retrying','succeeded','failed','cancelled')),
    progress smallint CHECK (progress IS NULL OR progress BETWEEN 0 AND 100),
    message_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (workspace_id,task_id) REFERENCES brainhub.tasks(workspace_id,id),
    UNIQUE(task_id,sequence)
);
CREATE INDEX task_events_workspace_idx ON brainhub.task_events(workspace_id,task_id,sequence);

ALTER TABLE brainhub.books ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.books FORCE ROW LEVEL SECURITY;
ALTER TABLE brainhub.upload_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.upload_sessions FORCE ROW LEVEL SECURITY;
ALTER TABLE brainhub.book_files ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.book_files FORCE ROW LEVEL SECURITY;
ALTER TABLE brainhub.tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.tasks FORCE ROW LEVEL SECURITY;
ALTER TABLE brainhub.task_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.task_events FORCE ROW LEVEL SECURITY;

CREATE POLICY owner_internal ON brainhub.books TO brainhub_owner USING(true) WITH CHECK(true);
CREATE POLICY owner_internal ON brainhub.upload_sessions TO brainhub_owner USING(true) WITH CHECK(true);
CREATE POLICY owner_internal ON brainhub.book_files TO brainhub_owner USING(true) WITH CHECK(true);
CREATE POLICY owner_internal ON brainhub.tasks TO brainhub_owner USING(true) WITH CHECK(true);
CREATE POLICY owner_internal ON brainhub.task_events TO brainhub_owner USING(true) WITH CHECK(true);

CREATE POLICY workspace_read ON brainhub.books FOR SELECT TO brainhub_app
    USING(brainhub.can_access_workspace(workspace_id));
CREATE POLICY workspace_write ON brainhub.books FOR INSERT TO brainhub_app
    WITH CHECK(owner_user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id));
CREATE POLICY workspace_update ON brainhub.books FOR UPDATE TO brainhub_app
    USING(owner_user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id))
    WITH CHECK(owner_user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id));

CREATE POLICY workspace_read ON brainhub.upload_sessions FOR SELECT TO brainhub_app
    USING(created_by=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id));
CREATE POLICY workspace_write ON brainhub.upload_sessions FOR INSERT TO brainhub_app
    WITH CHECK(created_by=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id));
CREATE POLICY workspace_update ON brainhub.upload_sessions FOR UPDATE TO brainhub_app
    USING(created_by=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id))
    WITH CHECK(created_by=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id));

CREATE POLICY workspace_read ON brainhub.book_files FOR SELECT TO brainhub_app
    USING(brainhub.can_access_workspace(workspace_id));
CREATE POLICY workspace_write ON brainhub.book_files FOR INSERT TO brainhub_app
    WITH CHECK(brainhub.can_access_workspace(workspace_id));

CREATE POLICY workspace_read ON brainhub.tasks FOR SELECT TO brainhub_app
    USING(created_by=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id));
CREATE POLICY workspace_write ON brainhub.tasks FOR INSERT TO brainhub_app
    WITH CHECK(created_by=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id));
CREATE POLICY workspace_update ON brainhub.tasks FOR UPDATE TO brainhub_app
    USING(created_by=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id))
    WITH CHECK(created_by=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id));

CREATE POLICY workspace_read ON brainhub.task_events FOR SELECT TO brainhub_app
    USING(brainhub.can_access_workspace(workspace_id));
CREATE POLICY workspace_write ON brainhub.task_events FOR INSERT TO brainhub_app
    WITH CHECK(brainhub.can_access_workspace(workspace_id));

GRANT SELECT,INSERT,UPDATE ON brainhub.books TO brainhub_app;
GRANT SELECT,INSERT,UPDATE ON brainhub.upload_sessions TO brainhub_app;
GRANT SELECT,INSERT ON brainhub.book_files TO brainhub_app;
GRANT SELECT,INSERT,UPDATE ON brainhub.tasks TO brainhub_app;
GRANT SELECT,INSERT ON brainhub.task_events TO brainhub_app;
