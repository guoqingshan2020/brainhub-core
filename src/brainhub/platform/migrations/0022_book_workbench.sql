SET LOCAL ROLE brainhub_owner;
CREATE TABLE brainhub.book_structure_revisions (
 document_id uuid NOT NULL, workspace_id uuid NOT NULL, version integer NOT NULL CHECK(version>0),
 actor_id uuid NOT NULL REFERENCES brainhub.users(id), sections jsonb NOT NULL CHECK(jsonb_typeof(sections)='array'),
 created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(document_id,version),
 FOREIGN KEY(workspace_id,document_id) REFERENCES brainhub.parsed_documents(workspace_id,id)
);
CREATE TABLE brainhub.book_analysis_nodes (
 task_id uuid NOT NULL,workspace_id uuid NOT NULL,level integer NOT NULL CHECK(level>=0),position integer NOT NULL CHECK(position>=0),
 title text NOT NULL,body text NOT NULL,evidence jsonb NOT NULL CHECK(jsonb_typeof(evidence)='array'),
 metadata jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(task_id,level,position),
 FOREIGN KEY(workspace_id,task_id) REFERENCES brainhub.tasks(workspace_id,id)
);
CREATE TABLE brainhub.book_summary_reviews (
 task_id uuid PRIMARY KEY,workspace_id uuid NOT NULL,user_id uuid NOT NULL REFERENCES brainhub.users(id),
 status text NOT NULL CHECK(status IN ('confirmed','rejected')),version integer NOT NULL DEFAULT 1,
 updated_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,task_id) REFERENCES brainhub.tasks(workspace_id,id)
);
CREATE TABLE brainhub.book_duplicate_decisions (
 workspace_id uuid NOT NULL,book_id uuid NOT NULL,user_id uuid NOT NULL REFERENCES brainhub.users(id),
 candidate_id uuid NOT NULL,other_id uuid NOT NULL,decision text NOT NULL CHECK(decision IN ('duplicate','keep-both')),
 updated_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(user_id,candidate_id,other_id),
 FOREIGN KEY(workspace_id,book_id) REFERENCES brainhub.books(workspace_id,id),
 FOREIGN KEY(workspace_id,candidate_id) REFERENCES brainhub.knowledge_revisions(workspace_id,id),
 FOREIGN KEY(workspace_id,other_id) REFERENCES brainhub.knowledge_revisions(workspace_id,id),CHECK(candidate_id<>other_id)
);
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['book_structure_revisions','book_analysis_nodes','book_summary_reviews','book_duplicate_decisions'] LOOP
  EXECUTE format('ALTER TABLE brainhub.%I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('ALTER TABLE brainhub.%I FORCE ROW LEVEL SECURITY',t);
  EXECUTE format('CREATE POLICY owner_internal ON brainhub.%I TO brainhub_owner USING(true) WITH CHECK(true)',t);
 END LOOP;
END $$;
CREATE POLICY member_read ON brainhub.book_structure_revisions FOR SELECT TO brainhub_app USING(workspace_id IN (SELECT brainhub.readable_workspace_ids()));
CREATE POLICY member_insert ON brainhub.book_structure_revisions FOR INSERT TO brainhub_app WITH CHECK(actor_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id));
CREATE POLICY own_nodes ON brainhub.book_analysis_nodes FOR SELECT TO brainhub_app USING(EXISTS(SELECT 1 FROM brainhub.tasks t WHERE t.id=task_id AND t.workspace_id=book_analysis_nodes.workspace_id));
CREATE POLICY worker_nodes ON brainhub.book_analysis_nodes TO brainhub_task_worker USING(true) WITH CHECK(true);
CREATE POLICY worker_structure ON brainhub.book_structure_revisions FOR SELECT TO brainhub_task_worker USING(true);
CREATE POLICY worker_reviews ON brainhub.book_summary_reviews FOR SELECT TO brainhub_task_worker USING(true);
CREATE POLICY own_reviews ON brainhub.book_summary_reviews TO brainhub_app USING(user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id)) WITH CHECK(user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id) AND EXISTS(SELECT 1 FROM brainhub.tasks t WHERE t.id=task_id AND t.created_by=brainhub.actor_id() AND t.workspace_id=book_summary_reviews.workspace_id AND t.status='succeeded'));
CREATE POLICY own_duplicates ON brainhub.book_duplicate_decisions TO brainhub_app USING(user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id)) WITH CHECK(user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id)
 AND EXISTS(SELECT 1 FROM brainhub.knowledge_revisions k WHERE k.id=candidate_id AND k.workspace_id=book_duplicate_decisions.workspace_id AND k.book_id=book_duplicate_decisions.book_id AND k.created_by=brainhub.actor_id() AND k.status IN ('draft','review'))
 AND EXISTS(SELECT 1 FROM brainhub.knowledge_revisions k WHERE k.id=other_id AND k.workspace_id=book_duplicate_decisions.workspace_id AND k.book_id=book_duplicate_decisions.book_id AND k.created_by=brainhub.actor_id() AND k.status IN ('draft','review')));
GRANT SELECT,INSERT ON brainhub.book_structure_revisions TO brainhub_app;
GRANT SELECT ON brainhub.book_structure_revisions,brainhub.book_summary_reviews TO brainhub_task_worker;
GRANT SELECT ON brainhub.book_analysis_nodes TO brainhub_app;
GRANT SELECT,INSERT ON brainhub.book_analysis_nodes TO brainhub_task_worker;
GRANT SELECT,INSERT,UPDATE ON brainhub.book_summary_reviews,brainhub.book_duplicate_decisions TO brainhub_app;
CREATE TRIGGER immutable_structure BEFORE UPDATE OR DELETE ON brainhub.book_structure_revisions FOR EACH ROW EXECUTE FUNCTION brainhub.reject_revision_mutation();
CREATE TRIGGER immutable_analysis BEFORE UPDATE OR DELETE ON brainhub.book_analysis_nodes FOR EACH ROW EXECUTE FUNCTION brainhub.reject_revision_mutation();
