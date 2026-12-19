"""Frozen sharing snapshots; reviewers never load private cards or sources."""

from __future__ import annotations

import hashlib
import json
from uuid import uuid4
from datetime import datetime, timezone

from psycopg.types.json import Jsonb

from brainhub.platform.db import transaction
from brainhub.platform.errors import PlatformError, not_found
from brainhub.platform.knowledge_service import KnowledgeService
from brainhub.platform.service import PlatformService


def snapshot_hash(snapshot):
    return hashlib.sha256(
        json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


class SharingService(KnowledgeService):
    def submit(self, session, wid, cid, version, key, previous=None):
        def operation(c, actor):
            card = self._card(c, actor, wid, cid, version)
            if card["status"] != "active" or not card["published_revision_id"]:
                raise PlatformError(
                    409, "PUBLISHED_REQUIRED", "Publish an evidence-checked revision first"
                )
            if (
                previous is None
                and c.execute(
                    "SELECT id FROM brainhub.share_submissions WHERE workspace_id=%s AND card_id=%s AND status IN ('pending','in_review','approved')",
                    (wid, cid),
                ).fetchone()
            ):
                raise PlatformError(
                    409,
                    "ACTIVE_SUBMISSION_EXISTS",
                    "Withdraw or explicitly replace the existing submission",
                )
            if (
                previous is not None
                and c.execute(
                    "SELECT id FROM brainhub.share_submissions WHERE workspace_id=%s AND card_id=%s AND status IN ('pending','in_review')",
                    (wid, cid),
                ).fetchone()
            ):
                raise PlatformError(409, "ACTIVE_SUBMISSION_EXISTS", "A review is already pending")
            rid = card["published_revision_id"]
            revision = c.execute(
                "SELECT title,body FROM brainhub.knowledge_revisions WHERE id=%s AND workspace_id=%s",
                (rid, wid),
            ).fetchone()
            evidence = c.execute(
                "SELECT e.quote,ch.locator FROM brainhub.revision_evidence e JOIN brainhub.parsed_chunks ch ON ch.workspace_id=e.workspace_id AND ch.id=e.chunk_id WHERE e.workspace_id=%s AND e.revision_id=%s",
                (wid, rid),
            ).fetchall()
            snapshot = {
                "title": revision["title"],
                "body": revision["body"],
                "evidence": [dict(e) for e in evidence],
            }
            if previous is not None:
                parent = c.execute(
                    "SELECT id FROM brainhub.share_submissions WHERE id=%s AND workspace_id=%s AND owner_user_id=%s AND card_id=%s AND status IN ('returned','rejected','approved') FOR UPDATE",
                    (previous, wid, actor, cid),
                ).fetchone()
                if not parent:
                    raise not_found()
                if c.execute(
                    "SELECT id FROM brainhub.share_submissions WHERE previous_submission_id=%s AND status IN ('pending','in_review','approved')",
                    (previous,),
                ).fetchone():
                    raise PlatformError(
                        409, "ACTIVE_SUCCESSOR_EXISTS", "A successor already exists"
                    )
            sid = uuid4()
            c.execute(
                "INSERT INTO brainhub.share_submissions(id,workspace_id,owner_user_id,card_id,source_revision_id,snapshot,snapshot_sha256,previous_submission_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
                (sid, wid, actor, cid, rid, Jsonb(snapshot), snapshot_hash(snapshot), previous),
            )
            return {
                "id": str(sid),
                "status": "pending",
                "version": 1,
                "snapshot_sha256": snapshot_hash(snapshot),
            }

        return self._write(
            session,
            wid,
            key,
            "share.submitted",
            {"card_id": cid, "version": version, "previous": previous},
            operation,
        )

    def submissions(self, session, wid, after=None, limit=50):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            rows = c.execute(
                "SELECT id,card_id,snapshot->>'title' AS title,status,version,snapshot_sha256,previous_submission_id,created_at FROM brainhub.share_submissions WHERE workspace_id=%s AND owner_user_id=%s AND (%s::uuid IS NULL OR id>%s) ORDER BY id LIMIT %s",
                (wid, actor, after, after, limit + 1),
            ).fetchall()
            return {
                "items": rows[:limit],
                "next_cursor": str(rows[limit - 1]["id"]) if len(rows) > limit else None,
            }

    def review_queue(self, session, after=None, limit=50):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, roles = PlatformService._actor(c)
            if "reviewer" not in roles:
                raise PlatformError(403, "FORBIDDEN", "Reviewer role required")
            # Return frozen content only. No private workspace, source IDs or object keys.
            rows = c.execute(
                "SELECT id,status,version,claimed_by,claim_expires_at,snapshot,snapshot_sha256,created_at FROM brainhub.share_submissions WHERE status IN ('pending','in_review') AND owner_user_id<>%s AND (%s::uuid IS NULL OR id>%s) ORDER BY id LIMIT %s",
                (actor, after, after, limit + 1),
            ).fetchall()
            return {
                "items": rows[:limit],
                "next_cursor": str(rows[limit - 1]["id"]) if len(rows) > limit else None,
            }

    def decide(self, session, sid, decision, version, note=""):
        if (
            decision not in {"claim", "renew", "release", "approve", "reject", "return"}
            or len(note) > 2000
        ):
            raise PlatformError(422, "INVALID_DECISION", "Unknown decision")
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, roles = PlatformService._actor(c)
            if "reviewer" not in roles:
                raise PlatformError(403, "FORBIDDEN", "Reviewer role required")
            row = c.execute(
                "SELECT * FROM brainhub.share_submissions WHERE id=%s FOR UPDATE", (sid,)
            ).fetchone()
            if not row:
                raise not_found()
            if row["owner_user_id"] == actor:
                raise PlatformError(403, "SELF_REVIEW_FORBIDDEN", "Self-review is prohibited")
            if row["status"] not in {"pending", "in_review"} or row["version"] != version:
                raise PlatformError(409, "VERSION_CONFLICT", "Submission is no longer pending")
            if (
                row["claimed_by"] is not None
                and row["claimed_by"] != actor
                and not (
                    decision == "release"
                    and row["claim_expires_at"]
                    and row["claim_expires_at"] <= datetime.now(timezone.utc)
                )
            ):
                raise PlatformError(409, "REVIEW_OWNED", "Another reviewer owns this review")
            if decision in {"release", "renew"} and row["status"] != "in_review":
                raise PlatformError(409, "REVIEW_STATE_CONFLICT", "Review must be claimed first")
            if decision == "claim" and row["status"] != "pending":
                raise PlatformError(409, "ALREADY_CLAIMED", "Review already claimed")
            if decision in {"return", "reject"} and not note.strip():
                # Compatibility: reject may omit a note; returned content requires actionable feedback.
                if decision == "return":
                    raise PlatformError(422, "REVIEW_NOTE_REQUIRED", "Return requires a reason")
            if snapshot_hash(row["snapshot"]) != row["snapshot_sha256"]:
                raise PlatformError(409, "SNAPSHOT_INVALID", "Frozen snapshot hash mismatch")
            shared_id = None
            if decision == "approve":
                shared_id, rid = uuid4(), uuid4()
                c.execute(
                    "INSERT INTO brainhub.shared_cards(id,submission_id,published_revision_id) VALUES(%s,%s,%s)",
                    (shared_id, sid, rid),
                )
                c.execute(
                    "INSERT INTO brainhub.shared_card_revisions(id,card_id,snapshot,snapshot_sha256) VALUES(%s,%s,%s,%s)",
                    (rid, shared_id, Jsonb(row["snapshot"]), row["snapshot_sha256"]),
                )
            if decision == "approve" and row["previous_submission_id"]:
                ancestors = c.execute(
                    "WITH RECURSIVE chain AS (SELECT id,previous_submission_id,status FROM brainhub.share_submissions WHERE id=%s UNION ALL SELECT s.id,s.previous_submission_id,s.status FROM brainhub.share_submissions s JOIN chain a ON a.previous_submission_id=s.id) SELECT id FROM chain WHERE status='approved'",
                    (row["previous_submission_id"],),
                ).fetchall()
                for old in ancestors:
                    c.execute(
                        "UPDATE brainhub.share_submissions SET status='superseded',version=version+1,updated_at=now() WHERE id=%s AND status='approved'",
                        (old["id"],),
                    )
                    c.execute(
                        "UPDATE brainhub.shared_cards SET status='revoked' WHERE submission_id=%s",
                        (old["id"],),
                    )
                    c.execute(
                        "INSERT INTO brainhub.review_events(id,actor_id,submission_id,action,note) VALUES(%s,%s,%s,'superseded','Replaced by approved successor')",
                        (uuid4(), actor, old["id"]),
                    )
            status = {
                "approve": "approved",
                "reject": "rejected",
                "return": "returned",
                "claim": "in_review",
                "renew": "in_review",
                "release": "pending",
            }[decision]
            c.execute(
                "UPDATE brainhub.share_submissions SET status=%s,reviewed_by=%s,claimed_by=%s,claim_expires_at=CASE WHEN %s THEN NULL ELSE now()+interval '30 minutes' END,version=version+1,updated_at=now() WHERE id=%s",
                (
                    status,
                    actor,
                    None if decision == "release" else actor,
                    decision == "release",
                    sid,
                ),
            )
            c.execute(
                "INSERT INTO brainhub.review_events(id,actor_id,submission_id,action,note) VALUES(%s,%s,%s,%s,%s)",
                (uuid4(), actor, sid, decision, note),
            )
            return {
                "id": sid,
                "status": status,
                "version": version + 1,
                "shared_card_id": shared_id,
            }

    def withdraw(self, session, wid, sid, version, key):
        def operation(c, actor):
            row = c.execute(
                "SELECT * FROM brainhub.share_submissions WHERE id=%s AND workspace_id=%s AND owner_user_id=%s FOR UPDATE",
                (sid, wid, actor),
            ).fetchone()
            if not row:
                raise not_found()
            if row["version"] != version or row["status"] not in {
                "pending",
                "in_review",
                "returned",
                "approved",
            }:
                raise PlatformError(409, "VERSION_CONFLICT", "Submission cannot be withdrawn")
            c.execute(
                "UPDATE brainhub.share_submissions SET status='withdrawn',version=version+1,updated_at=now() WHERE id=%s",
                (sid,),
            )
            c.execute(
                "UPDATE brainhub.shared_cards SET status='revoked' WHERE submission_id=%s", (sid,)
            )
            return {"id": str(sid), "version": version + 1, "status": "withdrawn"}

        return self._write(
            session, wid, key, "share.withdrawn", {"id": sid, "version": version}, operation
        )

    def library(self, session, after=None, limit=50):
        with transaction(self.settings.business_dsn, "app", session) as c:
            _, roles = PlatformService._actor(c)
            if not {"user", "reviewer"} & set(roles):
                raise PlatformError(403, "FORBIDDEN", "Library role required")
            rows = c.execute(
                "SELECT c.id,r.id AS revision_id,r.snapshot,r.snapshot_sha256 FROM brainhub.shared_cards c JOIN brainhub.shared_card_revisions r ON r.id=c.published_revision_id AND r.card_id=c.id WHERE c.status='published' AND (%s::uuid IS NULL OR c.id>%s) ORDER BY c.id LIMIT %s",
                (after, after, limit + 1),
            ).fetchall()
            return {
                "items": rows[:limit],
                "next_cursor": str(rows[limit - 1]["id"]) if len(rows) > limit else None,
            }

    def shared_detail(self, session, shared_id):
        with transaction(self.settings.business_dsn, "app", session) as c:
            _, roles = PlatformService._actor(c)
            if not {"user", "reviewer"} & set(roles):
                raise PlatformError(403, "FORBIDDEN", "Library role required")
            row = c.execute(
                "SELECT c.id,r.id AS revision_id,r.snapshot,r.snapshot_sha256 FROM brainhub.shared_cards c JOIN brainhub.shared_card_revisions r ON r.id=c.published_revision_id AND r.card_id=c.id WHERE c.id=%s AND c.status='published'",
                (shared_id,),
            ).fetchone()
            if not row:
                raise not_found()
            return dict(row)

    def submission_detail(self, session, wid, sid):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            row = c.execute(
                "SELECT id,card_id,source_revision_id,status,version,snapshot,snapshot_sha256,previous_submission_id,created_at FROM brainhub.share_submissions WHERE id=%s AND workspace_id=%s AND owner_user_id=%s",
                (sid, wid, actor),
            ).fetchone()
            if not row:
                raise not_found()
            return dict(row)

    def review_history(self, session, sid):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, roles = PlatformService._actor(c)
            row = c.execute(
                "SELECT id,owner_user_id,workspace_id FROM brainhub.share_submissions WHERE id=%s",
                (sid,),
            ).fetchone()
            if not row or (row["owner_user_id"] != actor and "reviewer" not in roles):
                raise not_found()
            rows = c.execute(
                "SELECT action,note,created_at FROM brainhub.review_events WHERE submission_id=%s ORDER BY created_at,id LIMIT 200",
                (sid,),
            ).fetchall()
            return {"items": rows, "next_cursor": None}
