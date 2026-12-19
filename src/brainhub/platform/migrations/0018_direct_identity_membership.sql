-- User management is immediate, admin/ops only. Workspace grants are explicit.
SET LOCAL ROLE brainhub_owner;
ALTER TABLE brainhub.memberships DROP CONSTRAINT memberships_role_check;
ALTER TABLE brainhub.memberships ADD CHECK(role IN ('owner','member'));

CREATE OR REPLACE FUNCTION brainhub.can_access_workspace(wanted uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
 SELECT brainhub.has_role('user') AND EXISTS(
  SELECT 1 FROM brainhub.workspaces w JOIN brainhub.memberships m ON m.workspace_id=w.id
  WHERE w.id=wanted AND w.status='active' AND m.status='active' AND m.user_id=brainhub.actor_id())
$$;
-- Only platform administrators/operators may change workspace metadata.
DROP POLICY workspace_update ON brainhub.workspaces;
REVOKE UPDATE(name,version,updated_at) ON brainhub.workspaces FROM brainhub_app;

-- Content writes still require a row lock, without granting metadata UPDATE.
CREATE FUNCTION brainhub.lock_accessible_workspace(wanted uuid) RETURNS uuid
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF NOT brainhub.can_access_workspace(wanted) THEN RAISE EXCEPTION 'workspace forbidden' USING ERRCODE='42501'; END IF;
 PERFORM id FROM brainhub.workspaces WHERE id=wanted FOR UPDATE;
 IF NOT brainhub.can_access_workspace(wanted) THEN RAISE EXCEPTION 'workspace forbidden' USING ERRCODE='42501'; END IF;
 RETURN wanted;
END
$$;
REVOKE ALL ON FUNCTION brainhub.lock_accessible_workspace(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION brainhub.lock_accessible_workspace(uuid) TO brainhub_app;

CREATE FUNCTION brainhub.manage_identity(target uuid,command text,details jsonb,secret_hash text,expected integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE actual integer; wid uuid; actor uuid:=brainhub.actor_id();
BEGIN
 IF NOT (brainhub.has_role('admin') OR brainhub.has_role('ops')) THEN RAISE EXCEPTION 'forbidden' USING ERRCODE='42501'; END IF;
 PERFORM pg_advisory_xact_lock(81362001);
 IF command IS NULL OR details IS NULL OR jsonb_typeof(details)<>'object' OR command NOT IN
  ('user.create','user.profile','user.roles','user.status','user.password','workspace.create','workspace.profile','workspace.status','workspace.member') THEN RAISE EXCEPTION 'invalid action'; END IF;
 IF command='user.create' THEN
  IF details-ARRAY['login_name','display_name','roles']<>'{}'::jsonb
   OR jsonb_typeof(details->'login_name') IS DISTINCT FROM 'string' OR details->>'login_name' !~ '^[a-z0-9][a-z0-9_.-]{2,63}$'
   OR jsonb_typeof(details->'display_name') IS DISTINCT FROM 'string' OR length(details->>'display_name')>100
   OR details->>'display_name' ~ '[[:cntrl:]]' THEN RAISE EXCEPTION 'invalid create'; END IF;
 ELSE
  IF command LIKE 'user.%' OR command='workspace.create' THEN
   SELECT governance_version INTO actual FROM brainhub.users WHERE id=target FOR UPDATE;
  ELSE SELECT version INTO actual FROM brainhub.workspaces WHERE id=target FOR UPDATE;
  END IF;
  IF actual IS NULL OR expected IS NULL OR actual<>expected THEN RAISE EXCEPTION 'target conflict' USING ERRCODE='40001'; END IF;
 END IF;
 IF command IN ('user.create','user.roles') THEN
  IF jsonb_typeof(details->'roles') IS DISTINCT FROM 'array' THEN RAISE EXCEPTION 'invalid roles'; END IF;
  IF jsonb_array_length(details->'roles') NOT BETWEEN 1 AND 5 OR EXISTS(SELECT 1 FROM jsonb_array_elements_text(details->'roles') r(value)
   WHERE value NOT IN ('user','reviewer','admin','ops','auditor')) THEN RAISE EXCEPTION 'invalid roles'; END IF;
 END IF;
 IF command IN ('user.create','user.password') AND (secret_hash IS NULL OR secret_hash !~ '^scrypt\$32768\$8\$1\$[a-f0-9]{32}\$[a-f0-9]{64}$') THEN RAISE EXCEPTION 'invalid credential'; END IF;
 IF command='user.create' THEN
  INSERT INTO brainhub.users(id,login_name,display_name,password_hash,status,must_change_password)
   VALUES(target,details->>'login_name',details->>'display_name',secret_hash,'active',true);
  INSERT INTO brainhub.user_roles SELECT DISTINCT target,value FROM jsonb_array_elements_text(details->'roles');
  IF details->'roles' ? 'user' THEN PERFORM brainhub.ensure_personal_workspace(target,'我的空间'); END IF;
 ELSIF command='user.profile' THEN
  IF details-'display_name'<>'{}'::jsonb OR jsonb_typeof(details->'display_name') IS DISTINCT FROM 'string'
   OR length(details->>'display_name')>100 OR details->>'display_name' ~ '[[:cntrl:]]' THEN RAISE EXCEPTION 'invalid profile'; END IF;
  UPDATE brainhub.users SET display_name=details->>'display_name',governance_version=governance_version+1 WHERE id=target;
 ELSIF command='user.roles' THEN
  IF details-'roles'<>'{}'::jsonb THEN RAISE EXCEPTION 'invalid payload'; END IF;
  DELETE FROM brainhub.user_roles WHERE user_id=target;
  INSERT INTO brainhub.user_roles SELECT DISTINCT target,value FROM jsonb_array_elements_text(details->'roles');
  UPDATE brainhub.users SET governance_version=governance_version+1 WHERE id=target;
  IF details->'roles' ? 'user' THEN PERFORM brainhub.ensure_personal_workspace(target,'我的空间'); END IF;
 ELSIF command='user.status' THEN
  IF details IS DISTINCT FROM jsonb_build_object('status',details->>'status') OR coalesce(details->>'status','') NOT IN ('active','disabled','locked') THEN RAISE EXCEPTION 'invalid status'; END IF;
  UPDATE brainhub.users SET status=details->>'status',governance_version=governance_version+1,failed_attempts=0,locked_until=NULL WHERE id=target;
 ELSIF command='user.password' THEN
  IF details<>'{}'::jsonb THEN RAISE EXCEPTION 'invalid reset'; END IF;
  UPDATE brainhub.users SET password_hash=secret_hash,must_change_password=true,governance_version=governance_version+1,failed_attempts=0,locked_until=NULL WHERE id=target;
 ELSIF command='workspace.create' THEN
  IF details-'name'<>'{}'::jsonb OR jsonb_typeof(details->'name') IS DISTINCT FROM 'string' THEN RAISE EXCEPTION 'invalid name'; END IF;
  IF NOT EXISTS(SELECT 1 FROM brainhub.users u JOIN brainhub.user_roles r ON r.user_id=u.id WHERE u.id=target AND u.status='active' AND r.role_code='user')
   OR EXISTS(SELECT 1 FROM brainhub.workspaces WHERE owner_user_id=target) THEN RAISE EXCEPTION 'owner conflict' USING ERRCODE='40001'; END IF;
  IF length(btrim(details->>'name')) NOT BETWEEN 1 AND 100 OR details->>'name' ~ '[[:cntrl:]]' THEN RAISE EXCEPTION 'invalid name'; END IF;
  PERFORM brainhub.ensure_personal_workspace(target,btrim(details->>'name'));
 ELSIF command='workspace.profile' THEN
  IF details-'name'<>'{}'::jsonb OR jsonb_typeof(details->'name') IS DISTINCT FROM 'string' OR length(btrim(details->>'name')) NOT BETWEEN 1 AND 100 OR details->>'name' ~ '[[:cntrl:]]' THEN RAISE EXCEPTION 'invalid name'; END IF;
  UPDATE brainhub.workspaces SET name=btrim(details->>'name'),version=version+1,updated_at=now() WHERE id=target;
 ELSIF command='workspace.status' THEN
  IF details IS DISTINCT FROM jsonb_build_object('status',details->>'status') OR coalesce(details->>'status','') NOT IN ('active','suspended','archived') THEN RAISE EXCEPTION 'invalid status'; END IF;
  UPDATE brainhub.workspaces SET status=details->>'status',version=version+1,updated_at=now() WHERE id=target;
 ELSIF command='workspace.member' THEN
  IF details-ARRAY['user_id','status']<>'{}'::jsonb OR coalesce(details->>'status','') NOT IN ('active','removed') OR jsonb_typeof(details->'user_id') IS DISTINCT FROM 'string' THEN RAISE EXCEPTION 'invalid membership'; END IF;
  IF EXISTS(SELECT 1 FROM brainhub.workspaces WHERE id=target AND owner_user_id=(details->>'user_id')::uuid) THEN RAISE EXCEPTION 'owner cannot be revoked'; END IF;
  IF NOT EXISTS(SELECT 1 FROM brainhub.users u JOIN brainhub.user_roles r ON r.user_id=u.id WHERE u.id=(details->>'user_id')::uuid AND u.status='active' AND r.role_code='user') AND details->>'status'='active' THEN RAISE EXCEPTION 'active user required'; END IF;
  INSERT INTO brainhub.memberships(workspace_id,user_id,role,status) VALUES(target,(details->>'user_id')::uuid,'member',details->>'status')
   ON CONFLICT(workspace_id,user_id) DO UPDATE SET status=excluded.status;
  UPDATE brainhub.workspaces SET version=version+1,updated_at=now() WHERE id=target;
 END IF;
 IF command IN ('user.status','user.roles','user.password') THEN
  UPDATE brainhub.sessions SET revoked_at=now() WHERE user_id=target AND revoked_at IS NULL;
 END IF;
 IF NOT EXISTS(SELECT 1 FROM brainhub.users u JOIN brainhub.user_roles r ON r.user_id=u.id WHERE u.status='active' AND r.role_code='admin' AND NOT u.must_change_password) THEN RAISE EXCEPTION 'last admin protected' USING ERRCODE='42501'; END IF;
 INSERT INTO brainhub.governance_events(id,actor_id,action) VALUES(gen_random_uuid(),actor,command||':'||target::text||CASE WHEN command='workspace.member' THEN ':'||(details->>'user_id')||':'||(details->>'status') ELSE '' END);
 SELECT id INTO wid FROM brainhub.workspaces WHERE owner_user_id=target;
 RETURN jsonb_build_object('id',target,'status','applied','workspace_id',wid);
END $$;
REVOKE ALL ON FUNCTION brainhub.manage_identity(uuid,text,jsonb,text,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION brainhub.manage_identity(uuid,text,jsonb,text,integer) TO brainhub_app;
-- Pending old user approvals must never apply after switching to direct management.
DELETE FROM brainhub.credential_proposals p USING brainhub.governance_requests r WHERE p.request_id=r.id AND r.action LIKE 'user.%';
UPDATE brainhub.governance_requests SET status='expired',version=version+1 WHERE status='pending' AND action LIKE 'user.%';
REVOKE EXECUTE ON FUNCTION brainhub.request_credential(uuid,uuid,text,jsonb,text),brainhub.request_versioned_credential(uuid,uuid,text,jsonb,text,integer) FROM brainhub_app;

CREATE OR REPLACE FUNCTION brainhub.managed_users(wanted uuid DEFAULT NULL) RETURNS SETOF jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF NOT (brainhub.has_role('admin') OR brainhub.has_role('ops')) THEN RAISE EXCEPTION 'forbidden' USING ERRCODE='42501'; END IF;
 RETURN QUERY SELECT jsonb_build_object('id',u.id,'login_name',u.login_name,'display_name',u.display_name,'status',u.status,
  'roles',ARRAY(SELECT role_code FROM brainhub.user_roles WHERE user_id=u.id ORDER BY role_code),
  'version',u.governance_version,'created_at',u.created_at,'must_change_password',u.must_change_password,
  'workspace_id',(SELECT w.id FROM brainhub.workspaces w WHERE w.owner_user_id=u.id),
  'last_login_at',(SELECT max(e.created_at) FROM brainhub.auth_events e WHERE e.actor_id=u.id AND e.action='login_succeeded'))
 FROM brainhub.users u WHERE wanted IS NULL OR u.id=wanted ORDER BY u.created_at,u.id LIMIT 200;
END $$;
CREATE OR REPLACE FUNCTION brainhub.managed_workspaces(wanted uuid DEFAULT NULL) RETURNS SETOF jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF NOT (brainhub.has_role('admin') OR brainhub.has_role('ops')) THEN RAISE EXCEPTION 'forbidden' USING ERRCODE='42501'; END IF;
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


ALTER FUNCTION brainhub.request_governance(uuid,uuid,text,jsonb) RENAME TO request_governance_v17;
REVOKE ALL ON FUNCTION brainhub.request_governance_v17(uuid,uuid,text,jsonb) FROM brainhub_app;
CREATE FUNCTION brainhub.request_governance(wanted uuid,target uuid,command text,details jsonb) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF command LIKE 'user.%' THEN RAISE EXCEPTION 'use direct user management' USING ERRCODE='42501'; END IF;
 RETURN brainhub.request_governance_v17(wanted,target,command,details);
END $$;
REVOKE ALL ON FUNCTION brainhub.request_governance(uuid,uuid,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION brainhub.request_governance(uuid,uuid,text,jsonb) TO brainhub_app;
