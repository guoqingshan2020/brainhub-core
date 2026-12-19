-- V3-M3 processing, leases and knowledge staging.
SET LOCAL ROLE brainhub_owner;
ALTER TABLE brainhub.tasks ADD COLUMN IF NOT EXISTS leased_by text;
ALTER TABLE brainhub.tasks ADD COLUMN IF NOT EXISTS lease_expires_at timestamptz;
ALTER TABLE brainhub.tasks ADD COLUMN IF NOT EXISTS max_attempts smallint NOT NULL DEFAULT 3;
ALTER TABLE brainhub.tasks ADD COLUMN IF NOT EXISTS cancel_requested boolean NOT NULL DEFAULT false;
ALTER TABLE brainhub.tasks ADD COLUMN IF NOT EXISTS payload jsonb NOT NULL DEFAULT '{}'::jsonb;
CREATE INDEX IF NOT EXISTS tasks_lease_idx ON brainhub.tasks(status, lease_expires_at, created_at);

CREATE TABLE IF NOT EXISTS brainhub.parsed_documents (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id), book_id uuid NOT NULL,
 task_id uuid NOT NULL, content text NOT NULL, content_sha256 text NOT NULL CHECK(content_sha256 ~ '^[a-f0-9]{64}$'),
 created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,book_id) REFERENCES brainhub.books(workspace_id,id),
 FOREIGN KEY(workspace_id,task_id) REFERENCES brainhub.tasks(workspace_id,id), UNIQUE(workspace_id,book_id)
);
CREATE TABLE IF NOT EXISTS brainhub.parsed_chunks (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id), document_id uuid NOT NULL REFERENCES brainhub.parsed_documents(id),
 ordinal integer NOT NULL CHECK(ordinal >= 0), content text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(document_id,ordinal)
);
CREATE TABLE IF NOT EXISTS brainhub.distillation_runs (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id), book_id uuid NOT NULL, task_id uuid NOT NULL,
 status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','review','published','rejected')),
 result jsonb NOT NULL DEFAULT '{}'::jsonb, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,book_id) REFERENCES brainhub.books(workspace_id,id), FOREIGN KEY(workspace_id,task_id) REFERENCES brainhub.tasks(workspace_id,id), UNIQUE(workspace_id,id)
);
CREATE TABLE IF NOT EXISTS brainhub.knowledge_revisions (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id), book_id uuid NOT NULL, distillation_run_id uuid,
 title text NOT NULL, body text NOT NULL, status text NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','review','published','rejected')),
 version integer NOT NULL DEFAULT 1, created_by uuid NOT NULL REFERENCES brainhub.users(id), created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,book_id) REFERENCES brainhub.books(workspace_id,id), FOREIGN KEY(workspace_id,distillation_run_id) REFERENCES brainhub.distillation_runs(workspace_id,id)
);
CREATE INDEX IF NOT EXISTS parsed_chunks_document_idx ON brainhub.parsed_chunks(document_id,ordinal);
CREATE INDEX IF NOT EXISTS revisions_workspace_status_idx ON brainhub.knowledge_revisions(workspace_id,status,created_at DESC);

DO $do$
DECLARE t text;
BEGIN
 FOREACH t IN ARRAY ARRAY['parsed_documents','parsed_chunks','distillation_runs','knowledge_revisions'] LOOP
  EXECUTE format('ALTER TABLE brainhub.%I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('ALTER TABLE brainhub.%I FORCE ROW LEVEL SECURITY',t);
  EXECUTE format('CREATE POLICY owner_internal ON brainhub.%I TO brainhub_owner USING(true) WITH CHECK(true)',t);
  EXECUTE format('CREATE POLICY workspace_read ON brainhub.%I FOR SELECT TO brainhub_app USING(brainhub.can_access_workspace(workspace_id))',t);
  EXECUTE format('CREATE POLICY workspace_write ON brainhub.%I FOR INSERT TO brainhub_app WITH CHECK(brainhub.can_access_workspace(workspace_id))',t);
 END LOOP;
END $do$;
GRANT SELECT,INSERT,UPDATE ON brainhub.tasks TO brainhub_app;
GRANT SELECT,INSERT ON brainhub.parsed_documents,brainhub.parsed_chunks,brainhub.distillation_runs,brainhub.knowledge_revisions TO brainhub_app;

