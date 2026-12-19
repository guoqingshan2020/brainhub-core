-- Cloud permission is two-layered: operator workspace policy + task/document consent.
SET LOCAL ROLE brainhub_owner;
CREATE TABLE brainhub.workspace_model_policies (
 workspace_id uuid PRIMARY KEY REFERENCES brainhub.workspaces(id),
 cloud_enabled boolean NOT NULL DEFAULT false,
 updated_by uuid NOT NULL REFERENCES brainhub.users(id),
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE brainhub.task_cloud_consents (
 task_id uuid PRIMARY KEY REFERENCES brainhub.tasks(id),
 workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id),
 user_id uuid NOT NULL REFERENCES brainhub.users(id),
 document_sha256 text NOT NULL CHECK(document_sha256 ~ '^[a-f0-9]{64}$'),
 provider text NOT NULL CHECK(provider='dashscope'),
 model text NOT NULL CHECK(model='qwen-plus'),
 notice_version text NOT NULL CHECK(notice_version='cloud-book-v1'),
 granted_at timestamptz NOT NULL DEFAULT now(), revoked_at timestamptz
);
ALTER TABLE brainhub.workspace_model_policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.workspace_model_policies FORCE ROW LEVEL SECURITY;
ALTER TABLE brainhub.task_cloud_consents ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.task_cloud_consents FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_internal ON brainhub.workspace_model_policies TO brainhub_owner USING(true) WITH CHECK(true);
CREATE POLICY owner_internal ON brainhub.task_cloud_consents TO brainhub_owner USING(true) WITH CHECK(true);

CREATE FUNCTION brainhub.model_policy(wanted uuid, enabled boolean DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE allowed boolean;
BEGIN
 IF NOT (brainhub.has_role('admin') OR brainhub.has_role('ops') OR (enabled IS NULL AND brainhub.can_access_workspace(wanted))) THEN
  RAISE EXCEPTION 'forbidden' USING ERRCODE='42501';
 END IF;
 IF NOT EXISTS(SELECT 1 FROM brainhub.workspaces WHERE id=wanted) THEN RAISE EXCEPTION 'workspace missing'; END IF;
 IF enabled IS NOT NULL THEN
  INSERT INTO brainhub.workspace_model_policies(workspace_id,cloud_enabled,updated_by)
   VALUES(wanted,enabled,brainhub.actor_id()) ON CONFLICT(workspace_id) DO UPDATE
   SET cloud_enabled=excluded.cloud_enabled,updated_by=excluded.updated_by,updated_at=now();
  INSERT INTO brainhub.governance_events(id,actor_id,action)
   VALUES(gen_random_uuid(),brainhub.actor_id(),'workspace.cloud:'||wanted::text||':'||enabled::text);
 END IF;
 SELECT cloud_enabled INTO allowed FROM brainhub.workspace_model_policies WHERE workspace_id=wanted;
 RETURN jsonb_build_object('cloud_enabled',coalesce(allowed,false),'provider','dashscope','model','qwen-plus','notice_version','cloud-book-v1');
END $$;

CREATE FUNCTION brainhub.grant_task_cloud(wanted uuid, fingerprint text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE t brainhub.tasks;
BEGIN
 SELECT * INTO t FROM brainhub.tasks WHERE id=wanted FOR UPDATE;
 IF NOT FOUND OR t.created_by<>brainhub.actor_id() OR t.kind<>'distill' OR t.status<>'queued'
  OR NOT brainhub.can_access_workspace(t.workspace_id)
  OR t.payload->>'model_backend'<>'authorized-cloud'
  OR NOT EXISTS(SELECT 1 FROM brainhub.workspace_model_policies WHERE workspace_id=t.workspace_id AND cloud_enabled)
  OR NOT EXISTS(SELECT 1 FROM brainhub.parsed_documents d WHERE d.id=(t.payload->>'document_id')::uuid
   AND d.workspace_id=t.workspace_id AND d.book_id=t.book_id AND d.content_sha256=fingerprint) THEN
  RAISE EXCEPTION 'cloud consent forbidden' USING ERRCODE='42501';
 END IF;
 INSERT INTO brainhub.task_cloud_consents(task_id,workspace_id,user_id,document_sha256,provider,model,notice_version)
 VALUES(t.id,t.workspace_id,t.created_by,fingerprint,'dashscope','qwen-plus','cloud-book-v1');
 INSERT INTO brainhub.domain_events(id,workspace_id,actor_id,action,resource_id,resource_version)
 VALUES(gen_random_uuid(),t.workspace_id,t.created_by,'cloud.consent.granted',t.id,1);
END $$;

CREATE FUNCTION brainhub.cloud_task_authorized(wanted uuid, fingerprint text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
 SELECT brainhub.task_authorized(wanted) AND EXISTS(
  SELECT 1 FROM brainhub.task_cloud_consents c JOIN brainhub.tasks t ON t.id=c.task_id
  JOIN brainhub.workspace_model_policies p ON p.workspace_id=c.workspace_id AND p.cloud_enabled
  WHERE c.task_id=wanted AND c.document_sha256=fingerprint AND c.revoked_at IS NULL
   AND c.user_id=t.created_by AND c.workspace_id=t.workspace_id AND NOT t.cancel_requested)
$$;
CREATE FUNCTION brainhub.revoke_task_cloud(wanted uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE t brainhub.tasks;
BEGIN
 SELECT * INTO t FROM brainhub.tasks WHERE id=wanted FOR UPDATE;
 IF NOT FOUND OR t.created_by<>brainhub.actor_id() OR NOT brainhub.can_access_workspace(t.workspace_id) THEN
  RAISE EXCEPTION 'forbidden' USING ERRCODE='42501';
 END IF;
 UPDATE brainhub.task_cloud_consents SET revoked_at=coalesce(revoked_at,now()) WHERE task_id=wanted;
 UPDATE brainhub.tasks SET cancel_requested=true WHERE id=wanted AND status IN ('queued','running');
 INSERT INTO brainhub.domain_events(id,workspace_id,actor_id,action,resource_id,resource_version)
 VALUES(gen_random_uuid(),t.workspace_id,t.created_by,'cloud.consent.revoked',t.id,1);
END $$;
REVOKE ALL ON FUNCTION brainhub.model_policy(uuid,boolean),brainhub.grant_task_cloud(uuid,text),
 brainhub.cloud_task_authorized(uuid,text),brainhub.revoke_task_cloud(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION brainhub.model_policy(uuid,boolean),brainhub.grant_task_cloud(uuid,text),brainhub.revoke_task_cloud(uuid) TO brainhub_app;
GRANT EXECUTE ON FUNCTION brainhub.cloud_task_authorized(uuid,text) TO brainhub_task_worker;
