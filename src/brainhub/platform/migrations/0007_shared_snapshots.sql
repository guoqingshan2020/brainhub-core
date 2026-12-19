SET LOCAL ROLE brainhub_owner;
CREATE TABLE brainhub.share_submissions (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL, owner_user_id uuid NOT NULL REFERENCES brainhub.users(id),
 card_id uuid NOT NULL, source_revision_id uuid NOT NULL,
 snapshot jsonb NOT NULL, snapshot_sha256 text NOT NULL,
 status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','withdrawn')),
 version integer NOT NULL DEFAULT 1, reviewed_by uuid REFERENCES brainhub.users(id),
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,card_id) REFERENCES brainhub.cards(workspace_id,id),
 FOREIGN KEY(workspace_id,source_revision_id) REFERENCES brainhub.knowledge_revisions(workspace_id,id)
);
CREATE TABLE brainhub.shared_cards (
 id uuid PRIMARY KEY, submission_id uuid NOT NULL UNIQUE REFERENCES brainhub.share_submissions(id),
 published_revision_id uuid NOT NULL, status text NOT NULL DEFAULT 'published' CHECK(status IN ('published','revoked')),
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE brainhub.shared_card_revisions (
 id uuid PRIMARY KEY, card_id uuid NOT NULL REFERENCES brainhub.shared_cards(id) DEFERRABLE INITIALLY DEFERRED,
 snapshot jsonb NOT NULL, snapshot_sha256 text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), UNIQUE(card_id,id)
);
ALTER TABLE brainhub.shared_cards ADD CONSTRAINT shared_publication_pointer
 FOREIGN KEY(id,published_revision_id) REFERENCES brainhub.shared_card_revisions(card_id,id) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE brainhub.review_events (
 id uuid PRIMARY KEY, actor_id uuid NOT NULL REFERENCES brainhub.users(id),
 submission_id uuid NOT NULL REFERENCES brainhub.share_submissions(id),action text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['share_submissions','shared_cards','shared_card_revisions','review_events'] LOOP
  EXECUTE format('ALTER TABLE brainhub.%I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('ALTER TABLE brainhub.%I FORCE ROW LEVEL SECURITY',t);
  EXECUTE format('CREATE POLICY owner_internal ON brainhub.%I TO brainhub_owner USING(true) WITH CHECK(true)',t);
 END LOOP;
END $$;
CREATE POLICY submission_read ON brainhub.share_submissions FOR SELECT TO brainhub_app USING(
 (owner_user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id)) OR brainhub.has_role('reviewer'));
CREATE POLICY submission_create ON brainhub.share_submissions FOR INSERT TO brainhub_app WITH CHECK(
 owner_user_id=brainhub.actor_id() AND brainhub.has_role('user') AND status='pending' AND brainhub.can_access_workspace(workspace_id));
CREATE POLICY submission_update ON brainhub.share_submissions FOR UPDATE TO brainhub_app USING(
 (owner_user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id)) OR brainhub.has_role('reviewer')) WITH CHECK(
 (owner_user_id=brainhub.actor_id() AND status='withdrawn' AND brainhub.can_access_workspace(workspace_id)) OR
 (brainhub.has_role('reviewer') AND owner_user_id<>brainhub.actor_id() AND status IN ('approved','rejected')));
CREATE POLICY shared_read ON brainhub.shared_cards FOR SELECT TO brainhub_app USING(
 status='published' AND (brainhub.has_role('user') OR brainhub.has_role('reviewer')) OR EXISTS(
 SELECT 1 FROM brainhub.share_submissions s WHERE s.id=submission_id AND s.owner_user_id=brainhub.actor_id()));
CREATE POLICY shared_create ON brainhub.shared_cards FOR INSERT TO brainhub_app WITH CHECK(brainhub.has_role('reviewer'));
CREATE POLICY shared_revoke ON brainhub.shared_cards FOR UPDATE TO brainhub_app USING(EXISTS(
 SELECT 1 FROM brainhub.share_submissions s WHERE s.id=submission_id AND s.owner_user_id=brainhub.actor_id() AND s.status='withdrawn'))
 WITH CHECK(status='revoked');
CREATE POLICY shared_revision_read ON brainhub.shared_card_revisions FOR SELECT TO brainhub_app USING(EXISTS(
 SELECT 1 FROM brainhub.shared_cards c WHERE c.id=card_id AND c.status='published'));
CREATE POLICY shared_revision_create ON brainhub.shared_card_revisions FOR INSERT TO brainhub_app WITH CHECK(brainhub.has_role('reviewer'));
CREATE POLICY review_event_read ON brainhub.review_events FOR SELECT TO brainhub_app USING(
 brainhub.has_role('reviewer') OR brainhub.has_role('auditor') OR actor_id=brainhub.actor_id());
CREATE POLICY review_event_append ON brainhub.review_events FOR INSERT TO brainhub_app WITH CHECK(actor_id=brainhub.actor_id());
CREATE TRIGGER immutable_shared_revision BEFORE UPDATE OR DELETE ON brainhub.shared_card_revisions
 FOR EACH ROW EXECUTE FUNCTION brainhub.reject_revision_mutation();
CREATE FUNCTION brainhub.protect_submission_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
 BEGIN IF NEW.snapshot IS DISTINCT FROM OLD.snapshot OR NEW.snapshot_sha256 IS DISTINCT FROM OLD.snapshot_sha256
 OR NEW.source_revision_id<>OLD.source_revision_id OR NEW.owner_user_id<>OLD.owner_user_id
 OR NEW.workspace_id<>OLD.workspace_id OR NEW.card_id<>OLD.card_id THEN RAISE EXCEPTION 'frozen submission'; END IF; RETURN NEW; END $$;
CREATE TRIGGER immutable_submission BEFORE UPDATE ON brainhub.share_submissions
 FOR EACH ROW EXECUTE FUNCTION brainhub.protect_submission_snapshot();
GRANT SELECT,INSERT,UPDATE ON brainhub.share_submissions,brainhub.shared_cards TO brainhub_app;
GRANT SELECT,INSERT ON brainhub.shared_card_revisions,brainhub.review_events TO brainhub_app;
