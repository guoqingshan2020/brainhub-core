"""Offline published-only search; stale/removed/unreadable assets are never returned."""

from pathlib import Path

from brainhub.indexer.service import database
from brainhub.vault.store import BrainHubError, Vault, body_of, check_schema, digest
from brainhub.vault.validation import read_metadata, validate_vault


def search(vault: Vault, data: Path, query: str, limit=5) -> dict:
    terms = query.split()
    if not terms or len(query) > 256 or not 1 <= limit <= 50:
        raise BrainHubError("Search requires 1-256 characters and limit 1-50")
    # Reject duplicate IDs/invalid metadata rather than return ambiguous evidence.
    if validate_vault(vault.root).errors:
        raise BrainHubError("Vault validation failed; search refused")
    matches = []
    stale = 0
    with database(vault, data) as db:
        if all(len(term) >= 3 for term in terms):
            expression = " AND ".join('"' + term.replace('"', '""') + '"' for term in terms)
            rows = db.execute(
                "SELECT k.* FROM cards_fts JOIN knowledge_cards k ON k.id=cards_fts.id WHERE cards_fts MATCH ? AND k.status='published' ORDER BY bm25(cards_fts)",
                (expression,),
            )
        else:
            # Trigram cannot recall <3-character terms; parameterized substring fallback.
            clauses = " AND ".join(
                "instr(lower(title || char(10) || trigger_text || char(10) || body), lower(?)) > 0"
                for _ in terms
            )
            rows = db.execute(
                "SELECT * FROM knowledge_cards WHERE status='published' AND "
                + clauses
                + " ORDER BY id",
                terms,
            )
        for row in rows:
            file = vault.path(row["path"])
            if not file.is_file() or digest(file.read_bytes()) != row["file_hash"]:
                stale += 1
                continue
            meta = read_metadata(file)
            check_schema("knowledge", meta)
            if meta["status"] != "published" or meta["id"] != row["id"]:
                stale += 1
                continue
            matches.append(
                dict(
                    id=meta["id"],
                    title=meta["title"],
                    type=meta["type"],
                    status="published",
                    path=row["path"],
                    source_ids=meta.get("source_ids", []),
                    source_locator=meta.get("source_locator", {}),
                )
            )
            if len(matches) == limit:
                break
    return dict(
        matched_cards=matches,
        knowledge_scope="published",
        warnings=["Stale entries skipped; run index-sync"] if stale else [],
    )


def get_card(vault: Vault, key: str) -> dict:
    file, meta = vault.find(key)
    check_schema("knowledge", meta)
    if meta["status"] != "published" or not file.is_relative_to(vault.path("03_Knowledge")):
        raise BrainHubError("Only published knowledge cards are available")
    return dict(metadata=meta, body=body_of(file))
