SET LOCAL ROLE brainhub_owner;
ALTER TABLE brainhub.share_submissions DROP CONSTRAINT share_submissions_status_check;
ALTER TABLE brainhub.share_submissions ADD CONSTRAINT share_submissions_status_check CHECK(status IN ('pending','in_review','returned','approved','rejected','withdrawn','superseded'));
ALTER TABLE brainhub.share_submissions ADD COLUMN claim_expires_at timestamptz;
ALTER TABLE brainhub.share_submissions ADD COLUMN claimed_by uuid REFERENCES brainhub.users(id);
ALTER TABLE brainhub.share_submissions ADD COLUMN previous_submission_id uuid REFERENCES brainhub.share_submissions(id);
CREATE UNIQUE INDEX one_pending_review_per_card ON brainhub.share_submissions(card_id) WHERE status IN ('pending','in_review');
CREATE UNIQUE INDEX one_active_successor ON brainhub.share_submissions(previous_submission_id) WHERE status IN ('pending','in_review','approved');
ALTER TABLE brainhub.review_events ADD COLUMN note text NOT NULL DEFAULT '' CHECK(length(note)<=2000);
DROP POLICY submission_update ON brainhub.share_submissions;
CREATE POLICY submission_update ON brainhub.share_submissions FOR UPDATE TO brainhub_app USING(
 (owner_user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id)) OR brainhub.has_role('reviewer')) WITH CHECK(
 (owner_user_id=brainhub.actor_id() AND status='withdrawn' AND brainhub.can_access_workspace(workspace_id)) OR
 (brainhub.has_role('reviewer') AND owner_user_id<>brainhub.actor_id() AND status IN ('pending','in_review','approved','rejected','returned','superseded')));
DROP POLICY shared_revoke ON brainhub.shared_cards;
CREATE POLICY shared_revoke ON brainhub.shared_cards FOR UPDATE TO brainhub_app USING(EXISTS(
 SELECT 1 FROM brainhub.share_submissions s WHERE s.id=submission_id AND
 ((s.owner_user_id=brainhub.actor_id() AND s.status='withdrawn') OR (brainhub.has_role('reviewer') AND s.status='superseded' AND s.owner_user_id<>brainhub.actor_id())))) WITH CHECK(status='revoked');
CREATE OR REPLACE FUNCTION brainhub.protect_submission_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.snapshot IS DISTINCT FROM OLD.snapshot OR NEW.snapshot_sha256 IS DISTINCT FROM OLD.snapshot_sha256
 OR NEW.source_revision_id<>OLD.source_revision_id OR NEW.owner_user_id<>OLD.owner_user_id OR NEW.workspace_id<>OLD.workspace_id
 OR NEW.card_id<>OLD.card_id OR NEW.previous_submission_id IS DISTINCT FROM OLD.previous_submission_id THEN RAISE EXCEPTION 'frozen submission'; END IF;
 IF NEW.version<>OLD.version+1 OR NOT(
 (OLD.status='pending' AND NEW.status IN ('in_review','approved','rejected','returned','withdrawn')) OR
 (OLD.status='in_review' AND NEW.status IN ('pending','in_review','approved','rejected','returned','withdrawn')) OR
 (OLD.status='returned' AND NEW.status='withdrawn') OR
 (OLD.status='approved' AND NEW.status IN ('withdrawn','superseded'))) THEN RAISE EXCEPTION 'invalid submission transition'; END IF;
 IF OLD.claimed_by IS NOT NULL AND NEW.claimed_by IS DISTINCT FROM OLD.claimed_by AND NOT(
 OLD.status='in_review' AND NEW.status='pending' AND NEW.claimed_by IS NULL AND brainhub.has_role('reviewer')
 AND (OLD.claimed_by=brainhub.actor_id() OR OLD.claim_expires_at<=now())) THEN RAISE EXCEPTION 'review ownership is frozen'; END IF;
 RETURN NEW;
END $$;
CREATE FUNCTION brainhub.check_submission_parent() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF NEW.previous_submission_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM brainhub.share_submissions s
 WHERE s.id=NEW.previous_submission_id AND s.workspace_id=NEW.workspace_id AND s.owner_user_id=NEW.owner_user_id
 AND s.card_id=NEW.card_id AND s.status IN ('returned','rejected','approved')) THEN RAISE EXCEPTION 'invalid predecessor'; END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION brainhub.check_submission_parent() FROM PUBLIC;
CREATE TRIGGER submission_parent_scope BEFORE INSERT ON brainhub.share_submissions FOR EACH ROW EXECUTE FUNCTION brainhub.check_submission_parent();
CREATE TRIGGER immutable_review_event BEFORE UPDATE OR DELETE ON brainhub.review_events FOR EACH ROW EXECUTE FUNCTION brainhub.reject_revision_mutation();
DROP POLICY review_event_read ON brainhub.review_events;
CREATE POLICY review_event_read ON brainhub.review_events FOR SELECT TO brainhub_app USING(
 brainhub.has_role('reviewer') OR brainhub.has_role('auditor') OR actor_id=brainhub.actor_id() OR EXISTS(
 SELECT 1 FROM brainhub.share_submissions s WHERE s.id=submission_id AND s.owner_user_id=brainhub.actor_id() AND brainhub.can_access_workspace(s.workspace_id)));
-- Reviewers may see revoked shared-card metadata for replacement, never its revoked body.
CREATE POLICY shared_review_metadata ON brainhub.shared_cards FOR SELECT TO brainhub_app USING(brainhub.has_role('reviewer'));
