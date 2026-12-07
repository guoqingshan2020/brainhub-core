"""Ingest manually prepared or externally produced candidates; no automatic model calls."""

from __future__ import annotations

import json
from pathlib import Path

from brainhub.evidence.service import verify_evidence
from brainhub.vault.store import (
    BrainHubError,
    Vault,
    atomic_write,
    check_schema,
    digest,
    markdown,
    today,
)

SECTIONS = ("definition", "principle", "steps", "example", "boundary")


def propose_card(vault: Vault, data: Path, candidate: dict) -> dict:
    allowed = {
        "title",
        "type",
        "knowledge_origin",
        "trigger",
        "topics",
        "tags",
        "evidence",
        *SECTIONS,
    }
    if not isinstance(candidate, dict) or set(candidate) - allowed:
        raise BrainHubError("Candidate contains unsupported fields")
    for key in ("title", "type", "knowledge_origin", "definition", "boundary"):
        if not isinstance(candidate.get(key), str) or not candidate[key].strip():
            raise BrainHubError("Candidate missing a required text field")
    if candidate["type"] in {"K03", "K04"}:
        if not all(
            isinstance(candidate.get(k), str) and candidate[k].strip() for k in ("trigger", "steps")
        ):
            raise BrainHubError("Method/process needs a concrete trigger and executable steps")
    for key in SECTIONS:
        if key in candidate and not isinstance(candidate[key], str):
            raise BrainHubError("Candidate body sections must be strings")
    if len(json.dumps(candidate, ensure_ascii=False)) > 32_000:
        raise BrainHubError("Candidate exceeds size limit")
    check_schema("candidate", candidate)
    fingerprint = digest(json.dumps(candidate, ensure_ascii=False, sort_keys=True).encode())
    with vault.lock():
        for _, meta in vault.assets():
            if meta.get("proposal_hash") == fingerprint:
                return dict(id=meta["id"], duplicate=True, status=meta["status"])
        evidence = verify_evidence(vault, data, candidate.get("evidence"))
        key = vault.allocate("KNO")
        meta = dict(
            id=key,
            title=candidate["title"],
            type=candidate["type"],
            status="review_pending",
            knowledge_origin=candidate["knowledge_origin"],
            source_ids=list(dict.fromkeys(r["source_id"] for r in evidence)),
            source_locator={
                "evidence": [dict(source_id=r["source_id"], **r["locator"]) for r in evidence]
            },
            topics=candidate.get("topics", []),
            tags=candidate.get("tags", []),
            created=today(),
            updated=today(),
            version=1,
            evidence=evidence,
            proposal_hash=fingerprint,
        )
        if candidate.get("trigger"):
            meta["trigger"] = candidate["trigger"]
        check_schema("knowledge", meta)
        body = "# " + meta["title"] + "\n\n"
        for key_name in SECTIONS:
            if candidate.get(key_name):
                body += "## " + key_name + "\n\n" + candidate[key_name].strip() + "\n\n"
        body += "## Evidence\n\n"
        for ref in evidence:
            body += "- [[" + ref["source_id"] + "]] / " + ref["chunk_id"] + "\n"
        body += "\n## Review\n\nPending human fidelity and boundary review; exact quote matching alone does not establish truth.\n"
        atomic_write(vault.path("01_Inbox/Cards/" + key + ".md"), markdown(meta, body))
        vault.audit("propose_card", key, "", "review_pending")
    return dict(id=key, duplicate=False, status="review_pending")
