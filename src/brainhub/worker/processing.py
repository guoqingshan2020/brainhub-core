"""Local, bounded source parsing and extractive candidate preparation (no model calls)."""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path

from brainhub.chunker.service import chunk_document
from brainhub.parsers.service import parse_file


class ProcessingError(Exception):
    """Only stable, non-sensitive codes escape the processing boundary."""


def parse_source(storage, file):
    data = storage.read_bytes(file["object_key"])
    if hashlib.sha256(data).hexdigest() != file["sha256"]:
        raise ProcessingError("SOURCE_HASH_MISMATCH")
    suffix = Path(file["filename"]).suffix.lower()
    if suffix not in {".txt", ".md", ".pdf", ".docx"}:
        raise ProcessingError("UNSUPPORTED_FORMAT")
    with tempfile.TemporaryDirectory(prefix="brainhub-parser-") as directory:
        path = Path(directory) / ("source" + suffix)
        path.write_bytes(data)
        parsed = parse_file(path, timeout=30)
    chunks = chunk_document(parsed, str(file["id"]), file["sha256"])
    if not chunks:
        raise ProcessingError("NO_EXTRACTABLE_TEXT")
    return parsed, chunks


def prepare_candidates(chunks):
    """Extractive, evidence-bound excerpts; explicitly not an AI summary."""
    if not chunks:
        raise ProcessingError("PARSE_REQUIRED")
    return [
        {
            "title": f"Source excerpt {index + 1}",
            "body": chunk["content"][:1200],
            "chunk_id": chunk["id"],
            "quote": chunk["content"][:1200],
            "method": "local-extractive-v1",
        }
        for index, chunk in enumerate(chunks[:20])
    ]
