-- Bind ZIP preview confirmation to actor, workspace, book, target/version and exact bytes.
SET LOCAL ROLE brainhub_owner;
CREATE TABLE brainhub.import_previews (
 id uuid PRIMARY KEY,workspace_id uuid NOT NULL REFERENCES brainhub.workspaces(id),actor_id uuid NOT NULL REFERENCES brainhub.users(id),
 book_id uuid NOT NULL,card_id uuid,target_version integer,bundle_sha256 text NOT NULL CHECK(bundle_sha256 ~ '^[a-f0-9]{64}$'),
 consumed_key text,created_at timestamptz NOT NULL DEFAULT now(),expires_at timestamptz NOT NULL DEFAULT now()+interval '15 minutes',
 FOREIGN KEY(workspace_id,book_id) REFERENCES brainhub.books(workspace_id,id),
 FOREIGN KEY(workspace_id,card_id) REFERENCES brainhub.cards(workspace_id,id),
 CHECK((card_id IS NULL AND target_version IS NULL) OR (card_id IS NOT NULL AND target_version>0))
);
ALTER TABLE brainhub.import_previews ENABLE ROW LEVEL SECURITY;
ALTER TABLE brainhub.import_previews FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_internal ON brainhub.import_previews TO brainhub_owner USING(true) WITH CHECK(true);
CREATE POLICY tenant_preview ON brainhub.import_previews TO brainhub_app USING(actor_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id)) WITH CHECK(actor_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id));
GRANT SELECT,INSERT ON brainhub.import_previews TO brainhub_app;
GRANT UPDATE(consumed_key) ON brainhub.import_previews TO brainhub_app;
