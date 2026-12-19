-- Transactional published-revision Outbox. Dedicated local-only archive worker.
RESET ROLE;
DO $$ BEGIN
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='brainhub_archive_worker') THEN
  CREATE ROLE brainhub_archive_worker NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
 END IF;
 IF EXISTS(SELECT FROM pg_roles WHERE rolname='brainhub_archive_worker' AND (rolcanlogin OR rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole)) THEN RAISE EXCEPTION 'unsafe archive worker group'; END IF;
END $$;
SET LOCAL ROLE brainhub_owner;
GRANT USAGE ON SCHEMA brainhub TO brainhub_archive_worker;
CREATE TABLE brainhub.archive_jobs (
 id uuid PRIMARY KEY,workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id),card_id uuid NOT NULL,
 revision_id uuid NOT NULL,owner_user_id uuid NOT NULL REFERENCES brainhub.users(id),resource_version integer NOT NULL,
 snapshot jsonb NOT NULL, status text NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','running','succeeded','failed','cancelled')),
 attempt integer NOT NULL DEFAULT 0,max_attempts integer NOT NULL DEFAULT 5 CHECK(max_attempts BETWEEN 1 AND 10),
 lease_token uuid,lease_expires_at timestamptz,available_at timestamptz NOT NULL DEFAULT now(),
 bundle_sha256 text,commit_oid text,error_code text,created_at timestamptz NOT NULL DEFAULT now(),finished_at timestamptz,
 UNIQUE(card_id,revision_id),
 FOREIGN KEY(workspace_id,card_id) REFERENCES brainhub.cards(workspace_id,id),
 FOREIGN KEY(workspace_id,revision_id) REFERENCES brainhub.knowledge_revisions(workspace_id,id)
);
ALTER TABLE brainhub.archive_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.archive_jobs FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_internal ON brainhub.archive_jobs TO brainhub_owner USING(true) WITH CHECK(true);
CREATE POLICY author_read ON brainhub.archive_jobs FOR SELECT TO brainhub_app USING(owner_user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id));
CREATE POLICY archive_internal ON brainhub.archive_jobs TO brainhub_archive_worker USING(true) WITH CHECK(true);
GRANT SELECT ON brainhub.archive_jobs TO brainhub_app,brainhub_archive_worker;
GRANT UPDATE(status,attempt,lease_token,lease_expires_at,available_at,bundle_sha256,commit_oid,error_code,finished_at) ON brainhub.archive_jobs TO brainhub_archive_worker;
CREATE FUNCTION brainhub.enqueue_archive() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF NEW.published_revision_id IS NOT NULL AND NEW.published_revision_id IS DISTINCT FROM OLD.published_revision_id THEN
  INSERT INTO brainhub.archive_jobs(id,workspace_id,card_id,revision_id,owner_user_id,resource_version,snapshot)
   SELECT gen_random_uuid(),NEW.workspace_id,NEW.id,r.id,NEW.owner_user_id,NEW.version,
    jsonb_build_object('revision_id',r.id,'markdown','# ' || r.title || E'\n\n' || r.body || E'\n')
   FROM brainhub.knowledge_revisions r WHERE r.workspace_id=NEW.workspace_id AND r.id=NEW.published_revision_id ON CONFLICT(card_id,revision_id) DO NOTHING;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER publication_outbox AFTER UPDATE ON brainhub.cards FOR EACH ROW EXECUTE FUNCTION brainhub.enqueue_archive();
CREATE FUNCTION brainhub.archive_authorized(wanted uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
 SELECT EXISTS(SELECT 1 FROM brainhub.archive_jobs j JOIN brainhub.cards ca ON ca.id=j.card_id AND ca.workspace_id=j.workspace_id
 JOIN brainhub.users u ON u.id=j.owner_user_id JOIN brainhub.workspaces w ON w.id=j.workspace_id
 JOIN brainhub.memberships m ON m.workspace_id=w.id AND m.user_id=u.id JOIN brainhub.user_roles ur ON ur.user_id=u.id AND ur.role_code='user'
 WHERE j.id=wanted AND ca.status='active' AND ca.published_revision_id=j.revision_id AND ca.owner_user_id=u.id
 AND u.status='active' AND w.status='active' AND w.owner_user_id=u.id AND m.status='active')
$$;
CREATE FUNCTION brainhub.archive_gaps() RETURNS TABLE(card_id uuid,revision_id uuid,state text)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF NOT (brainhub.has_role('admin') OR brainhub.has_role('ops')) THEN RAISE EXCEPTION 'forbidden' USING ERRCODE='42501'; END IF;
 RETURN QUERY SELECT ca.id,ca.published_revision_id,coalesce(j.status,'missing') FROM brainhub.cards ca LEFT JOIN brainhub.archive_jobs j ON j.card_id=ca.id AND j.revision_id=ca.published_revision_id WHERE ca.status='active' AND ca.published_revision_id IS NOT NULL AND (j.id IS NULL OR j.status<>'succeeded') ORDER BY ca.id LIMIT 200;
END $$;
REVOKE ALL ON FUNCTION brainhub.enqueue_archive(),brainhub.archive_authorized(uuid),brainhub.archive_gaps() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION brainhub.archive_authorized(uuid) TO brainhub_archive_worker;
GRANT EXECUTE ON FUNCTION brainhub.archive_gaps() TO brainhub_app;
-- Backfill immutable published revisions, never read Markdown as authority.
INSERT INTO brainhub.archive_jobs(id,workspace_id,card_id,revision_id,owner_user_id,resource_version,snapshot)
 SELECT gen_random_uuid(),ca.workspace_id,ca.id,r.id,ca.owner_user_id,ca.version,jsonb_build_object('revision_id',r.id,'markdown','# ' || r.title || E'\n\n' || r.body || E'\n')
 FROM brainhub.cards ca JOIN brainhub.knowledge_revisions r ON r.id=ca.published_revision_id AND r.workspace_id=ca.workspace_id WHERE ca.status='active' ON CONFLICT DO NOTHING;
CREATE FUNCTION brainhub.archive_authorize_locked(wanted uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE j brainhub.archive_jobs;
BEGIN
 SELECT * INTO j FROM brainhub.archive_jobs WHERE id=wanted;
 IF j.id IS NULL THEN RETURN false; END IF;
 -- Same workspace-before-card order as application writes; retain ACL locks through local commit.
 PERFORM id FROM brainhub.workspaces WHERE id=j.workspace_id FOR SHARE;
 PERFORM id FROM brainhub.cards WHERE id=j.card_id AND workspace_id=j.workspace_id FOR SHARE;
 PERFORM id FROM brainhub.users WHERE id=j.owner_user_id FOR SHARE;
 PERFORM workspace_id FROM brainhub.memberships WHERE workspace_id=j.workspace_id AND user_id=j.owner_user_id FOR SHARE;
 PERFORM user_id FROM brainhub.user_roles WHERE user_id=j.owner_user_id AND role_code='user' FOR SHARE;
 RETURN brainhub.archive_authorized(wanted);
END $$;
REVOKE ALL ON FUNCTION brainhub.archive_authorize_locked(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION brainhub.archive_authorize_locked(uuid) TO brainhub_archive_worker;
