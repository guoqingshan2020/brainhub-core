"""Private card revisions, human evidence checks and published-only PostgreSQL search."""

from __future__ import annotations

import hashlib
import json
from uuid import uuid4

from psycopg.types.json import Jsonb

from brainhub.platform.db import transaction
from brainhub.platform.errors import PlatformError, not_found
from brainhub.platform.resource_service import ResourceService


class KnowledgeService(ResourceService):
    def _write(self, session, wid, key, action, inputs, operation):
        if not key or len(key) > 128:
            raise PlatformError(400, "IDEMPOTENCY_REQUIRED", "Idempotency-Key required")
        fingerprint = hashlib.sha256(
            json.dumps([action, inputs], sort_keys=True, default=str).encode()
        ).hexdigest()
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            # Serialize writes and replay authorization with workspace revocation.
            c.execute(
                "SELECT brainhub.lock_accessible_workspace(%s) AS id", (wid,)
            ).fetchone()
            previous = c.execute(
                "SELECT request_hash,response_json FROM brainhub.idempotency_keys WHERE actor_id=%s AND workspace_id=%s AND key=%s",
                (actor, wid, key),
            ).fetchone()
            if previous:
                if previous["request_hash"] != fingerprint:
                    raise PlatformError(409, "IDEMPOTENCY_CONFLICT", "Key already used")
                return previous["response_json"]
            result = operation(c, actor)
            c.execute(
                "INSERT INTO brainhub.domain_events(id,workspace_id,actor_id,action,resource_id,resource_version) VALUES(%s,%s,%s,%s,%s,%s)",
                (uuid4(), wid, actor, action, result["id"], result["version"]),
            )
            c.execute(
                "INSERT INTO brainhub.idempotency_keys(actor_id,workspace_id,key,request_hash,response_json) VALUES(%s,%s,%s,%s,%s)",
                (actor, wid, key, fingerprint, Jsonb(json.loads(json.dumps(result, default=str)))),
            )
            return result

    @staticmethod
    def _card(c, actor, wid, cid, version=None):
        row = c.execute(
            "SELECT * FROM brainhub.cards WHERE workspace_id=%s AND id=%s AND owner_user_id=%s FOR UPDATE",
            (wid, cid, actor),
        ).fetchone()
        if not row:
            raise not_found()
        if version is not None and version != row["version"]:
            raise PlatformError(409, "VERSION_CONFLICT", "Reload the current version")
        return row

    def create_card(self, session, wid, rid, key):
        def operation(c, actor):
            r = c.execute(
                "SELECT id,book_id FROM brainhub.knowledge_revisions WHERE id=%s AND workspace_id=%s AND created_by=%s",
                (rid, wid, actor),
            ).fetchone()
            if not r:
                raise not_found()
            row = c.execute(
                "INSERT INTO brainhub.cards(id,workspace_id,owner_user_id,book_id,current_revision_id) VALUES(%s,%s,%s,%s,%s) RETURNING *",
                (uuid4(), wid, actor, r["book_id"], rid),
            ).fetchone()
            return dict(row)

        return self._write(session, wid, key, "card.created", {"revision_id": rid}, operation)

    def edit_card(self, session, wid, cid, title, body, version, key):
        def operation(c, actor):
            card = self._card(c, actor, wid, cid, version)
            if card["status"] != "active":
                raise PlatformError(409, "CARD_ARCHIVED", "Card is archived")
            rid = uuid4()
            c.execute(
                "INSERT INTO brainhub.knowledge_revisions(id,workspace_id,book_id,title,body,status,created_by,version,predecessor_id) VALUES(%s,%s,%s,%s,%s,'review',%s,%s,%s)",
                (
                    rid,
                    wid,
                    card["book_id"],
                    title,
                    body,
                    actor,
                    version + 1,
                    card["current_revision_id"],
                ),
            )
            c.execute(
                "INSERT INTO brainhub.revision_evidence(id,workspace_id,revision_id,chunk_id,quote,content_sha256) SELECT gen_random_uuid(),workspace_id,%s,chunk_id,quote,content_sha256 FROM brainhub.revision_evidence WHERE revision_id=%s AND workspace_id=%s",
                (rid, card["current_revision_id"], wid),
            )
            self._copy_relations(c, wid, card["current_revision_id"], rid)
            return dict(
                c.execute(
                    "UPDATE brainhub.cards SET current_revision_id=%s,verified_version=NULL,version=version+1,updated_at=now() WHERE id=%s RETURNING *",
                    (rid, cid),
                ).fetchone()
            )

        return self._write(
            session,
            wid,
            key,
            "card.edited",
            {"id": cid, "title": title, "body": body, "version": version},
            operation,
        )

    def card_action(self, session, wid, cid, action, version, key):
        if action not in {"verify", "publish", "archive"}:
            raise PlatformError(422, "INVALID_ACTION", "Invalid action")

        def operation(c, actor):
            card = self._card(c, actor, wid, cid, version)
            if card["status"] != "active":
                raise PlatformError(409, "CARD_ARCHIVED", "Card is archived")
            if action == "verify":
                evidence = c.execute(
                    "SELECT e.quote,e.content_sha256,ch.content FROM brainhub.revision_evidence e JOIN brainhub.parsed_chunks ch ON ch.id=e.chunk_id AND ch.workspace_id=e.workspace_id WHERE e.revision_id=%s AND e.workspace_id=%s",
                    (card["current_revision_id"], wid),
                ).fetchall()
                if not evidence or any(
                    e["quote"] not in e["content"]
                    or hashlib.sha256(e["quote"].encode()).hexdigest() != e["content_sha256"]
                    for e in evidence
                ):
                    raise PlatformError(
                        409, "EVIDENCE_INVALID", "Source evidence cannot be verified"
                    )
                # Human confirmation applies only to this exact version. Publication increments version.
                query = "UPDATE brainhub.cards SET verified_version=version,updated_at=now() WHERE id=%s RETURNING *"
            elif action == "publish":
                if card["verified_version"] != version:
                    raise PlatformError(
                        409, "VERIFICATION_REQUIRED", "Confirm evidence for the current version"
                    )
                query = "UPDATE brainhub.cards SET published_revision_id=current_revision_id,version=version+1,verified_version=NULL,updated_at=now() WHERE id=%s RETURNING *"
            else:
                query = "UPDATE brainhub.cards SET status='archived',published_revision_id=NULL,version=version+1,verified_version=NULL,updated_at=now() WHERE id=%s RETURNING *"
            return dict(c.execute(query, (cid,)).fetchone())

        return self._write(
            session, wid, key, "card." + action, {"id": cid, "version": version}, operation
        )

    def cards(self, session, wid):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            rows = c.execute(
                "SELECT ca.id,ca.book_id,ca.version,ca.status,ca.current_revision_id,ca.published_revision_id,ca.verified_version,ca.updated_at,r.title,r.body FROM brainhub.cards ca JOIN brainhub.knowledge_revisions r ON r.id=ca.current_revision_id AND r.workspace_id=ca.workspace_id WHERE ca.workspace_id=%s AND ca.owner_user_id=%s ORDER BY ca.created_at DESC LIMIT 100",
                (wid, actor),
            ).fetchall()
            for row in rows:
                row["evidence"] = c.execute(
                    "SELECT e.quote,ch.locator FROM brainhub.revision_evidence e JOIN brainhub.parsed_chunks ch ON ch.id=e.chunk_id AND ch.workspace_id=e.workspace_id WHERE e.workspace_id=%s AND e.revision_id=%s",
                    (wid, row["current_revision_id"]),
                ).fetchall()
            return {"items": rows, "next_cursor": None}

    def get_card(self, session, wid, cid):
        """Read one owned card, never a bounded list lookup or an admin bypass."""
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            row = c.execute(
                "SELECT ca.id,ca.book_id,ca.version,ca.status,ca.current_revision_id,ca.published_revision_id,ca.verified_version,ca.updated_at,r.title,r.body FROM brainhub.cards ca JOIN brainhub.knowledge_revisions r ON r.id=ca.current_revision_id AND r.workspace_id=ca.workspace_id WHERE ca.workspace_id=%s AND ca.owner_user_id=%s AND ca.id=%s",
                (wid, actor, cid),
            ).fetchone()
            if not row:
                raise not_found()
            row["evidence"] = c.execute(
                "SELECT e.quote,ch.locator FROM brainhub.revision_evidence e JOIN brainhub.parsed_chunks ch ON ch.id=e.chunk_id AND ch.workspace_id=e.workspace_id WHERE e.workspace_id=%s AND e.revision_id=%s",
                (wid, row["current_revision_id"]),
            ).fetchall()
            return row

    def search(self, session, wid, query):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            rows = c.execute(
                "SELECT ca.id,r.id AS revision_id,r.title,r.body FROM brainhub.cards ca JOIN brainhub.knowledge_revisions r ON r.id=ca.published_revision_id AND r.workspace_id=ca.workspace_id WHERE ca.workspace_id=%s AND ca.owner_user_id=%s AND ca.status='active' AND (r.search_vector @@ plainto_tsquery('simple',%s) OR position(lower(%s) in lower(r.title || ' ' || r.body))>0) ORDER BY ca.updated_at DESC LIMIT 50",
                (wid, actor, query, query),
            ).fetchall()
            return {"items": rows, "next_cursor": None, "scope": "published"}

    def export_revision(self, session, wid, cid):
        # Synchronous response: authorize immediately before generating bytes. No public URL.
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            card = self._card(c, actor, wid, cid)
            if card["status"] != "active" or not card["published_revision_id"]:
                raise PlatformError(
                    409, "PUBLISHED_REQUIRED", "Only published revisions are exported"
                )
            revision = c.execute(
                "SELECT title,body FROM brainhub.knowledge_revisions WHERE workspace_id=%s AND id=%s",
                (wid, card["published_revision_id"]),
            ).fetchone()
            text = "# " + revision["title"] + "\n\n" + revision["body"] + "\n"
            digest = hashlib.sha256(text.encode()).hexdigest()
            return {
                "revision_id": str(card["published_revision_id"]),
                "markdown": text,
                "manifest": {
                    "format": "brainhub-export-v1",
                    "sha256": digest,
                    "revision_id": str(card["published_revision_id"]),
                },
            }

    def import_preview(self, session, wid, bid, text):
        # The whole document is untrusted body text. No YAML can set ACL/publication.
        self.get_book(session, wid, bid)
        if not text.strip() or len(text) > 10000 or "\x00" in text:
            raise PlatformError(422, "INVALID_IMPORT", "Markdown must be 1..10000 characters")
        return {
            "sha256": hashlib.sha256(text.encode()).hexdigest(),
            "characters": len(text),
            "target_status": "review",
            "operation": "create_new_card",
            "warnings": [
                "Evidence must be attached and manually verified before publication",
                "Front matter is body text, never permissions or publication state",
            ],
        }

    def import_markdown(self, session, wid, bid, title, text, expected_hash, key):
        preview = self.import_preview(session, wid, bid, text)
        if preview["sha256"] != expected_hash:
            raise PlatformError(409, "IMPORT_CHANGED", "Preview hash does not match")

        def operation(c, actor):
            if not c.execute(
                "SELECT id FROM brainhub.books WHERE id=%s AND workspace_id=%s AND status='active'",
                (bid, wid),
            ).fetchone():
                raise not_found()
            rid, cid = uuid4(), uuid4()
            c.execute(
                "INSERT INTO brainhub.knowledge_revisions(id,workspace_id,book_id,title,body,status,created_by) VALUES(%s,%s,%s,%s,%s,'review',%s)",
                (rid, wid, bid, title, text, actor),
            )
            return dict(
                c.execute(
                    "INSERT INTO brainhub.cards(id,workspace_id,owner_user_id,book_id,current_revision_id) VALUES(%s,%s,%s,%s,%s) RETURNING *",
                    (cid, wid, actor, bid, rid),
                ).fetchone()
            )

        return self._write(
            session,
            wid,
            key,
            "markdown.imported",
            {"book_id": bid, "title": title, "hash": expected_hash},
            operation,
        )

    def attach_evidence(self, session, wid, cid, chunk_id, quote, version, key):
        def operation(c, actor):
            card = self._card(c, actor, wid, cid, version)
            if card["status"] != "active":
                raise PlatformError(409, "CARD_ARCHIVED", "Card is archived")
            if card["status"] != "active":
                raise PlatformError(409, "CARD_ARCHIVED", "Card is archived")
            chunk = c.execute(
                "SELECT ch.content FROM brainhub.parsed_chunks ch JOIN brainhub.parsed_documents d ON d.id=ch.document_id AND d.workspace_id=ch.workspace_id WHERE ch.id=%s AND ch.workspace_id=%s AND d.book_id=%s",
                (chunk_id, wid, card["book_id"]),
            ).fetchone()
            if not chunk or not quote or quote not in chunk["content"]:
                raise PlatformError(
                    422, "INVALID_QUOTE", "Quote must be present in the selected source chunk"
                )
            # Evidence is a revision snapshot: attach by creating another immutable revision.
            rid = uuid4()
            c.execute(
                "INSERT INTO brainhub.knowledge_revisions(id,workspace_id,book_id,title,body,status,created_by,version,predecessor_id) SELECT %s,workspace_id,book_id,title,body,'review',created_by,%s,id FROM brainhub.knowledge_revisions WHERE workspace_id=%s AND id=%s",
                (rid, version + 1, wid, card["current_revision_id"]),
            )
            c.execute(
                "INSERT INTO brainhub.revision_evidence(id,workspace_id,revision_id,chunk_id,quote,content_sha256) SELECT gen_random_uuid(),workspace_id,%s,chunk_id,quote,content_sha256 FROM brainhub.revision_evidence WHERE workspace_id=%s AND revision_id=%s AND chunk_id<>%s",
                (rid, wid, card["current_revision_id"], chunk_id),
            )
            c.execute(
                "INSERT INTO brainhub.revision_evidence(id,workspace_id,revision_id,chunk_id,quote,content_sha256) VALUES(%s,%s,%s,%s,%s,%s)",
                (uuid4(), wid, rid, chunk_id, quote, hashlib.sha256(quote.encode()).hexdigest()),
            )
            self._copy_relations(c, wid, card["current_revision_id"], rid)
            return dict(
                c.execute(
                    "UPDATE brainhub.cards SET current_revision_id=%s,version=version+1,verified_version=NULL,updated_at=now() WHERE id=%s RETURNING *",
                    (rid, cid),
                ).fetchone()
            )

        return self._write(
            session,
            wid,
            key,
            "card.evidence_attached",
            {"id": cid, "chunk_id": chunk_id, "quote": quote, "version": version},
            operation,
        )

    def card_history(self, session, wid, cid):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            card = self._card(c, actor, wid, cid)
            rows = c.execute(
                "WITH RECURSIVE chain AS (SELECT id,predecessor_id,title,body,version,created_at FROM brainhub.knowledge_revisions WHERE workspace_id=%s AND id=%s UNION ALL SELECT r.id,r.predecessor_id,r.title,r.body,r.version,r.created_at FROM brainhub.knowledge_revisions r JOIN chain ch ON r.id=ch.predecessor_id WHERE r.workspace_id=%s) SELECT * FROM chain LIMIT 100",
                (wid, card["current_revision_id"], wid),
            ).fetchall()
            return {"items": rows, "next_cursor": None}

    def restore_card(self, session, wid, cid, target, version, key):
        def operation(c, actor):
            card = self._card(c, actor, wid, cid, version)
            if card["status"] != "active":
                raise PlatformError(409, "CARD_ARCHIVED", "Card is archived")
            allowed = c.execute(
                "WITH RECURSIVE chain AS (SELECT id,predecessor_id FROM brainhub.knowledge_revisions WHERE workspace_id=%s AND id=%s UNION ALL SELECT r.id,r.predecessor_id FROM brainhub.knowledge_revisions r JOIN chain ch ON ch.predecessor_id=r.id WHERE r.workspace_id=%s) SELECT id FROM chain WHERE id=%s",
                (wid, card["current_revision_id"], wid, target),
            ).fetchone()
            if not allowed:
                raise not_found()
            rid = uuid4()
            c.execute(
                "INSERT INTO brainhub.knowledge_revisions(id,workspace_id,book_id,title,body,status,created_by,version,predecessor_id) SELECT %s,workspace_id,book_id,title,body,'review',created_by,%s,%s FROM brainhub.knowledge_revisions WHERE workspace_id=%s AND id=%s",
                (rid, version + 1, card["current_revision_id"], wid, target),
            )
            c.execute(
                "INSERT INTO brainhub.revision_evidence(id,workspace_id,revision_id,chunk_id,quote,content_sha256) SELECT gen_random_uuid(),workspace_id,%s,chunk_id,quote,content_sha256 FROM brainhub.revision_evidence WHERE workspace_id=%s AND revision_id=%s",
                (rid, wid, target),
            )
            self._copy_relations(c, wid, target, rid)
            return dict(
                c.execute(
                    "UPDATE brainhub.cards SET current_revision_id=%s,version=version+1,verified_version=NULL,updated_at=now() WHERE id=%s RETURNING *",
                    (rid, cid),
                ).fetchone()
            )

        return self._write(
            session,
            wid,
            key,
            "card.restored",
            {"id": cid, "target": target, "version": version},
            operation,
        )

    def source_chunks(self, session, wid, bid):
        self.get_book(session, wid, bid)
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            rows = c.execute(
                "SELECT ch.id,ch.content,ch.locator FROM brainhub.parsed_chunks ch JOIN brainhub.parsed_documents d ON d.id=ch.document_id AND d.workspace_id=ch.workspace_id WHERE d.workspace_id=%s AND d.book_id=%s ORDER BY d.created_at DESC,ch.ordinal LIMIT 100",
                (wid, bid),
            ).fetchall()
            return {"items": rows, "next_cursor": None}

    @staticmethod
    def _copy_relations(c, wid, original, revision):
        c.execute(
            "INSERT INTO brainhub.revision_relations(workspace_id,revision_id,target_revision_id,kind) SELECT workspace_id,%s,target_revision_id,kind FROM brainhub.revision_relations WHERE workspace_id=%s AND revision_id=%s",
            (revision, wid, original),
        )

    def relations(self, session, wid, cid):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            card = self._card(c, actor, wid, cid)
            rows = c.execute(
                "SELECT rel.target_revision_id,rel.kind,r.title FROM brainhub.revision_relations rel JOIN brainhub.knowledge_revisions r ON r.workspace_id=rel.workspace_id AND r.id=rel.target_revision_id WHERE rel.workspace_id=%s AND rel.revision_id=%s ORDER BY rel.target_revision_id,rel.kind",
                (wid, card["current_revision_id"]),
            ).fetchall()
            return {"items": rows, "revision_id": card["current_revision_id"]}

    def attach_relation(self, session, wid, cid, target_id, kind, version, key):
        if kind not in {"supports", "contradicts", "extends", "related"} or cid == target_id:
            raise PlatformError(
                422, "INVALID_RELATION", "Choose another card and a supported relation"
            )

        def operation(c, actor):
            card = self._card(c, actor, wid, cid, version)
            target = self._card(c, actor, wid, target_id)
            if (
                card["status"] != "active"
                or target["status"] != "active"
                or not target["published_revision_id"]
            ):
                raise PlatformError(
                    409, "PUBLISHED_TARGET_REQUIRED", "Active card and published target required"
                )
            rid = uuid4()
            c.execute(
                "INSERT INTO brainhub.knowledge_revisions(id,workspace_id,book_id,title,body,status,created_by,version,predecessor_id) SELECT %s,workspace_id,book_id,title,body,'review',created_by,%s,id FROM brainhub.knowledge_revisions WHERE workspace_id=%s AND id=%s",
                (rid, version + 1, wid, card["current_revision_id"]),
            )
            c.execute(
                "INSERT INTO brainhub.revision_evidence(id,workspace_id,revision_id,chunk_id,quote,content_sha256) SELECT gen_random_uuid(),workspace_id,%s,chunk_id,quote,content_sha256 FROM brainhub.revision_evidence WHERE workspace_id=%s AND revision_id=%s",
                (rid, wid, card["current_revision_id"]),
            )
            self._copy_relations(c, wid, card["current_revision_id"], rid)
            c.execute(
                "INSERT INTO brainhub.revision_relations(workspace_id,revision_id,target_revision_id,kind) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (wid, rid, target["published_revision_id"], kind),
            )
            return dict(
                c.execute(
                    "UPDATE brainhub.cards SET current_revision_id=%s,version=version+1,verified_version=NULL,updated_at=now() WHERE id=%s RETURNING *",
                    (rid, cid),
                ).fetchone()
            )

        return self._write(
            session,
            wid,
            key,
            "card.relation_attached",
            {"id": cid, "target": target_id, "kind": kind, "version": version},
            operation,
        )

    def index_embeddings(self, session, wid):
        from brainhub.platform.embedding import configured_embedding
        from brainhub.worker.processing import ProcessingError

        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
        try:
            model = configured_embedding()
            model_name = model.model
            fingerprint = model.ensure_local()
        except (ValueError, ProcessingError):
            raise PlatformError(
                503, "EMBEDDING_UNAVAILABLE", "Approved local embedding model unavailable"
            ) from None
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            rows = c.execute(
                "SELECT r.id,r.title,r.body FROM brainhub.cards ca JOIN brainhub.knowledge_revisions r ON r.workspace_id=ca.workspace_id AND r.id=ca.published_revision_id WHERE ca.workspace_id=%s AND ca.owner_user_id=%s AND ca.status='active' AND NOT EXISTS(SELECT 1 FROM brainhub.embedding_index e WHERE e.revision_id=r.id AND e.model=%s AND e.model_fingerprint=%s) ORDER BY ca.id LIMIT 20",
                (wid, actor, model_name, fingerprint),
            ).fetchall()
        if not rows:
            return {"indexed": 0, "scope": "published"}
        try:
            texts = [r["title"] + "\n" + r["body"] for r in rows]
            vectors = model.embed(texts)
            if model.fingerprint != fingerprint:
                raise ProcessingError("EMBEDDING_MODEL_CHANGED")
        except (ValueError, ProcessingError):
            raise PlatformError(
                503, "EMBEDDING_UNAVAILABLE", "Approved local embedding model unavailable"
            ) from None
        indexed = 0
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            for row, text, vector in zip(rows, texts, vectors):
                # Revalidate publication and ACL after computation; index is never authoritative.
                active = c.execute(
                    "SELECT id FROM brainhub.cards WHERE workspace_id=%s AND owner_user_id=%s AND published_revision_id=%s AND status='active' FOR UPDATE",
                    (wid, actor, row["id"]),
                ).fetchone()
                if not active:
                    continue
                c.execute(
                    "INSERT INTO brainhub.embedding_index(workspace_id,revision_id,model,model_fingerprint,content_sha256,embedding) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(revision_id,model) DO UPDATE SET embedding=excluded.embedding,model_fingerprint=excluded.model_fingerprint,content_sha256=excluded.content_sha256,created_at=now()",
                    (
                        wid,
                        row["id"],
                        model.model,
                        fingerprint,
                        hashlib.sha256(text.encode()).hexdigest(),
                        vector,
                    ),
                )
                indexed += 1
        return {"indexed": indexed, "model": model.model, "scope": "published", "batch_limit": 20}

    def vector_search(self, session, wid, query):
        from brainhub.platform.embedding import configured_embedding
        from brainhub.worker.processing import ProcessingError

        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
        try:
            model = configured_embedding()
            encode_query = getattr(model, "embed_queries", model.embed)
            vector = encode_query([query])[0]
        except (ValueError, ProcessingError):
            raise PlatformError(
                503, "EMBEDDING_UNAVAILABLE", "Approved local embedding model unavailable"
            ) from None
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            rows = c.execute(
                """SELECT ca.id,r.id AS revision_id,r.title,r.body,
                (SELECT sum(a.x*b.x)/nullif(sqrt(sum(a.x*a.x)*sum(b.x*b.x)),0)
                 FROM unnest(e.embedding) WITH ORDINALITY a(x,i)
                 JOIN unnest(%s::double precision[]) WITH ORDINALITY b(x,i) USING(i)) AS score
                FROM brainhub.cards ca JOIN brainhub.knowledge_revisions r ON r.id=ca.published_revision_id AND r.workspace_id=ca.workspace_id
                JOIN brainhub.embedding_index e ON e.revision_id=r.id AND e.workspace_id=r.workspace_id
                WHERE ca.workspace_id=%s AND ca.owner_user_id=%s AND ca.status='active' AND e.model=%s AND e.model_fingerprint=%s AND cardinality(e.embedding)=%s
                ORDER BY score DESC NULLS LAST,ca.id LIMIT 50""",
                (vector, wid, actor, model.model, model.fingerprint, len(vector)),
            ).fetchall()
            return {
                "items": rows,
                "scope": "published",
                "model": model.model,
                "ranking": "exact-cosine",
            }

    def archive_jobs(self, session, wid):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            rows = c.execute(
                "SELECT id,card_id,revision_id,resource_version,status,attempt,error_code,bundle_sha256,created_at,finished_at FROM brainhub.archive_jobs WHERE workspace_id=%s ORDER BY created_at DESC,id LIMIT 100",
                (wid,),
            ).fetchall()
            return {"items": rows, "next_cursor": None}
