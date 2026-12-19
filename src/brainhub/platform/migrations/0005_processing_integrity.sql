-- Repair the incomplete legacy worker bootstrap without rewriting applied migrations.
RESET ROLE;
DO $$ BEGIN
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='brainhub_task_worker') THEN
  CREATE ROLE brainhub_task_worker NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
 END IF;
 IF EXISTS(SELECT FROM pg_roles WHERE rolname='brainhub_task_worker'
           AND (rolcanlogin OR rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole)) THEN
  RAISE EXCEPTION 'unsafe task worker group';
 END IF;
END $$;
SET LOCAL ROLE brainhub_owner;
GRANT USAGE ON SCHEMA brainhub TO brainhub_task_worker;
ALTER TABLE brainhub.tasks ADD COLUMN lease_token uuid;
ALTER TABLE brainhub.tasks ADD COLUMN available_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE brainhub.tasks ADD CONSTRAINT tasks_attempt_limit CHECK(max_attempts BETWEEN 1 AND 10);
ALTER TABLE brainhub.parsed_documents DROP CONSTRAINT parsed_documents_workspace_id_book_id_key;
ALTER TABLE brainhub.parsed_documents ADD CONSTRAINT document_task_unique UNIQUE(task_id);
ALTER TABLE brainhub.parsed_documents ADD CONSTRAINT document_scope_unique UNIQUE(workspace_id,id);
ALTER TABLE brainhub.parsed_documents ADD COLUMN source_file_id uuid REFERENCES brainhub.book_files(id);
ALTER TABLE brainhub.parsed_documents ADD COLUMN parser_version text;
ALTER TABLE brainhub.parsed_chunks ADD COLUMN locator jsonb NOT NULL DEFAULT '{}';
ALTER TABLE brainhub.parsed_chunks ADD CONSTRAINT chunk_document_scope
 FOREIGN KEY(workspace_id,document_id) REFERENCES brainhub.parsed_documents(workspace_id,id);
ALTER TABLE brainhub.parsed_chunks ADD CONSTRAINT chunk_scope_unique UNIQUE(workspace_id,id);
ALTER TABLE brainhub.distillation_runs ADD CONSTRAINT run_task_unique UNIQUE(task_id);
ALTER TABLE brainhub.knowledge_revisions ADD CONSTRAINT revision_scope_unique UNIQUE(workspace_id,id);
CREATE TABLE brainhub.revision_evidence (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL, revision_id uuid NOT NULL,
 chunk_id uuid NOT NULL, quote text NOT NULL, content_sha256 text NOT NULL,
 FOREIGN KEY(workspace_id,revision_id) REFERENCES brainhub.knowledge_revisions(workspace_id,id),
 FOREIGN KEY(workspace_id,chunk_id) REFERENCES brainhub.parsed_chunks(workspace_id,id),
 UNIQUE(revision_id,chunk_id)
);
ALTER TABLE brainhub.revision_evidence ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.revision_evidence FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_internal ON brainhub.revision_evidence TO brainhub_owner USING(true) WITH CHECK(true);
CREATE POLICY workspace_read ON brainhub.revision_evidence FOR SELECT TO brainhub_app
 USING(brainhub.can_access_workspace(workspace_id));
GRANT SELECT ON brainhub.revision_evidence TO brainhub_app;
-- Only the internal worker creates staged bodies/evidence. No implicit publication.
REVOKE INSERT ON brainhub.parsed_documents,brainhub.parsed_chunks,
 brainhub.distillation_runs,brainhub.knowledge_revisions FROM brainhub_app;
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['tasks','task_events','books','book_files','upload_sessions',
 'parsed_documents','parsed_chunks','distillation_runs','knowledge_revisions','revision_evidence'] LOOP
  EXECUTE format('CREATE POLICY task_worker_internal ON brainhub.%I TO brainhub_task_worker USING(true) WITH CHECK(true)',t);
 END LOOP;
END $$;
GRANT SELECT ON brainhub.tasks,brainhub.task_events,brainhub.books,brainhub.book_files,
 brainhub.upload_sessions,brainhub.parsed_documents,brainhub.parsed_chunks TO brainhub_task_worker;
GRANT UPDATE ON brainhub.tasks TO brainhub_task_worker;
GRANT INSERT ON brainhub.task_events,brainhub.parsed_documents,brainhub.parsed_chunks,
 brainhub.distillation_runs,brainhub.knowledge_revisions,brainhub.revision_evidence TO brainhub_task_worker;
CREATE FUNCTION brainhub.task_authorized(wanted uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
 SELECT EXISTS(SELECT 1 FROM brainhub.tasks t
 JOIN brainhub.workspaces w ON w.id=t.workspace_id AND w.status='active'
 JOIN brainhub.users u ON u.id=t.created_by AND u.status='active'
 JOIN brainhub.memberships m ON m.workspace_id=w.id AND m.user_id=u.id AND m.status='active'
 JOIN brainhub.user_roles r ON r.user_id=u.id AND r.role_code='user'
 WHERE t.id=wanted)
$$;
REVOKE ALL ON FUNCTION brainhub.task_authorized(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION brainhub.task_authorized(uuid) TO brainhub_task_worker;
