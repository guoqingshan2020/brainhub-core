"""Explicit local imports. Originals are immutable, outside the Vault Git tree."""

from __future__ import annotations

import json
from pathlib import Path

from brainhub.chunker.service import chunk_document
from brainhub.parsers.service import parse_file
from brainhub.vault.store import (
    BrainHubError,
    Vault,
    atomic_write,
    check_schema,
    digest,
    inside,
    markdown,
    today,
)


def data_root(vault: Vault, data: Path) -> Path:
    root = data.resolve()
    if root.is_relative_to(vault.root):
        raise BrainHubError("Originals/cache directory must be outside the Vault")
    return root


def _payload(data: Path, source_id: str) -> Path:
    # source_id is validated by Vault.find before reading.
    return inside(data, data / "parsed" / (source_id + ".json"))


def import_source(vault: Vault, data: Path, file: Path, title: str, rights: str) -> dict:
    if not title.strip() or not rights.strip():
        raise BrainHubError("Explicit source title and processing rights are required")
    data = data_root(vault, data)
    file = file.resolve()
    if file.suffix.lower() not in {".md", ".txt", ".docx", ".pdf"}:
        raise BrainHubError("Unsupported import format")
    from brainhub.parsers.documents import MAX_FILE

    if not file.is_file() or file.stat().st_size > MAX_FILE:
        raise BrainHubError("File missing or exceeds import limit")
    content = file.read_bytes()
    file_hash = digest(content)
    original = inside(data, data / "originals" / (file_hash + file.suffix.lower()))
    with vault.lock():
        for _, meta in vault.assets():
            if meta.get("id", "").startswith("SRC-") and meta.get("file_hash") == file_hash:
                return dict(id=meta["id"], duplicate=True)
        if original.exists():
            if digest(original.read_bytes()) != file_hash:
                raise BrainHubError("Immutable original has changed; restore it before importing")
        else:
            atomic_write(original, content)
        parsed = parse_file(original)
        source_id = vault.allocate("SRC")
        chunks = chunk_document(parsed, source_id, file_hash)
        payload = json.dumps(
            dict(
                source_id=source_id,
                source_version=file_hash,
                parser_version=parsed["parser_version"],
                chunks=chunks,
            ),
            ensure_ascii=False,
            sort_keys=True,
        )
        atomic_write(_payload(data, source_id), payload)
        meta = dict(
            id=source_id,
            title=title.strip(),
            source_type="document",
            source_uri=str(original),
            file_hash=file_hash,
            rights_note=rights.strip(),
            status="parsed",
            created=today(),
            version=1,
            parser_version=parsed["parser_version"],
            parsed_hash=digest(payload.encode()),
        )
        check_schema("source", meta)
        target = vault.path("02_Sources/Documents/" + source_id + ".md")
        body = (
            "# "
            + title.strip()
            + "\n\n## Source overview\n\nPending manual or model analysis. No author claims were generated.\n"
        )
        atomic_write(target, markdown(meta, body))
        vault.audit("import_source", source_id, "", "parsed")
    return dict(id=source_id, duplicate=False, chunks=len(chunks))


def load_chunks(vault: Vault, data: Path, source_id: str) -> tuple[dict, dict]:
    _, meta = vault.find(source_id)
    check_schema("source", meta)
    if meta["status"] not in {"parsed", "distilled"}:
        raise BrainHubError("Source is not parsed or is archived")
    original = Path(meta["source_uri"])
    if not original.is_file() or digest(original.read_bytes()) != meta["file_hash"]:
        raise BrainHubError("Original missing or hash changed; evidence cannot be verified")
    file = _payload(data_root(vault, data), source_id)
    if not file.is_file():
        raise BrainHubError("Parsed cache is missing; run source-parse to rebuild it")
    raw = file.read_bytes()
    if digest(raw) != meta.get("parsed_hash"):
        raise BrainHubError("Parsed cache integrity check failed")
    payload = json.loads(raw)
    if payload.get("source_id") != source_id or payload.get("source_version") != meta["file_hash"]:
        raise BrainHubError("Source version mismatch")
    return meta, payload


def reparse_source(vault: Vault, data: Path, source_id: str) -> dict:
    with vault.lock():
        source, meta = vault.find(source_id)
        check_schema("source", meta)
        original = Path(meta["source_uri"])
        if not original.is_file() or digest(original.read_bytes()) != meta["file_hash"]:
            raise BrainHubError("Original missing or hash changed")
        parsed = parse_file(original)
        # Parser/model upgrades must not silently invalidate existing evidence locators.
        if parsed["parser_version"] != meta.get("parser_version"):
            raise BrainHubError("Parser version differs; migrate source version explicitly")
        payload = json.dumps(
            dict(
                source_id=source_id,
                source_version=meta["file_hash"],
                parser_version=parsed["parser_version"],
                chunks=chunk_document(parsed, source_id, meta["file_hash"]),
            ),
            ensure_ascii=False,
            sort_keys=True,
        )
        new_hash = digest(payload.encode())
        if new_hash != meta.get("parsed_hash"):
            raise BrainHubError("Reparse changed evidence; explicit version migration required")
        atomic_write(_payload(data_root(vault, data), source_id), payload, replace=True)
        vault.audit("reparse_source", source_id, meta["status"], meta["status"])
    return dict(id=source_id, rebuilt=True)
