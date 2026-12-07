"""Exact evidence alignment against hash-checked source-versioned chunks."""

from pathlib import Path

from brainhub.capture.service import load_chunks
from brainhub.vault.store import BrainHubError, Vault


def verify_evidence(vault: Vault, data: Path, evidence: list[dict]) -> list[dict]:
    if not isinstance(evidence, list) or not evidence or len(evidence) > 12:
        raise BrainHubError("Provide 1 to 12 evidence references")
    aligned = []
    sources = {}
    for ref in evidence:
        if not isinstance(ref, dict) or set(ref) - {
            "source_id",
            "chunk_id",
            "quote",
            "source_version",
            "locator",
        }:
            raise BrainHubError("Invalid evidence structure")
        source_id, chunk_id, quote = (ref.get(k) for k in ("source_id", "chunk_id", "quote"))
        if not all(isinstance(v, str) and v.strip() for v in (source_id, chunk_id, quote)):
            raise BrainHubError("Evidence needs source_id, chunk_id and a non-empty short quote")
        if len(quote) > 500:
            raise BrainHubError("Evidence quote exceeds 500-character limit")
        if source_id not in sources:
            sources[source_id] = load_chunks(vault, data, source_id)
        meta, payload = sources[source_id]
        matches = [c for c in payload["chunks"] if c["id"] == chunk_id]
        if len(matches) != 1 or quote not in matches[0]["text"]:
            raise BrainHubError("Quote not found in the referenced source chunk")
        chunk = matches[0]
        if ref.get("source_version", meta["file_hash"]) != meta["file_hash"]:
            raise BrainHubError("Evidence source version changed")
        if "locator" in ref and ref["locator"] != chunk["locator"]:
            raise BrainHubError("Evidence locator does not match source chunk")
        aligned.append(
            dict(
                source_id=source_id,
                source_version=meta["file_hash"],
                chunk_id=chunk_id,
                quote=quote,
                locator=chunk["locator"],
            )
        )
    if sum(len(r["quote"]) for r in aligned) > 1500:
        raise BrainHubError("Total evidence exceeds minimal-quotation limit")
    return aligned
