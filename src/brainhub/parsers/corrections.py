"""Deterministic source-block decisions; never edit source text or old snapshots."""

from copy import deepcopy
import hashlib


def validate_changes(structure, changes):
    if structure.get("source_blocks_version") != "source-blocks-v1":
        raise ValueError("SOURCE_BLOCKS_UNAVAILABLE")
    if not isinstance(changes, list) or not 1 <= len(changes) <= 100:
        raise ValueError("INVALID_BLOCK_CHANGES")
    blocks = {b["id"]: b for b in structure["source_blocks"]}
    clean, seen = [], set()
    for change in changes:
        if not isinstance(change, dict) or set(change) != {"block_id", "sha256", "included"}:
            raise ValueError("INVALID_BLOCK_CHANGES")
        bid = change["block_id"]
        if not isinstance(bid, str) or bid in seen or bid not in blocks:
            raise ValueError("INVALID_BLOCK_CHANGES")
        block = blocks[bid]
        if change["sha256"] != block["sha256"]:
            raise ValueError("SOURCE_BLOCK_CHANGED")
        included = change["included"]
        if type(included) is not bool:
            raise ValueError("INVALID_BLOCK_CHANGES")
        old = not block["locator"].get("excluded_from_distillation", False)
        if included == old:
            raise ValueError("BLOCK_DECISION_UNCHANGED")
        seen.add(bid)
        clean.append({**change, "previous_included": old})
    updated = {c["block_id"]: c["included"] for c in clean}
    if not any(
        updated.get(b["id"], not b["locator"].get("excluded_from_distillation", False))
        for b in blocks.values()
    ):
        raise ValueError("NO_EXTRACTABLE_TEXT")
    return clean


def corrected_document(document, changes, *, actor_id, reason, structure_version):
    clean = validate_changes(document["structure"], changes)
    structure = deepcopy(document["structure"])
    decisions = {c["block_id"]: c for c in clean}
    parts = []
    for block in structure["source_blocks"]:
        if hashlib.sha256(block["text"].encode()).hexdigest() != block["sha256"]:
            raise ValueError("SOURCE_BLOCK_HASH_MISMATCH")
        loc = block["locator"]
        if block["id"] in decisions:
            loc["excluded_from_distillation"] = not decisions[block["id"]]["included"]
            loc["human_inclusion_decision"] = decisions[block["id"]]["included"]
        parts.append({"text": block["text"], **loc})
    if "\n\n".join(p["text"] for p in parts) != document["content"]:
        raise ValueError("SOURCE_BLOCK_CONTENT_MISMATCH")
    revision = (structure.get("block_correction") or {}).get("revision", 0) + 1
    structure["block_correction"] = {
        "revision": revision,
        "parent_document_id": str(document["id"]),
        "parent_structure_version": structure_version,
        "actor_id": str(actor_id),
        "reason": reason,
        "changes": clean,
    }
    structure["human_confirmed"] = False
    structure["status"] = "candidates"
    # Chapter confirmation belongs to its original snapshot. Require explicit
    # confirmation again after the evidence scope changes.
    for section in structure.get("sections", []):
        section["status"] = "unverified"
    return {
        "parser_version": document["parser_version"],
        "paragraphs": parts,
        "structure": structure,
    }
