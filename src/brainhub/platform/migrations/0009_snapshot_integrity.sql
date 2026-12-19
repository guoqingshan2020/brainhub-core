-- Enforce source/revision identity and frozen evidence independently of HTTP handlers.
SET LOCAL ROLE brainhub_owner;
ALTER TABLE brainhub.book_files ADD CONSTRAINT file_scope_unique UNIQUE(workspace_id,id);
ALTER TABLE brainhub.parsed_documents ADD CONSTRAINT document_file_scope
 FOREIGN KEY(workspace_id,source_file_id) REFERENCES brainhub.book_files(workspace_id,id);
CREATE FUNCTION brainhub.check_card_pointer() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM brainhub.knowledge_revisions r WHERE r.id=NEW.current_revision_id
  AND r.workspace_id=NEW.workspace_id AND r.book_id=NEW.book_id AND r.created_by=NEW.owner_user_id) THEN
  RAISE EXCEPTION 'invalid current revision';
 END IF;
 IF NEW.published_revision_id IS NOT NULL AND NOT EXISTS(
  SELECT 1 FROM brainhub.knowledge_revisions r WHERE r.id=NEW.published_revision_id
  AND r.workspace_id=NEW.workspace_id AND r.book_id=NEW.book_id AND r.created_by=NEW.owner_user_id) THEN
  RAISE EXCEPTION 'invalid published revision';
 END IF;
 IF TG_OP='INSERT' AND NEW.published_revision_id IS NOT NULL THEN RAISE EXCEPTION 'publication requires review'; END IF;
 IF TG_OP='UPDATE' AND NEW.published_revision_id IS DISTINCT FROM OLD.published_revision_id
  AND NEW.published_revision_id IS NOT NULL AND
  (OLD.verified_version IS DISTINCT FROM OLD.version OR NEW.published_revision_id<>OLD.current_revision_id) THEN
  RAISE EXCEPTION 'publication requires current verification';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER card_pointer_integrity BEFORE INSERT OR UPDATE ON brainhub.cards
 FOR EACH ROW EXECUTE FUNCTION brainhub.check_card_pointer();
CREATE FUNCTION brainhub.check_evidence_snapshot() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,brainhub AS $$
BEGIN
 IF EXISTS(SELECT 1 FROM brainhub.cards ca WHERE ca.workspace_id=NEW.workspace_id
  AND (ca.current_revision_id=NEW.revision_id OR ca.published_revision_id=NEW.revision_id)) THEN
  RAISE EXCEPTION 'evidence snapshot is frozen';
 END IF;
 IF NOT EXISTS(SELECT 1 FROM brainhub.knowledge_revisions r
  JOIN brainhub.parsed_chunks ch ON ch.id=NEW.chunk_id AND ch.workspace_id=r.workspace_id
  JOIN brainhub.parsed_documents d ON d.id=ch.document_id AND d.workspace_id=ch.workspace_id
  WHERE r.workspace_id=NEW.workspace_id AND r.id=NEW.revision_id AND d.book_id=r.book_id
  AND length(NEW.quote)>0 AND position(NEW.quote IN ch.content)>0) THEN
  RAISE EXCEPTION 'invalid source evidence';
 END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION brainhub.check_evidence_snapshot() FROM PUBLIC;
CREATE TRIGGER evidence_snapshot_integrity BEFORE INSERT ON brainhub.revision_evidence
 FOR EACH ROW EXECUTE FUNCTION brainhub.check_evidence_snapshot();
CREATE TRIGGER immutable_evidence BEFORE UPDATE OR DELETE ON brainhub.revision_evidence
 FOR EACH ROW EXECUTE FUNCTION brainhub.reject_revision_mutation();
CREATE TRIGGER immutable_chunk BEFORE UPDATE OR DELETE ON brainhub.parsed_chunks
 FOR EACH ROW EXECUTE FUNCTION brainhub.reject_revision_mutation();
CREATE TRIGGER immutable_document BEFORE UPDATE OR DELETE ON brainhub.parsed_documents
 FOR EACH ROW EXECUTE FUNCTION brainhub.reject_revision_mutation();
