-- Two-person metadata governance. No admin impersonation or private body access.
SET LOCAL ROLE brainhub_owner;
ALTER TABLE brainhub.users ADD COLUMN governance_version integer NOT NULL DEFAULT 1 CHECK(governance_version>0);
CREATE TABLE brainhub.governance_requests (
 id uuid PRIMARY KEY, requester_id uuid NOT NULL REFERENCES brainhub.users(id), target_id uuid NOT NULL,
 target_version integer NOT NULL CHECK(target_version>0),
 action text NOT NULL CHECK(action IN ('user.status','user.roles','workspace.quota')), payload jsonb NOT NULL,
 status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','expired')),
 version integer NOT NULL DEFAULT 1, decided_by uuid REFERENCES brainhub.users(id),
 created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL DEFAULT now()+interval '24 hours'
);
CREATE TABLE brainhub.governance_events (
 id uuid PRIMARY KEY, actor_id uuid NOT NULL REFERENCES brainhub.users(id), request_id uuid REFERENCES brainhub.governance_requests(id),
 action text NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['governance_requests','governance_events'] LOOP
  EXECUTE format('ALTER TABLE brainhub.%I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('ALTER TABLE brainhub.%I FORCE ROW LEVEL SECURITY',t);
  EXECUTE format('CREATE POLICY owner_internal ON brainhub.%I TO brainhub_owner USING(true) WITH CHECK(true)',t);
 END LOOP;
END $$;
CREATE TRIGGER immutable_governance_event BEFORE UPDATE OR DELETE ON brainhub.governance_events FOR EACH ROW EXECUTE FUNCTION brainhub.reject_revision_mutation();
CREATE FUNCTION brainhub.governance_users() RETURNS TABLE(id uuid,login_name text,status text,roles text[],version integer)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF NOT brainhub.has_role('admin') THEN RAISE EXCEPTION 'forbidden' USING ERRCODE='42501'; END IF;
 RETURN QUERY SELECT u.id,u.login_name,u.status,ARRAY(SELECT role_code FROM brainhub.user_roles WHERE user_id=u.id ORDER BY role_code),u.governance_version FROM brainhub.users u ORDER BY u.created_at,u.id LIMIT 200;
END $$;
CREATE FUNCTION brainhub.request_governance(wanted uuid, target uuid, command text, details jsonb) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE target_v integer;
BEGIN
 IF NOT brainhub.has_role('admin') OR target=brainhub.actor_id() THEN RAISE EXCEPTION 'forbidden' USING ERRCODE='42501'; END IF;
 IF command IS NULL OR details IS NULL OR jsonb_typeof(details)<>'object' OR command NOT IN ('user.status','user.roles','workspace.quota') THEN RAISE EXCEPTION 'invalid action'; END IF;
 IF command LIKE 'user.%' AND NOT EXISTS(SELECT 1 FROM brainhub.users WHERE id=target) THEN RAISE EXCEPTION 'unknown target'; END IF;
 IF command='workspace.quota' AND NOT EXISTS(SELECT 1 FROM brainhub.workspaces WHERE id=target) THEN RAISE EXCEPTION 'unknown target'; END IF;
 IF command='user.status' AND (details IS DISTINCT FROM jsonb_build_object('status',details->>'status') OR coalesce(details->>'status','') NOT IN ('active','disabled','locked')) THEN RAISE EXCEPTION 'invalid payload'; END IF;
 IF command='user.roles' AND (jsonb_typeof(details->'roles') IS DISTINCT FROM 'array' OR details-'roles'<>'{}'::jsonb) THEN RAISE EXCEPTION 'invalid roles'; END IF;
 IF command='user.roles' THEN
  IF jsonb_array_length(details->'roles') NOT BETWEEN 1 AND 5 OR EXISTS(SELECT 1 FROM jsonb_array_elements_text(details->'roles') r(value) WHERE value NOT IN ('user','reviewer','admin','ops','auditor')) THEN RAISE EXCEPTION 'invalid roles'; END IF;
 END IF;
 IF command='workspace.quota' AND (NOT details ?& ARRAY['max_books','max_storage_bytes','max_active_tasks','daily_model_tokens','expected_version'] OR details-ARRAY['max_books','max_storage_bytes','max_active_tasks','daily_model_tokens','expected_version']<>'{}'::jsonb) THEN RAISE EXCEPTION 'invalid quota'; END IF;
 IF command LIKE 'user.%' THEN
  SELECT governance_version INTO target_v FROM brainhub.users WHERE id=target FOR SHARE;
 ELSE
  INSERT INTO brainhub.workspace_quotas(workspace_id) VALUES(target) ON CONFLICT DO NOTHING;
  SELECT version INTO target_v FROM brainhub.workspace_quotas WHERE workspace_id=target FOR SHARE;
 END IF;
 INSERT INTO brainhub.governance_requests(id,requester_id,target_id,target_version,action,payload) VALUES(wanted,brainhub.actor_id(),target,target_v,command,details);
 INSERT INTO brainhub.governance_events(id,actor_id,request_id,action) VALUES(gen_random_uuid(),brainhub.actor_id(),wanted,'requested');
 RETURN wanted;
END $$;
CREATE FUNCTION brainhub.decide_governance(wanted uuid, expected integer, decision text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE r brainhub.governance_requests; changed integer; qversion integer;
BEGIN
 IF NOT brainhub.has_role('admin') OR decision NOT IN ('approve','reject') THEN RAISE EXCEPTION 'forbidden' USING ERRCODE='42501'; END IF;
 -- Serialize last-admin checks and authority mutation, not private document access.
 PERFORM pg_advisory_xact_lock(81362001);
 SELECT * INTO r FROM brainhub.governance_requests WHERE id=wanted FOR UPDATE;
 IF r.id IS NULL OR r.status<>'pending' OR r.version<>expected OR r.expires_at<=now() THEN RAISE EXCEPTION 'request conflict' USING ERRCODE='40001'; END IF;
 IF r.requester_id=brainhub.actor_id() OR (r.action LIKE 'user.%' AND r.target_id=brainhub.actor_id()) THEN RAISE EXCEPTION 'self approval forbidden' USING ERRCODE='42501'; END IF;
 IF NOT EXISTS(SELECT 1 FROM brainhub.users u JOIN brainhub.user_roles ur ON ur.user_id=u.id WHERE u.id=r.requester_id AND u.status='active' AND ur.role_code='admin') THEN RAISE EXCEPTION 'requester authorization revoked' USING ERRCODE='42501'; END IF;
 IF decision='approve' THEN
  IF r.action LIKE 'user.%' THEN
   SELECT governance_version INTO qversion FROM brainhub.users WHERE id=r.target_id FOR UPDATE;
   IF qversion<>r.target_version THEN RAISE EXCEPTION 'target metadata changed' USING ERRCODE='40001'; END IF;
  END IF;
  IF r.action='user.status' THEN
   UPDATE brainhub.users SET status=r.payload->>'status',failed_attempts=0,locked_until=NULL,governance_version=governance_version+1 WHERE id=r.target_id;
   UPDATE brainhub.sessions SET revoked_at=now() WHERE user_id=r.target_id AND revoked_at IS NULL;
  ELSIF r.action='user.roles' THEN
   UPDATE brainhub.users SET governance_version=governance_version+1 WHERE id=r.target_id;
   DELETE FROM brainhub.user_roles WHERE user_id=r.target_id;
   INSERT INTO brainhub.user_roles(user_id,role_code) SELECT DISTINCT r.target_id,value FROM jsonb_array_elements_text(r.payload->'roles');
   UPDATE brainhub.sessions SET revoked_at=now() WHERE user_id=r.target_id AND revoked_at IS NULL;
  ELSE
   INSERT INTO brainhub.workspace_quotas(workspace_id) VALUES(r.target_id) ON CONFLICT DO NOTHING;
   SELECT version INTO qversion FROM brainhub.workspace_quotas WHERE workspace_id=r.target_id FOR UPDATE;
   IF qversion<>(r.payload->>'expected_version')::integer THEN RAISE EXCEPTION 'quota conflict' USING ERRCODE='40001'; END IF;
   UPDATE brainhub.workspace_quotas SET max_books=(r.payload->>'max_books')::integer,max_storage_bytes=(r.payload->>'max_storage_bytes')::bigint,max_active_tasks=(r.payload->>'max_active_tasks')::integer,daily_model_tokens=(r.payload->>'daily_model_tokens')::integer,version=version+1 WHERE workspace_id=r.target_id;
  END IF;
  IF NOT EXISTS(SELECT 1 FROM brainhub.users u JOIN brainhub.user_roles ur ON ur.user_id=u.id WHERE u.status='active' AND ur.role_code='admin') THEN RAISE EXCEPTION 'last active admin cannot be removed' USING ERRCODE='42501'; END IF;
 END IF;
 UPDATE brainhub.governance_requests SET status=CASE WHEN decision='approve' THEN 'approved' ELSE 'rejected' END,decided_by=brainhub.actor_id(),version=version+1 WHERE id=wanted;
 INSERT INTO brainhub.governance_events(id,actor_id,request_id,action) VALUES(gen_random_uuid(),brainhub.actor_id(),wanted,decision);
 RETURN jsonb_build_object('id',wanted,'status',CASE WHEN decision='approve' THEN 'approved' ELSE 'rejected' END,'version',expected+1);
END $$;
CREATE FUNCTION brainhub.governance_queue() RETURNS SETOF brainhub.governance_requests
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF NOT brainhub.has_role('admin') THEN RAISE EXCEPTION 'forbidden' USING ERRCODE='42501'; END IF;
 RETURN QUERY SELECT * FROM brainhub.governance_requests ORDER BY created_at DESC,id LIMIT 200;
END $$;
CREATE FUNCTION brainhub.governance_audit() RETURNS TABLE(id uuid,actor_id uuid,request_id uuid,action text,created_at timestamptz)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF NOT brainhub.has_role('auditor') THEN RAISE EXCEPTION 'forbidden' USING ERRCODE='42501'; END IF;
 RETURN QUERY SELECT e.id,e.actor_id,e.request_id,e.action,e.created_at FROM brainhub.governance_events e ORDER BY e.created_at DESC,e.id LIMIT 200;
END $$;
CREATE FUNCTION brainhub.runtime_health() RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF NOT (brainhub.has_role('admin') OR brainhub.has_role('ops')) THEN RAISE EXCEPTION 'forbidden' USING ERRCODE='42501'; END IF;
 RETURN jsonb_build_object('database','ok','queued',(SELECT count(*) FROM brainhub.tasks WHERE status='queued'),
 'expired_leases',(SELECT count(*) FROM brainhub.tasks WHERE status='running' AND lease_expires_at<now()),
 'failed_last_hour',(SELECT count(*) FROM brainhub.tasks WHERE status='failed' AND finished_at>now()-interval '1 hour'),
 'oldest_queued_seconds',(SELECT coalesce(extract(epoch FROM now()-min(created_at)),0) FROM brainhub.tasks WHERE status='queued'),
 'reserved_model_tokens_today',(SELECT coalesce(sum(tokens),0) FROM brainhub.model_reservations WHERE created_at>=date_trunc('day',now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'),
 'unscanned_objects',(SELECT count(*) FROM brainhub.book_files WHERE scan_report->>'status'<>'clean'),
 'pending_approvals',(SELECT count(*) FROM brainhub.governance_requests WHERE status='pending' AND expires_at>now()));
END $$;
REVOKE ALL ON FUNCTION brainhub.governance_users(),brainhub.request_governance(uuid,uuid,text,jsonb),brainhub.decide_governance(uuid,integer,text),brainhub.governance_queue(),brainhub.governance_audit(),brainhub.runtime_health() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION brainhub.governance_users(),brainhub.request_governance(uuid,uuid,text,jsonb),brainhub.decide_governance(uuid,integer,text),brainhub.governance_queue(),brainhub.governance_audit(),brainhub.runtime_health() TO brainhub_app;
