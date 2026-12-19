-- Immutable, version-bound parser metadata. Old snapshots remain unchanged.
SET LOCAL ROLE brainhub_owner;
ALTER TABLE brainhub.parsed_documents ADD COLUMN structure jsonb NOT NULL DEFAULT '{}'::jsonb
 CHECK(jsonb_typeof(structure)='object');
