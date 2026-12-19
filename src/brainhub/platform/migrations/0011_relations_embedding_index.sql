-- Revision-bound relation snapshots and rebuildable embedding index (not body authority).
SET LOCAL ROLE brainhub_owner;
CREATE TABLE brainhub.revision_relations (
 workspace_id uuid NOT NULL, revision_id uuid NOT NULL, target_revision_id uuid NOT NULL,
 kind text NOT NULL CHECK(kind IN ('supports','contradicts','extends','related')),
 PRIMARY KEY(revision_id,target_revision_id,kind), CHECK(revision_id<>target_revision_id),
 FOREIGN KEY(workspace_id,revision_id) REFERENCES brainhub.knowledge_revisions(workspace_id,id),
 FOREIGN KEY(workspace_id,target_revision_id) REFERENCES brainhub.knowledge_revisions(workspace_id,id)
);
CREATE TABLE brainhub.embedding_index (
 workspace_id uuid NOT NULL, revision_id uuid NOT NULL, model text NOT NULL CHECK(length(model) BETWEEN 1 AND 120),
 model_fingerprint text NOT NULL CHECK(model_fingerprint ~ '^[a-f0-9]{64}$'),
 content_sha256 text NOT NULL, embedding double precision[] NOT NULL CHECK(cardinality(embedding) BETWEEN 8 AND 4096),
 created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(revision_id,model),
 FOREIGN KEY(workspace_id,revision_id) REFERENCES brainhub.knowledge_revisions(workspace_id,id)
);
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['revision_relations','embedding_index'] LOOP
  EXECUTE format('ALTER TABLE brainhub.%I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('ALTER TABLE brainhub.%I FORCE ROW LEVEL SECURITY',t);
  EXECUTE format('CREATE POLICY owner_internal ON brainhub.%I TO brainhub_owner USING(true) WITH CHECK(true)',t);
  EXECUTE format('CREATE POLICY tenant_access ON brainhub.%I TO brainhub_app USING(brainhub.can_access_workspace(workspace_id)) WITH CHECK(brainhub.can_access_workspace(workspace_id))',t);
 END LOOP;
END $$;
CREATE TRIGGER immutable_relation BEFORE UPDATE OR DELETE ON brainhub.revision_relations FOR EACH ROW EXECUTE FUNCTION brainhub.reject_revision_mutation();
CREATE FUNCTION brainhub.check_relation_snapshot() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF EXISTS(SELECT 1 FROM brainhub.cards WHERE workspace_id=NEW.workspace_id AND (current_revision_id=NEW.revision_id OR published_revision_id=NEW.revision_id)) THEN RAISE EXCEPTION 'relation snapshot is frozen'; END IF;
 IF NOT EXISTS(SELECT 1 FROM brainhub.knowledge_revisions a JOIN brainhub.knowledge_revisions b ON a.workspace_id=b.workspace_id AND a.created_by=b.created_by WHERE a.id=NEW.revision_id AND b.id=NEW.target_revision_id AND a.workspace_id=NEW.workspace_id) THEN RAISE EXCEPTION 'invalid relation scope'; END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION brainhub.check_relation_snapshot() FROM PUBLIC;
CREATE TRIGGER relation_snapshot_integrity BEFORE INSERT ON brainhub.revision_relations FOR EACH ROW EXECUTE FUNCTION brainhub.check_relation_snapshot();
GRANT SELECT,INSERT ON brainhub.revision_relations TO brainhub_app;
GRANT SELECT,INSERT,UPDATE,DELETE ON brainhub.embedding_index TO brainhub_app;
