"""Strict ZIP import: fixed paths, bounded expansion, manifest integrity, review-only apply."""

from __future__ import annotations
import difflib
import hashlib
import io
import json
import stat
import zipfile
from uuid import uuid4

from brainhub.platform.db import transaction
from brainhub.platform.errors import PlatformError
from brainhub.platform.knowledge_service import KnowledgeService

MAX_ZIP = 2 * 1024 * 1024


def unpack_bundle(data):
    try:
        if not 0 < len(data) <= MAX_ZIP:
            raise ValueError("archive size")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) != 2 or {e.filename for e in entries} != {"card.md", "manifest.json"}:
                raise ValueError("fixed paths only")
            for entry in entries:
                if (
                    entry.flag_bits & 1
                    or stat.S_ISLNK(entry.external_attr >> 16)
                    or entry.file_size > 65536
                    or entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
                ):
                    raise ValueError("invalid archive member")

            def bounded_member(name):
                with archive.open(name) as stream:
                    body = stream.read(65537)
                    if len(body) > 65536:
                        raise ValueError("expanded member bound")
                    return body

            markdown = bounded_member("card.md")
            manifest = json.loads(bounded_member("manifest.json"))
        if manifest.get("format") != "brainhub-export-v1" or manifest.get("files") != {
            "card.md": hashlib.sha256(markdown).hexdigest()
        }:
            raise ValueError("manifest mismatch")
        text = markdown.decode("utf-8")
        if "\x00" in text or not text.startswith("# "):
            raise ValueError("invalid markdown")
        title, _, body = text[2:].partition("\n")
        body = body.strip()
        if not 1 <= len(title.strip()) <= 200 or not 1 <= len(body) <= 10000:
            raise ValueError("content bounds")
        return {"title": title.strip(), "body": body, "sha256": hashlib.sha256(data).hexdigest()}
    except Exception:
        raise PlatformError(
            422, "INVALID_IMPORT_BUNDLE", "ZIP paths, bounds, manifest or content invalid"
        ) from None


class BundleImportService(KnowledgeService):
    def preview_bundle(self, session, wid, bid, data, cid=None):
        self.get_book(session, wid, bid)
        incoming = unpack_bundle(data)
        old = ""
        version = None
        if cid is not None:
            with transaction(self.settings.business_dsn, "app", session) as c:
                actor, _ = self._identity(c, session)
                self._ensure_workspace(c, actor, wid)
                card = self._card(c, actor, wid, cid)
                if card["book_id"] != bid or card["status"] != "active":
                    raise PlatformError(
                        409, "IMPORT_TARGET_CONFLICT", "Choose an active card from the target book"
                    )
                revision = c.execute(
                    "SELECT title,body FROM brainhub.knowledge_revisions WHERE id=%s AND workspace_id=%s",
                    (card["current_revision_id"], wid),
                ).fetchone()
                old = "# " + revision["title"] + "\n\n" + revision["body"]
                version = card["version"]
        new = "# " + incoming["title"] + "\n\n" + incoming["body"]
        diff = "\n".join(
            difflib.unified_diff(
                old.splitlines(),
                new.splitlines(),
                fromfile="current",
                tofile="incoming",
                lineterm="",
            )
        )
        preview_id = uuid4()
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            c.execute("SELECT brainhub.lock_accessible_workspace(%s) AS id", (wid,))
            if not c.execute(
                "SELECT id FROM brainhub.books WHERE workspace_id=%s AND id=%s AND status='active'",
                (wid, bid),
            ).fetchone():
                raise PlatformError(409, "IMPORT_TARGET_CONFLICT", "Book is not active")
            if cid is not None:
                self._card(c, actor, wid, cid, version)
            count = c.execute(
                "SELECT count(*) AS n FROM brainhub.import_previews WHERE workspace_id=%s AND expires_at>now() AND consumed_key IS NULL",
                (wid,),
            ).fetchone()["n"]
            if count >= 20:
                raise PlatformError(429, "PREVIEW_QUOTA", "Too many active import previews")
            c.execute(
                "INSERT INTO brainhub.import_previews(id,workspace_id,actor_id,book_id,card_id,target_version,bundle_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s)",
                (preview_id, wid, actor, bid, cid, version, incoming["sha256"]),
            )
        return {
            "preview_id": str(preview_id),
            "sha256": incoming["sha256"],
            "title": incoming["title"],
            "operation": "new_review_revision" if cid else "new_review_card",
            "target_status": "review",
            "expected_version": version,
            "diff": diff[:12000],
            "diff_truncated": len(diff) > 12000,
            "warnings": [
                "No publication, ACL or manifest ownership is imported",
                "Evidence must be reviewed before publication",
            ],
        }

    def apply_bundle(
        self, session, wid, bid, data, preview_hash, key, cid=None, version=None, preview_id=None
    ):
        incoming = unpack_bundle(data)
        if incoming["sha256"] != preview_hash:
            raise PlatformError(409, "IMPORT_CHANGED", "Bundle changed since preview")
        if preview_id is None or (cid is not None and version is None):
            raise PlatformError(
                428, "PRECONDITION_REQUIRED", "Bound preview and target version required"
            )

        def operation(c, actor):
            preview = c.execute(
                "SELECT id,consumed_key FROM brainhub.import_previews WHERE id=%s AND actor_id=%s AND workspace_id=%s AND book_id=%s AND card_id IS NOT DISTINCT FROM %s::uuid AND target_version IS NOT DISTINCT FROM %s::integer AND bundle_sha256=%s AND expires_at>now() FOR UPDATE",
                (preview_id, actor, wid, bid, cid, version, preview_hash),
            ).fetchone()
            if not preview or preview["consumed_key"] is not None:
                raise PlatformError(
                    409,
                    "IMPORT_PREVIEW_CONFLICT",
                    "Preview expired, consumed or does not match target",
                )
            if not c.execute(
                "SELECT id FROM brainhub.books WHERE workspace_id=%s AND id=%s AND status='active'",
                (wid, bid),
            ).fetchone():
                raise PlatformError(409, "IMPORT_TARGET_CONFLICT", "Book is not active")
            rid = uuid4()
            if cid is None:
                new_card = uuid4()
                c.execute(
                    "INSERT INTO brainhub.knowledge_revisions(id,workspace_id,book_id,title,body,status,created_by) VALUES(%s,%s,%s,%s,%s,'review',%s)",
                    (rid, wid, bid, incoming["title"], incoming["body"], actor),
                )
                result = dict(
                    c.execute(
                        "INSERT INTO brainhub.cards(id,workspace_id,owner_user_id,book_id,current_revision_id) VALUES(%s,%s,%s,%s,%s) RETURNING *",
                        (new_card, wid, actor, bid, rid),
                    ).fetchone()
                )
            else:
                card = self._card(c, actor, wid, cid, version)
                if card["book_id"] != bid or card["status"] != "active":
                    raise PlatformError(409, "IMPORT_TARGET_CONFLICT", "Import target changed")
                c.execute(
                    "INSERT INTO brainhub.knowledge_revisions(id,workspace_id,book_id,title,body,status,created_by,version,predecessor_id) VALUES(%s,%s,%s,%s,%s,'review',%s,%s,%s)",
                    (
                        rid,
                        wid,
                        bid,
                        incoming["title"],
                        incoming["body"],
                        actor,
                        version + 1,
                        card["current_revision_id"],
                    ),
                )
                result = dict(
                    c.execute(
                        "UPDATE brainhub.cards SET current_revision_id=%s,verified_version=NULL,version=version+1,updated_at=now() WHERE id=%s RETURNING *",
                        (rid, cid),
                    ).fetchone()
                )
            c.execute(
                "UPDATE brainhub.import_previews SET consumed_key=%s WHERE id=%s", (key, preview_id)
            )
            return result

        return self._write(
            session,
            wid,
            key,
            "zip.imported",
            {
                "id": cid,
                "book": bid,
                "sha256": preview_hash,
                "version": version,
                "preview_id": preview_id,
            },
            operation,
        )
