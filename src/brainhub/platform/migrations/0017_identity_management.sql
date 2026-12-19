-- Explicit identity management. No private content privileges are added.
SET LOCAL ROLE brainhub_owner;
ALTER TABLE brainhub.users ADD COLUMN display_name text NOT NULL DEFAULT '' CHECK(length(display_name)<=100);
ALTER TABLE brainhub.users ADD COLUMN must_change_password boolean NOT NULL DEFAULT false;
ALTER TABLE brainhub.governance_requests DROP CONSTRAINT governance_requests_action_check;
ALTER TABLE brainhub.governance_requests ADD CHECK(action IN
 ('user.status','user.roles','workspace.quota','user.create','user.profile','user.password',
  'workspace.create','workspace.profile','workspace.status'));
CREATE TABLE brainhub.credential_proposals (
 request_id uuid PRIMARY KEY REFERENCES brainhub.governance_requests(id),
 password_hash text NOT NULL CHECK(password_hash ~ '^scrypt\$32768\$8\$1\$[a-f0-9]{32}\$[a-f0-9]{64}$')
);
ALTER TABLE brainhub.credential_proposals ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.credential_proposals FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_internal ON brainhub.credential_proposals TO brainhub_owner USING(true) WITH CHECK(true);

CREATE FUNCTION brainhub.identity_state() RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE result jsonb;
BEGIN
 SELECT jsonb_build_object('must_change_password',u.must_change_password,'display_name',u.display_name,
  'login_name',u.login_name) INTO result FROM brainhub.users u WHERE u.id=brainhub.actor_id();
 IF result IS NULL THEN RAISE EXCEPTION 'unauthorized' USING ERRCODE='42501'; END IF;
 RETURN result;
END $$;
CREATE OR REPLACE FUNCTION brainhub.has_role(wanted text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
 SELECT EXISTS(SELECT 1 FROM brainhub.user_roles r JOIN brainhub.users u ON u.id=r.user_id
 WHERE r.user_id=brainhub.actor_id() AND r.role_code=wanted AND NOT u.must_change_password)
$$;

-- Keep legacy entry points and signatures for existing clients.
ALTER FUNCTION brainhub.request_governance(uuid,uuid,text,jsonb) RENAME TO request_governance_v1;
ALTER FUNCTION brainhub.decide_governance(uuid,integer,text) RENAME TO decide_governance_v1;
REVOKE ALL ON FUNCTION brainhub.request_governance_v1(uuid,uuid,text,jsonb),brainhub.decide_governance_v1(uuid,integer,text) FROM brainhub_app;

CREATE FUNCTION brainhub.request_governance(wanted uuid,target uuid,command text,details jsonb) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE target_v integer;
BEGIN
 IF NOT brainhub.has_role('admin') OR target=brainhub.actor_id() THEN RAISE EXCEPTION 'forbidden' USING ERRCODE='42501'; END IF;
 IF command IN ('user.status','user.roles','workspace.quota') THEN
  RETURN brainhub.request_governance_v1(wanted,target,command,details);
 END IF;
 IF command IS NULL OR details IS NULL OR jsonb_typeof(details)<>'object' THEN RAISE EXCEPTION 'invalid action'; END IF;
 IF command='user.profile' THEN
  IF details-'display_name'<>'{}'::jsonb OR jsonb_typeof(details->'display_name') IS DISTINCT FROM 'string'
   OR length(details->>'display_name')>100 OR details->>'display_name' ~ '[[:cntrl:]]' THEN RAISE EXCEPTION 'invalid profile'; END IF;
  SELECT governance_version INTO target_v FROM brainhub.users WHERE id=target FOR SHARE;
 ELSIF command='workspace.create' THEN
  IF details-'name'<>'{}'::jsonb OR jsonb_typeof(details->'name') IS DISTINCT FROM 'string' THEN RAISE EXCEPTION 'invalid name'; END IF;
  SELECT governance_version INTO target_v FROM brainhub.users u WHERE u.id=target AND u.status='active'
   AND EXISTS(SELECT 1 FROM brainhub.user_roles r WHERE r.user_id=u.id AND r.role_code='user') FOR SHARE;
  IF EXISTS(SELECT 1 FROM brainhub.workspaces WHERE owner_user_id=target) THEN RAISE EXCEPTION 'workspace already exists'; END IF;
 ELSIF command IN ('workspace.profile','workspace.status') THEN
  SELECT version INTO target_v FROM brainhub.workspaces WHERE id=target FOR SHARE;
  IF command='workspace.profile' AND (details-'name'<>'{}'::jsonb OR jsonb_typeof(details->'name') IS DISTINCT FROM 'string') THEN RAISE EXCEPTION 'invalid name'; END IF;
  IF command='workspace.status' AND (details IS DISTINCT FROM jsonb_build_object('status',details->>'status')
   OR coalesce(details->>'status','') NOT IN ('active','suspended','archived')) THEN RAISE EXCEPTION 'invalid status'; END IF;
 ELSE RAISE EXCEPTION 'invalid action';
 END IF;
 IF command IN ('workspace.create','workspace.profile') AND
  (length(btrim(details->>'name')) NOT BETWEEN 1 AND 100 OR details->>'name' ~ '[[:cntrl:]]') THEN RAISE EXCEPTION 'invalid name'; END IF;
 IF target_v IS NULL THEN RAISE EXCEPTION 'unknown target'; END IF;
 INSERT INTO brainhub.governance_requests(id,requester_id,target_id,target_version,action,payload)
 VALUES(wanted,brainhub.actor_id(),target,target_v,command,details);
 INSERT INTO brainhub.governance_events(id,actor_id,request_id,action) VALUES(gen_random_uuid(),brainhub.actor_id(),wanted,'requested');
 RETURN wanted;
END $$;


CREATE FUNCTION brainhub.ensure_personal_workspace(wanted_owner uuid,wanted_name text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE wid uuid;
BEGIN
 INSERT INTO brainhub.workspaces(id,owner_user_id,name) VALUES(gen_random_uuid(),wanted_owner,wanted_name)
 ON CONFLICT(owner_user_id) DO NOTHING;
 SELECT id INTO wid FROM brainhub.workspaces WHERE owner_user_id=wanted_owner;
 INSERT INTO brainhub.memberships(workspace_id,user_id,role) VALUES(wid,wanted_owner,'owner') ON CONFLICT DO NOTHING;
 INSERT INTO brainhub.workspace_quotas(workspace_id) VALUES(wid) ON CONFLICT DO NOTHING;
END $$;

CREATE FUNCTION brainhub.decide_governance(wanted uuid,expected integer,decision text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE r brainhub.governance_requests; result jsonb; current_v integer; secret text;
BEGIN
 IF NOT brainhub.has_role('admin') OR decision IS NULL OR decision NOT IN ('approve','reject') THEN RAISE EXCEPTION 'forbidden' USING ERRCODE='42501'; END IF;
 PERFORM pg_advisory_xact_lock(81362001);
 SELECT * INTO r FROM brainhub.governance_requests WHERE id=wanted FOR UPDATE;
 IF r.id IS NULL OR r.status<>'pending' OR r.version<>expected OR r.expires_at<=now() THEN RAISE EXCEPTION 'request conflict' USING ERRCODE='40001'; END IF;
 IF r.requester_id=brainhub.actor_id() OR (r.action IN ('user.create','user.profile','user.password','user.roles','user.status','workspace.create') AND r.target_id=brainhub.actor_id()) THEN RAISE EXCEPTION 'self approval forbidden' USING ERRCODE='42501'; END IF;
 IF NOT EXISTS(SELECT 1 FROM brainhub.users u JOIN brainhub.user_roles ur ON ur.user_id=u.id WHERE u.id=r.requester_id AND u.status='active' AND NOT u.must_change_password AND ur.role_code='admin') THEN RAISE EXCEPTION 'requester authorization revoked' USING ERRCODE='42501'; END IF;
 IF r.action IN ('user.status','user.roles','workspace.quota') THEN
  result:=brainhub.decide_governance_v1(wanted,expected,decision);
  IF decision='approve' AND r.action='user.roles' AND r.payload->'roles' ? 'user' THEN
   PERFORM brainhub.ensure_personal_workspace(r.target_id,'我的空间');
  END IF;
  RETURN result;
 END IF;
 IF decision='approve' THEN
  IF r.action='user.create' THEN
   SELECT password_hash INTO secret FROM brainhub.credential_proposals WHERE request_id=wanted;
   IF secret IS NULL THEN RAISE EXCEPTION 'credential expired' USING ERRCODE='40001'; END IF;
   INSERT INTO brainhub.users(id,login_name,display_name,password_hash,status,must_change_password)
    VALUES(r.target_id,r.payload->>'login_name',r.payload->>'display_name',secret,'active',true);
   INSERT INTO brainhub.user_roles(user_id,role_code) SELECT DISTINCT r.target_id,value FROM jsonb_array_elements_text(r.payload->'roles');
   IF r.payload->'roles' ? 'user' THEN PERFORM brainhub.ensure_personal_workspace(r.target_id,'我的空间'); END IF;
  ELSE
   IF r.action LIKE 'user.%' OR r.action='workspace.create' THEN
    SELECT governance_version INTO current_v FROM brainhub.users WHERE id=r.target_id FOR UPDATE;
   ELSE SELECT version INTO current_v FROM brainhub.workspaces WHERE id=r.target_id FOR UPDATE;
   END IF;
   IF current_v IS NULL OR current_v<>r.target_version THEN RAISE EXCEPTION 'target changed' USING ERRCODE='40001'; END IF;
   IF r.action='user.profile' THEN
    UPDATE brainhub.users SET display_name=r.payload->>'display_name',governance_version=governance_version+1 WHERE id=r.target_id;
   ELSIF r.action='user.password' THEN
    SELECT password_hash INTO secret FROM brainhub.credential_proposals WHERE request_id=wanted;
    IF secret IS NULL THEN RAISE EXCEPTION 'credential expired' USING ERRCODE='40001'; END IF;
    UPDATE brainhub.users SET password_hash=secret,must_change_password=true,failed_attempts=0,locked_until=NULL,governance_version=governance_version+1 WHERE id=r.target_id;
    UPDATE brainhub.sessions SET revoked_at=now() WHERE user_id=r.target_id AND revoked_at IS NULL;
   ELSIF r.action='workspace.create' THEN
    IF NOT EXISTS(SELECT 1 FROM brainhub.users u JOIN brainhub.user_roles ur ON ur.user_id=u.id WHERE u.id=r.target_id AND u.status='active' AND ur.role_code='user') OR EXISTS(SELECT 1 FROM brainhub.workspaces WHERE owner_user_id=r.target_id) THEN RAISE EXCEPTION 'owner changed' USING ERRCODE='40001'; END IF;
    PERFORM brainhub.ensure_personal_workspace(r.target_id,btrim(r.payload->>'name'));
   ELSIF r.action='workspace.profile' THEN
    UPDATE brainhub.workspaces SET name=btrim(r.payload->>'name'),version=version+1,updated_at=now() WHERE id=r.target_id;
   ELSIF r.action='workspace.status' THEN
    UPDATE brainhub.workspaces SET status=r.payload->>'status',version=version+1,updated_at=now() WHERE id=r.target_id;
   ELSE RAISE EXCEPTION 'invalid action'; END IF;
  END IF;
 END IF;
 DELETE FROM brainhub.credential_proposals WHERE request_id=wanted;
 UPDATE brainhub.governance_requests SET status=CASE WHEN decision='approve' THEN 'approved' ELSE 'rejected' END,decided_by=brainhub.actor_id(),version=version+1 WHERE id=wanted;
 INSERT INTO brainhub.governance_events(id,actor_id,request_id,action) VALUES(gen_random_uuid(),brainhub.actor_id(),wanted,decision);
 RETURN jsonb_build_object('id',wanted,'status',CASE WHEN decision='approve' THEN 'approved' ELSE 'rejected' END,'version',expected+1);
END $$;

CREATE FUNCTION brainhub.managed_users(wanted uuid DEFAULT NULL) RETURNS SETOF jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF NOT brainhub.has_role('admin') THEN RAISE EXCEPTION 'forbidden' USING ERRCODE='42501'; END IF;
 RETURN QUERY SELECT jsonb_build_object('id',u.id,'login_name',u.login_name,'display_name',u.display_name,'status',u.status,
  'roles',ARRAY(SELECT role_code FROM brainhub.user_roles WHERE user_id=u.id ORDER BY role_code),
  'version',u.governance_version,'created_at',u.created_at,'must_change_password',u.must_change_password,
  'workspace_id',(SELECT w.id FROM brainhub.workspaces w WHERE w.owner_user_id=u.id),
  'last_login_at',(SELECT max(e.created_at) FROM brainhub.auth_events e WHERE e.actor_id=u.id AND e.action='login_succeeded'))
 FROM brainhub.users u WHERE wanted IS NULL OR u.id=wanted ORDER BY u.created_at,u.id LIMIT 200;
END $$;
CREATE FUNCTION brainhub.managed_workspaces(wanted uuid DEFAULT NULL) RETURNS SETOF jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF NOT brainhub.has_role('admin') THEN RAISE EXCEPTION 'forbidden' USING ERRCODE='42501'; END IF;
 RETURN QUERY SELECT jsonb_build_object('id',w.id,'owner_user_id',w.owner_user_id,'owner_login',u.login_name,
  'name',w.name,'type',w.type,'status',w.status,'version',w.version,'created_at',w.created_at,
  'members',(SELECT coalesce(jsonb_agg(jsonb_build_object('user_id',m.user_id,'role',m.role,'status',m.status)),'[]'::jsonb) FROM brainhub.memberships m WHERE m.workspace_id=w.id),
  'books',(SELECT count(*) FROM brainhub.books b WHERE b.workspace_id=w.id),
  'cards',(SELECT count(*) FROM brainhub.cards c WHERE c.workspace_id=w.id),
  'tasks',(SELECT count(*) FROM brainhub.tasks t WHERE t.workspace_id=w.id),
  'storage_bytes',(SELECT coalesce(sum(f.size_bytes),0) FROM brainhub.book_files f WHERE f.workspace_id=w.id),
  'quota',coalesce((SELECT to_jsonb(q)-'workspace_id' FROM brainhub.workspace_quotas q WHERE q.workspace_id=w.id),
   jsonb_build_object('max_books',100,'max_storage_bytes',1073741824,'max_active_tasks',4,'daily_model_tokens',100000,'version',1)))
 FROM brainhub.workspaces w JOIN brainhub.users u ON u.id=w.owner_user_id
 WHERE wanted IS NULL OR w.id=wanted ORDER BY w.created_at,w.id LIMIT 200;
END $$;

-- Changing one's password is auth-only, validates its session again and revokes all sessions.
CREATE FUNCTION brainhub.change_own_password(wanted_hash text,previous_hash text,new_hash text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE uid uuid;
BEGIN
 SELECT u.id INTO uid FROM brainhub.users u JOIN brainhub.sessions s ON s.user_id=u.id
  WHERE s.token_hash=wanted_hash AND s.revoked_at IS NULL AND s.expires_at>now() AND u.status='active' FOR UPDATE OF u;
 IF uid IS NULL OR NOT EXISTS(SELECT 1 FROM brainhub.users WHERE id=uid AND password_hash=previous_hash)
  OR new_hash !~ '^scrypt\$32768\$8\$1\$[a-f0-9]{32}\$[a-f0-9]{64}$' THEN RETURN false; END IF;
 UPDATE brainhub.users SET password_hash=new_hash,must_change_password=false,failed_attempts=0,locked_until=NULL,governance_version=governance_version+1 WHERE id=uid;
 UPDATE brainhub.sessions SET revoked_at=now() WHERE user_id=uid AND revoked_at IS NULL;
 INSERT INTO brainhub.governance_events(id,actor_id,action) VALUES(gen_random_uuid(),uid,'password_changed');
 RETURN true;
END $$;

CREATE FUNCTION brainhub.request_credential(wanted uuid,target uuid,command text,details jsonb,secret_hash text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE target_v integer;
BEGIN
 IF NOT brainhub.has_role('admin') OR target=brainhub.actor_id() THEN RAISE EXCEPTION 'forbidden' USING ERRCODE='42501'; END IF;
 IF command IS NULL OR command NOT IN ('user.create','user.password') OR details IS NULL OR jsonb_typeof(details)<>'object' THEN RAISE EXCEPTION 'invalid action'; END IF;
 IF command='user.create' THEN
  IF details-ARRAY['login_name','display_name','roles']<>'{}'::jsonb
   OR jsonb_typeof(details->'login_name') IS DISTINCT FROM 'string' OR (details->>'login_name') !~ '^[a-z0-9][a-z0-9_.-]{2,63}$'
   OR jsonb_typeof(details->'display_name') IS DISTINCT FROM 'string' OR length(details->>'display_name')>100 OR details->>'display_name' ~ '[[:cntrl:]]'
   OR jsonb_typeof(details->'roles') IS DISTINCT FROM 'array' THEN RAISE EXCEPTION 'invalid create'; END IF;
  IF jsonb_array_length(details->'roles') NOT BETWEEN 1 AND 5 OR EXISTS(SELECT 1 FROM jsonb_array_elements_text(details->'roles') r(value)
    WHERE value NOT IN ('user','reviewer','admin','ops','auditor')) THEN RAISE EXCEPTION 'invalid roles'; END IF;
  IF EXISTS(SELECT 1 FROM brainhub.users WHERE id=target OR login_name=details->>'login_name') THEN RAISE EXCEPTION 'identity exists'; END IF;
  target_v:=1;
 ELSE
  IF details<>'{}'::jsonb THEN RAISE EXCEPTION 'invalid reset'; END IF;
  SELECT governance_version INTO target_v FROM brainhub.users WHERE id=target FOR SHARE;
  IF target_v IS NULL THEN RAISE EXCEPTION 'unknown target'; END IF;
 END IF;
 -- Remove expired secret material; pending requests remain immutable audit metadata.
 DELETE FROM brainhub.credential_proposals p USING brainhub.governance_requests r WHERE p.request_id=r.id AND r.expires_at<=now();
 INSERT INTO brainhub.governance_requests(id,requester_id,target_id,target_version,action,payload)
 VALUES(wanted,brainhub.actor_id(),target,target_v,command,details);
 INSERT INTO brainhub.credential_proposals VALUES(wanted,secret_hash);
 INSERT INTO brainhub.governance_events(id,actor_id,request_id,action) VALUES(gen_random_uuid(),brainhub.actor_id(),wanted,'requested');
 RETURN wanted;
END $$;
REVOKE ALL ON FUNCTION brainhub.identity_state(),brainhub.request_governance(uuid,uuid,text,jsonb),brainhub.request_credential(uuid,uuid,text,jsonb,text),brainhub.decide_governance(uuid,integer,text),brainhub.managed_users(uuid),brainhub.managed_workspaces(uuid),brainhub.ensure_personal_workspace(uuid,text),brainhub.change_own_password(text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION brainhub.identity_state(),brainhub.request_governance(uuid,uuid,text,jsonb),brainhub.request_credential(uuid,uuid,text,jsonb,text),brainhub.decide_governance(uuid,integer,text),brainhub.managed_users(uuid),brainhub.managed_workspaces(uuid) TO brainhub_app;
GRANT EXECUTE ON FUNCTION brainhub.change_own_password(text,text,text) TO brainhub_auth;

CREATE FUNCTION brainhub.request_versioned_governance(wanted uuid,target uuid,command text,details jsonb,expected integer) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE result uuid; actual integer;
BEGIN
 result:=brainhub.request_governance(wanted,target,command,details);
 SELECT target_version INTO actual FROM brainhub.governance_requests WHERE id=result;
 IF expected IS NULL OR expected<>actual THEN RAISE EXCEPTION 'stale target' USING ERRCODE='40001'; END IF;
 RETURN result;
END $$;
CREATE FUNCTION brainhub.request_versioned_credential(wanted uuid,target uuid,command text,details jsonb,secret_hash text,expected integer) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE result uuid; actual integer;
BEGIN
 result:=brainhub.request_credential(wanted,target,command,details,secret_hash);
 SELECT target_version INTO actual FROM brainhub.governance_requests WHERE id=result;
 IF command='user.password' AND (expected IS NULL OR expected<>actual) THEN RAISE EXCEPTION 'stale target' USING ERRCODE='40001'; END IF;
 RETURN result;
END $$;
REVOKE ALL ON FUNCTION brainhub.request_versioned_governance(uuid,uuid,text,jsonb,integer),brainhub.request_versioned_credential(uuid,uuid,text,jsonb,text,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION brainhub.request_versioned_governance(uuid,uuid,text,jsonb,integer),brainhub.request_versioned_credential(uuid,uuid,text,jsonb,text,integer) TO brainhub_app;
