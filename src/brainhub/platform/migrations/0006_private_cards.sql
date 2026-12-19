-- Private cards use immutable revisions and explicit review/publication pointers.
SET LOCAL ROLE brainhub_owner;
CREATE TABLE brainhub.cards (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id),
 owner_user_id uuid NOT NULL REFERENCES brainhub.users(id), book_id uuid NOT NULL,
 current_revision_id uuid NOT NULL, published_revision_id uuid,
 version integer NOT NULL DEFAULT 1 CHECK(version>0), verified_version integer,
 status text NOT NULL DEFAULT 'active' CHECK(status IN ('active','archived')),
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(workspace_id,id),
 FOREIGN KEY(workspace_id,book_id) REFERENCES brainhub.books(workspace_id,id),
 FOREIGN KEY(workspace_id,current_revision_id) REFERENCES brainhub.knowledge_revisions(workspace_id,id),
 FOREIGN KEY(workspace_id,published_revision_id) REFERENCES brainhub.knowledge_revisions(workspace_id,id)
);
CREATE TABLE brainhub.domain_events (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id),
 actor_id uuid NOT NULL REFERENCES brainhub.users(id), action text NOT NULL,
 resource_id uuid NOT NULL, resource_version integer NOT NULL CHECK(resource_version>0),
 created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE brainhub.cards ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.cards FORCE ROW LEVEL SECURITY;
ALTER TABLE brainhub.domain_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.domain_events FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_internal ON brainhub.cards TO brainhub_owner USING(true) WITH CHECK(true);
CREATE POLICY owner_internal ON brainhub.domain_events TO brainhub_owner USING(true) WITH CHECK(true);
CREATE POLICY workspace_access ON brainhub.cards TO brainhub_app
 USING(owner_user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id))
 WITH CHECK(owner_user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id));
CREATE POLICY event_read ON brainhub.domain_events FOR SELECT TO brainhub_app
 USING(actor_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id));
CREATE POLICY event_append ON brainhub.domain_events FOR INSERT TO brainhub_app
 WITH CHECK(actor_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id));
CREATE FUNCTION brainhub.reject_revision_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
 BEGIN RAISE EXCEPTION 'immutable revision'; END $$;
CREATE TRIGGER immutable_revision BEFORE UPDATE OR DELETE ON brainhub.knowledge_revisions
 FOR EACH ROW EXECUTE FUNCTION brainhub.reject_revision_mutation();
ALTER TABLE brainhub.knowledge_revisions ADD COLUMN predecessor_id uuid;
ALTER TABLE brainhub.knowledge_revisions ADD CONSTRAINT revision_predecessor_scope
 FOREIGN KEY(workspace_id,predecessor_id) REFERENCES brainhub.knowledge_revisions(workspace_id,id);
ALTER TABLE brainhub.knowledge_revisions ADD COLUMN search_vector tsvector
 GENERATED ALWAYS AS (to_tsvector('simple',title || ' ' || body)) STORED;
CREATE INDEX revisions_text_search ON brainhub.knowledge_revisions USING gin(search_vector);
GRANT SELECT,INSERT,UPDATE ON brainhub.cards TO brainhub_app;
GRANT SELECT,INSERT ON brainhub.domain_events TO brainhub_app;
GRANT INSERT ON brainhub.knowledge_revisions,brainhub.revision_evidence TO brainhub_app;
-- Existing revision insert policy from 0003 is tightened to authenticated authors.
DROP POLICY workspace_write ON brainhub.knowledge_revisions;
CREATE POLICY workspace_write ON brainhub.knowledge_revisions FOR INSERT TO brainhub_app
 WITH CHECK(created_by=brainhub.actor_id() AND brainhub.has_role('user')
 AND status='review' AND brainhub.can_access_workspace(workspace_id));
CREATE POLICY workspace_write ON brainhub.revision_evidence FOR INSERT TO brainhub_app
 WITH CHECK(brainhub.can_access_workspace(workspace_id) AND EXISTS(
 SELECT 1 FROM brainhub.knowledge_revisions r WHERE r.id=revision_id
 AND r.workspace_id=revision_evidence.workspace_id AND r.created_by=brainhub.actor_id()));
