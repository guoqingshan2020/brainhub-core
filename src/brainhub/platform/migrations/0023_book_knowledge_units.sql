SET LOCAL ROLE brainhub_owner;
CREATE TABLE brainhub.book_unit_reviews (
 workspace_id uuid NOT NULL,book_id uuid NOT NULL,user_id uuid NOT NULL REFERENCES brainhub.users(id),
 task_id uuid NOT NULL,position integer NOT NULL CHECK(position>=0),unit_index integer NOT NULL CHECK(unit_index BETWEEN 0 AND 5),
 status text NOT NULL CHECK(status IN ('accepted','rejected')),version integer NOT NULL CHECK(version>0),
 reason text NOT NULL CHECK(length(reason) BETWEEN 1 AND 500),updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(task_id,position,unit_index),
 FOREIGN KEY(workspace_id,book_id) REFERENCES brainhub.books(workspace_id,id),
 FOREIGN KEY(workspace_id,task_id) REFERENCES brainhub.tasks(workspace_id,id)
);
CREATE TABLE brainhub.book_unit_merges (
 id uuid PRIMARY KEY,workspace_id uuid NOT NULL,book_id uuid NOT NULL,user_id uuid NOT NULL REFERENCES brainhub.users(id),
 document_id uuid NOT NULL,structure_version integer NOT NULL CHECK(structure_version>0),
 unit jsonb NOT NULL,sources jsonb NOT NULL CHECK(jsonb_array_length(sources) BETWEEN 2 AND 10),
 reason text NOT NULL CHECK(length(reason) BETWEEN 1 AND 500),created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(workspace_id,id),
 FOREIGN KEY(workspace_id,book_id) REFERENCES brainhub.books(workspace_id,id),
 FOREIGN KEY(workspace_id,document_id) REFERENCES brainhub.parsed_documents(workspace_id,id)
);
CREATE TABLE brainhub.book_unit_review_events (
 workspace_id uuid NOT NULL,book_id uuid NOT NULL,user_id uuid NOT NULL REFERENCES brainhub.users(id),
 task_id uuid NOT NULL,position integer NOT NULL CHECK(position>=0),unit_index integer NOT NULL CHECK(unit_index BETWEEN 0 AND 5),
 version integer NOT NULL CHECK(version>0),status text NOT NULL CHECK(status IN ('accepted','rejected')),
 reason text NOT NULL CHECK(length(reason) BETWEEN 1 AND 500),
 created_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(task_id,position,unit_index,version),
 FOREIGN KEY(workspace_id,task_id) REFERENCES brainhub.tasks(workspace_id,id),
 FOREIGN KEY(workspace_id,book_id) REFERENCES brainhub.books(workspace_id,id)
);
CREATE TABLE brainhub.book_merge_states (
 workspace_id uuid NOT NULL,merge_id uuid PRIMARY KEY,status text NOT NULL CHECK(status IN ('active','revoked')),
 version integer NOT NULL CHECK(version>0),updated_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,merge_id) REFERENCES brainhub.book_unit_merges(workspace_id,id)
);
CREATE FUNCTION brainhub.own_book_unit(w uuid,b uuid,t uuid,p integer,i integer) RETURNS boolean
LANGUAGE sql STABLE AS $$
 SELECT EXISTS(SELECT 1 FROM brainhub.tasks x JOIN brainhub.book_analysis_nodes n ON n.task_id=x.id AND n.workspace_id=x.workspace_id
 WHERE x.workspace_id=w AND x.book_id=b AND x.id=t AND x.created_by=brainhub.actor_id()
 AND x.status='succeeded' AND x.payload->>'purpose'='knowledge-extraction'
 AND n.level=0 AND n.position=p AND i>=0 AND i<jsonb_array_length(coalesce(n.metadata->'units','[]'::jsonb)))
$$;
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['book_unit_reviews','book_unit_merges','book_merge_states','book_unit_review_events'] LOOP
  EXECUTE format('ALTER TABLE brainhub.%I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('ALTER TABLE brainhub.%I FORCE ROW LEVEL SECURITY',t);
  EXECUTE format('CREATE POLICY owner_internal ON brainhub.%I TO brainhub_owner USING(true) WITH CHECK(true)',t);
 END LOOP;
END $$;
CREATE POLICY own_reviews ON brainhub.book_unit_reviews TO brainhub_app
 USING(user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id))
 WITH CHECK(user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id)
 AND brainhub.own_book_unit(workspace_id,book_id,task_id,position,unit_index));
CREATE POLICY own_merges ON brainhub.book_unit_merges TO brainhub_app
 USING(user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id))
 WITH CHECK(user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id)
 AND EXISTS(SELECT 1 FROM brainhub.parsed_documents d WHERE d.id=document_id AND d.workspace_id=book_unit_merges.workspace_id AND d.book_id=book_unit_merges.book_id)
 AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(sources) s WHERE NOT brainhub.own_book_unit(workspace_id,book_id,(s->>'task_id')::uuid,(s->>'position')::int,(s->>'unit_index')::int)));
CREATE POLICY own_review_events ON brainhub.book_unit_review_events TO brainhub_app
 USING(user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id))
 WITH CHECK(user_id=brainhub.actor_id() AND brainhub.can_access_workspace(workspace_id)
 AND brainhub.own_book_unit(workspace_id,book_id,task_id,position,unit_index));
CREATE POLICY own_states ON brainhub.book_merge_states TO brainhub_app
 USING(EXISTS(SELECT 1 FROM brainhub.book_unit_merges m WHERE m.id=merge_id AND m.workspace_id=book_merge_states.workspace_id))
 WITH CHECK(EXISTS(SELECT 1 FROM brainhub.book_unit_merges m WHERE m.id=merge_id AND m.workspace_id=book_merge_states.workspace_id));
GRANT SELECT,INSERT,UPDATE ON brainhub.book_unit_reviews,brainhub.book_merge_states TO brainhub_app;
GRANT SELECT,INSERT ON brainhub.book_unit_merges TO brainhub_app;
GRANT SELECT,INSERT ON brainhub.book_unit_review_events TO brainhub_app;
REVOKE ALL ON FUNCTION brainhub.own_book_unit(uuid,uuid,uuid,integer,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION brainhub.own_book_unit(uuid,uuid,uuid,integer,integer) TO brainhub_app;
CREATE TRIGGER immutable_book_merge BEFORE UPDATE OR DELETE ON brainhub.book_unit_merges FOR EACH ROW EXECUTE FUNCTION brainhub.reject_revision_mutation();
CREATE TRIGGER immutable_unit_review_event BEFORE UPDATE OR DELETE ON brainhub.book_unit_review_events FOR EACH ROW EXECUTE FUNCTION brainhub.reject_revision_mutation();
