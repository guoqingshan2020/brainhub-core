-- Local model accounting, real antivirus provenance and bounded workspace resources.
SET LOCAL ROLE brainhub_owner;
ALTER TABLE brainhub.book_files ADD COLUMN scan_report jsonb NOT NULL DEFAULT '{"status":"not_scanned","engine":"none"}';
GRANT UPDATE(scan_report) ON brainhub.book_files TO brainhub_app;
CREATE TABLE brainhub.workspace_quotas (
 workspace_id uuid PRIMARY KEY REFERENCES brainhub.workspaces(id),
 max_books integer NOT NULL DEFAULT 100 CHECK(max_books BETWEEN 1 AND 100000),
 max_storage_bytes bigint NOT NULL DEFAULT 1073741824 CHECK(max_storage_bytes BETWEEN 1048576 AND 1099511627776),
 max_active_tasks integer NOT NULL DEFAULT 4 CHECK(max_active_tasks BETWEEN 1 AND 100),
 daily_model_tokens integer NOT NULL DEFAULT 100000 CHECK(daily_model_tokens BETWEEN 0 AND 100000000),
 version integer NOT NULL DEFAULT 1 CHECK(version>0)
);
CREATE TABLE brainhub.model_reservations (
 task_id uuid NOT NULL REFERENCES brainhub.tasks(id), attempt integer NOT NULL, lease_token uuid NOT NULL,
 workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id), tokens integer NOT NULL CHECK(tokens>0),
 created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(task_id,lease_token)
);
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['workspace_quotas','model_reservations'] LOOP
  EXECUTE format('ALTER TABLE brainhub.%I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('ALTER TABLE brainhub.%I FORCE ROW LEVEL SECURITY',t);
  EXECUTE format('CREATE POLICY owner_internal ON brainhub.%I TO brainhub_owner USING(true) WITH CHECK(true)',t);
  EXECUTE format('CREATE POLICY tenant_read ON brainhub.%I FOR SELECT TO brainhub_app USING(brainhub.can_access_workspace(workspace_id))',t);
 END LOOP;
END $$;
GRANT SELECT ON brainhub.workspace_quotas TO brainhub_app;
GRANT SELECT(task_id,attempt,workspace_id,tokens,created_at) ON brainhub.model_reservations TO brainhub_app;
CREATE FUNCTION brainhub.enforce_resource_quota() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE q brainhub.workspace_quotas; used bigint;
BEGIN
 IF TG_TABLE_NAME='tasks' AND TG_OP='UPDATE' AND (NEW.status NOT IN ('queued','running') OR OLD.status IN ('queued','running')) THEN RETURN NEW; END IF;
 IF TG_TABLE_NAME='books' AND TG_OP='UPDATE' AND (NEW.status<>'active' OR OLD.status='active') THEN RETURN NEW; END IF;
 INSERT INTO brainhub.workspace_quotas(workspace_id) VALUES(NEW.workspace_id) ON CONFLICT DO NOTHING;
 SELECT * INTO q FROM brainhub.workspace_quotas WHERE workspace_id=NEW.workspace_id FOR UPDATE;
 IF TG_TABLE_NAME='books' THEN
  SELECT count(*) INTO used FROM brainhub.books WHERE workspace_id=NEW.workspace_id AND status='active';
  IF used>=q.max_books THEN RAISE EXCEPTION 'workspace quota exceeded' USING ERRCODE='54000'; END IF;
 ELSIF TG_TABLE_NAME='upload_sessions' THEN
  SELECT coalesce(sum(size_bytes),0) INTO used FROM brainhub.book_files WHERE workspace_id=NEW.workspace_id;
  SELECT used+coalesce(sum(coalesce(expected_size,33554432)),0) INTO used FROM brainhub.upload_sessions WHERE workspace_id=NEW.workspace_id AND status IN ('initiated','uploading','verifying') AND expires_at>now();
  IF used+coalesce(NEW.expected_size,33554432)>q.max_storage_bytes THEN RAISE EXCEPTION 'workspace quota exceeded' USING ERRCODE='54000'; END IF;
 ELSIF TG_TABLE_NAME='tasks' THEN
  SELECT count(*) INTO used FROM brainhub.tasks WHERE workspace_id=NEW.workspace_id AND status IN ('queued','running');
  IF used>=q.max_active_tasks THEN RAISE EXCEPTION 'workspace quota exceeded' USING ERRCODE='54000'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER book_quota BEFORE INSERT OR UPDATE OF status ON brainhub.books FOR EACH ROW EXECUTE FUNCTION brainhub.enforce_resource_quota();
CREATE TRIGGER upload_quota BEFORE INSERT ON brainhub.upload_sessions FOR EACH ROW EXECUTE FUNCTION brainhub.enforce_resource_quota();
CREATE TRIGGER task_quota BEFORE INSERT OR UPDATE OF status ON brainhub.tasks FOR EACH ROW EXECUTE FUNCTION brainhub.enforce_resource_quota();
CREATE FUNCTION brainhub.reserve_model_budget(wanted uuid, token uuid, amount integer) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
DECLARE t brainhub.tasks; q brainhub.workspace_quotas; used bigint;
BEGIN
 SELECT * INTO t FROM brainhub.tasks WHERE id=wanted FOR UPDATE;
 IF t.id IS NULL OR t.lease_token IS DISTINCT FROM token OR t.lease_expires_at<=now() OR t.status<>'running' OR t.cancel_requested OR NOT brainhub.task_authorized(wanted) OR amount<>9728 THEN RETURN false; END IF;
 INSERT INTO brainhub.workspace_quotas(workspace_id) VALUES(t.workspace_id) ON CONFLICT DO NOTHING;
 SELECT * INTO q FROM brainhub.workspace_quotas WHERE workspace_id=t.workspace_id FOR UPDATE;
 IF EXISTS(SELECT 1 FROM brainhub.model_reservations WHERE task_id=t.id AND lease_token=token) THEN RETURN true; END IF;
 SELECT coalesce(sum(tokens),0) INTO used FROM brainhub.model_reservations WHERE workspace_id=t.workspace_id AND created_at>=date_trunc('day',now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC';
 IF used+amount>q.daily_model_tokens THEN RETURN false; END IF;
 INSERT INTO brainhub.model_reservations(task_id,attempt,lease_token,workspace_id,tokens) VALUES(t.id,t.attempt,token,t.workspace_id,amount);
 RETURN true;
END $$;
REVOKE ALL ON FUNCTION brainhub.enforce_resource_quota(),brainhub.reserve_model_budget(uuid,uuid,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION brainhub.reserve_model_budget(uuid,uuid,integer) TO brainhub_task_worker;
