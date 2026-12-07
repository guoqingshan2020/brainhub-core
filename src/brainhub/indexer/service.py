"""Rebuildable SQLite/FTS5 index. Markdown remains authoritative."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from brainhub.vault.store import BrainHubError, Vault, body_of, check_schema, digest, inside
from brainhub.vault.validation import validate_vault

INDEX_VERSION = "1"


def index_path(vault: Vault, data: Path) -> Path:
    from brainhub.capture.service import data_root

    root = data_root(vault, data)
    return inside(root, root / "index.sqlite3")


@contextmanager
def database(vault: Vault, data: Path, *, create=False):
    file = index_path(vault, data)
    if not file.exists() and not create:
        raise BrainHubError("Index not found; run index-sync first")
    file.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(file)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=5000")
        if create:
            db.execute(
                "CREATE TABLE IF NOT EXISTS index_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, file_hash TEXT NOT NULL, card_id TEXT UNIQUE NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS knowledge_cards (id TEXT PRIMARY KEY, path TEXT NOT NULL, title TEXT NOT NULL, type TEXT NOT NULL, status TEXT NOT NULL, knowledge_origin TEXT NOT NULL, topics_json TEXT NOT NULL, tags_json TEXT NOT NULL, trigger_text TEXT NOT NULL, body TEXT NOT NULL, file_hash TEXT NOT NULL)"
            )
            try:
                db.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS cards_fts USING fts5(id UNINDEXED, title, body, tokenize='trigram')"
                )
            except sqlite3.OperationalError:
                raise BrainHubError("SQLite FTS5 with trigram tokenizer is required") from None
        identity = dict(db.execute("SELECT key, value FROM index_meta"))
        if identity and (
            identity.get("vault") != str(vault.root) or identity.get("version") != INDEX_VERSION
        ):
            raise BrainHubError(
                "Index belongs to a different Vault/version; use a separate data directory"
            )
        if not identity and create:
            db.executemany(
                "INSERT INTO index_meta VALUES (?, ?)",
                [("vault", str(vault.root)), ("version", INDEX_VERSION)],
            )
            db.commit()
        yield db
    finally:
        db.close()


def sync_index(vault: Vault, data: Path, *, rebuild=False) -> dict:
    with vault.lock():
        report = validate_vault(vault.root)
        if report.errors:
            raise BrainHubError("Vault validation failed; previous index retained")
        current = {}
        for file, meta in vault.assets():
            if not file.is_relative_to(vault.path("03_Knowledge")):
                continue
            check_schema("knowledge", meta)
            if meta["id"] in current:
                raise BrainHubError("Duplicate card ID; previous index retained")
            current[meta["id"]] = (file, meta, digest(file.read_bytes()))
        with database(vault, data, create=True) as db:
            old = {
                row["id"]: row
                for row in db.execute("SELECT id,path,file_hash FROM knowledge_cards")
            }
            updated = removed = skipped = 0
            with db:
                if rebuild:
                    db.execute("DELETE FROM files")
                    db.execute("DELETE FROM knowledge_cards")
                    db.execute("DELETE FROM cards_fts")
                    old = {}
                # files are rebuilt as a small path map to handle two-card path swaps safely.
                db.execute("DELETE FROM files")
                for key in old.keys() - current.keys():
                    db.execute("DELETE FROM cards_fts WHERE id=?", (key,))
                    db.execute("DELETE FROM knowledge_cards WHERE id=?", (key,))
                    removed += 1
                for key, (file, meta, file_hash) in current.items():
                    relative = file.relative_to(vault.root).as_posix()
                    db.execute("INSERT INTO files VALUES (?, ?, ?)", (relative, file_hash, key))
                    if (
                        key in old
                        and old[key]["file_hash"] == file_hash
                        and old[key]["path"] == relative
                    ):
                        skipped += 1
                        continue
                    body = body_of(file)
                    values = (
                        key,
                        relative,
                        meta["title"],
                        meta["type"],
                        meta["status"],
                        meta["knowledge_origin"],
                        json.dumps(meta["topics"], ensure_ascii=False),
                        json.dumps(meta.get("tags", []), ensure_ascii=False),
                        meta.get("trigger", ""),
                        body,
                        file_hash,
                    )
                    db.execute(
                        "INSERT OR REPLACE INTO knowledge_cards VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        values,
                    )
                    db.execute("DELETE FROM cards_fts WHERE id=?", (key,))
                    if meta["status"] == "published":
                        db.execute(
                            "INSERT INTO cards_fts VALUES (?, ?, ?)",
                            (key, meta["title"], meta.get("trigger", "") + "\n" + body),
                        )
                    updated += 1
        vault.audit("index_rebuild" if rebuild else "index_sync", "", "", "")
    return dict(updated=updated, removed=removed, skipped=skipped, total=len(current))
