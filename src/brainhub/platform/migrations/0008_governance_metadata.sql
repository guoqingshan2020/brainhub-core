-- Operational roles see metadata only, never private bodies or object keys.
SET LOCAL ROLE brainhub_owner;
CREATE FUNCTION brainhub.platform_overview() RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF brainhub.actor_id() IS NULL OR NOT (brainhub.has_role('admin') OR brainhub.has_role('ops')) THEN
  RAISE EXCEPTION 'forbidden' USING ERRCODE='42501';
 END IF;
 RETURN jsonb_build_object('users',(SELECT count(*) FROM brainhub.users),
 'workspaces',(SELECT count(*) FROM brainhub.workspaces),
 'task_states',(SELECT coalesce(jsonb_object_agg(status,n),'{}'::jsonb) FROM
 (SELECT status,count(*) n FROM brainhub.tasks GROUP BY status) s),
 'expired_leases',(SELECT count(*) FROM brainhub.tasks WHERE status='running' AND lease_expires_at<now()));
END $$;
CREATE FUNCTION brainhub.operational_tasks() RETURNS TABLE(
 task_id uuid,kind text,status text,attempt integer,progress smallint,error_code text,created_at timestamptz)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF brainhub.actor_id() IS NULL OR NOT (brainhub.has_role('ops') OR brainhub.has_role('admin')) THEN
  RAISE EXCEPTION 'forbidden' USING ERRCODE='42501';
 END IF;
 RETURN QUERY SELECT t.id,t.kind,t.status,t.attempt,t.progress,t.error_code,t.created_at
 FROM brainhub.tasks t ORDER BY t.created_at DESC LIMIT 100;
END $$;
CREATE FUNCTION brainhub.audit_metadata() RETURNS TABLE(
 event_id uuid,action text,resource_id uuid,resource_version integer,created_at timestamptz)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF brainhub.actor_id() IS NULL OR NOT brainhub.has_role('auditor') THEN
  RAISE EXCEPTION 'forbidden' USING ERRCODE='42501';
 END IF;
 RETURN QUERY SELECT e.id,e.action,e.resource_id,e.resource_version,e.created_at
 FROM brainhub.domain_events e ORDER BY e.created_at DESC LIMIT 100;
END $$;
REVOKE ALL ON FUNCTION brainhub.platform_overview(),brainhub.operational_tasks(),brainhub.audit_metadata() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION brainhub.platform_overview(),brainhub.operational_tasks(),brainhub.audit_metadata() TO brainhub_app;
