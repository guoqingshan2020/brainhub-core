-- V3-M3 worker least-privilege role and internal task policies.
SET LOCAL ROLE brainhub_owner;
DO $do$
BEGIN
 IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='brainhub_worker') THEN
   ALTER ROLE brainhub_worker NOLOGIN NOSUPERUSER NOBYPASSRLS;
   GRANT USAGE ON SCHEMA brainhub TO brainhub_worker;
   EXECUTE 'CREATE POLICY worker_internal ON brainhub.tasks TO brainhub_worker USING(true) WITH CHECK(true)';
   EXECUTE 'CREATE POLICY worker_internal ON brainhub.task_events TO brainhub_worker USING(true) WITH CHECK(true)';
   EXECUTE 'CREATE POLICY worker_internal ON brainhub.parsed_documents TO brainhub_worker USING(true) WITH CHECK(true)';
   EXECUTE 'CREATE POLICY worker_internal ON brainhub.parsed_chunks TO brainhub_worker USING(true) WITH CHECK(true)';
   EXECUTE 'CREATE POLICY worker_internal ON brainhub.distillation_runs TO brainhub_worker USING(true) WITH CHECK(true)';
   GRANT SELECT,UPDATE ON brainhub.tasks TO brainhub_worker;
   GRANT INSERT ON brainhub.task_events TO brainhub_worker;
   GRANT SELECT,INSERT,UPDATE ON brainhub.parsed_documents TO brainhub_worker;
   GRANT SELECT,INSERT,UPDATE ON brainhub.parsed_chunks TO brainhub_worker;
   GRANT SELECT,INSERT,UPDATE ON brainhub.distillation_runs TO brainhub_worker;
 END IF;
END $do$;
