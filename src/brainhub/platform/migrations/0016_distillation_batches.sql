-- One bounded generation per lease, with immutable batch checkpoints.
SET LOCAL ROLE brainhub_owner;
ALTER TABLE brainhub.distillation_runs DROP CONSTRAINT run_task_unique;
ALTER TABLE brainhub.distillation_runs ADD COLUMN batch_index integer NOT NULL DEFAULT 0
 CHECK(batch_index >= 0);
ALTER TABLE brainhub.distillation_runs ADD CONSTRAINT run_task_batch_unique UNIQUE(task_id,batch_index);
GRANT SELECT ON brainhub.distillation_runs TO brainhub_task_worker;
-- A successful batch is the checkpoint. Retries may read but never rewrite it.
REVOKE UPDATE,DELETE ON brainhub.distillation_runs FROM brainhub_app;
CREATE INDEX tasks_batch_dispatch_idx ON brainhub.tasks(available_at,created_at,id)
 WHERE status IN ('queued','running');
