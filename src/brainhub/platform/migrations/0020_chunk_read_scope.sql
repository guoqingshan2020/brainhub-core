-- Evaluate tenant authorization once per statement, not once per chunk.
SET LOCAL ROLE brainhub_owner;
CREATE FUNCTION brainhub.readable_workspace_ids() RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
 SELECT w.id FROM brainhub.workspaces w
 JOIN brainhub.memberships m ON m.workspace_id=w.id
 WHERE w.status='active' AND m.status='active'
 AND m.user_id=(SELECT brainhub.actor_id())
 AND (SELECT brainhub.has_role('user'))
$$;
REVOKE ALL ON FUNCTION brainhub.readable_workspace_ids() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION brainhub.readable_workspace_ids() TO brainhub_app;
ALTER POLICY workspace_read ON brainhub.parsed_chunks
 USING(workspace_id IN (SELECT brainhub.readable_workspace_ids()));
