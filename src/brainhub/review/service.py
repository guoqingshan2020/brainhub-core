"""Explicit, auditable human review. No auto-publish from model output."""

from pathlib import Path
import json

from brainhub.evidence.service import verify_evidence
from brainhub.vault.store import (
    BrainHubError,
    TYPE_DIRS,
    Vault,
    atomic_write,
    body_of,
    check_schema,
    digest,
    markdown,
    today,
)

TRANSITIONS = {
    "submit": ({"draft", "needs_revision"}, "review_pending"),
    "verify": ({"review_pending"}, "verified"),
    "publish": ({"verified"}, "published"),
    "revise": ({"review_pending", "verified"}, "needs_revision"),
    "reject": ({"draft", "review_pending", "needs_revision", "verified"}, "rejected"),
    "contest": ({"published"}, "contested"),
    "deprecate": ({"published", "contested"}, "deprecated"),
    "archive": ({"published", "contested", "deprecated", "rejected"}, "archived"),
}


def review_hash(meta: dict, body: str) -> str:
    ignored = {"status", "updated", "version", "reviewed_hash"}
    stable = {k: v for k, v in meta.items() if k not in ignored}
    return digest((json.dumps(stable, ensure_ascii=False, sort_keys=True) + "\n" + body).encode())


def review_card(
    vault: Vault,
    data: Path,
    key: str,
    action: str,
    *,
    confirm=False,
    evidence_reviewed=False,
    note="",
) -> dict:
    if not confirm:
        raise BrainHubError("Review writes require explicit --confirm")
    if action not in TRANSITIONS:
        raise BrainHubError("Unknown review action")
    with vault.lock():
        source, meta = vault.find(key)
        check_schema("knowledge", meta)
        allowed, target_status = TRANSITIONS[action]
        before = meta["status"]
        if before not in allowed:
            raise BrainHubError("Invalid review state transition")
        body = body_of(source)
        if action in {"verify", "publish"}:
            if action == "verify" and not evidence_reviewed:
                raise BrainHubError(
                    "Verify requires --evidence-reviewed: human fidelity/limitations check"
                )
            aligned = verify_evidence(vault, data, meta.get("evidence"))
            if aligned != meta.get("evidence"):
                raise BrainHubError("Evidence is incomplete or changed")
            expected_sources = list(dict.fromkeys(r["source_id"] for r in aligned))
            expected_locator = {
                "evidence": [dict(source_id=r["source_id"], **r["locator"]) for r in aligned]
            }
            if (
                meta.get("source_ids") != expected_sources
                or meta.get("source_locator") != expected_locator
            ):
                raise BrainHubError("Card source metadata differs from checked evidence")
            fingerprint = review_hash(meta, body)
            if action == "publish" and fingerprint != meta.get("reviewed_hash"):
                raise BrainHubError("Card changed since verification; return it for revision")
            if action == "verify":
                meta["reviewed_hash"] = fingerprint
        if action in {"submit", "revise"}:
            meta.pop("reviewed_hash", None)
        meta.update(status=target_status, updated=today(), version=meta["version"] + 1)
        check_schema("knowledge", meta)
        target = source
        if action == "publish":
            target = vault.path("03_Knowledge/" + TYPE_DIRS[meta["type"]] + "/" + key + ".md")
        elif action == "archive":
            target = vault.path("99_Archive/Knowledge/" + key + ".md")
        if target != source:
            atomic_write(target, markdown(meta, body))  # exclusive: never overwrite published cards
            try:
                source.unlink()
            except OSError:
                target.unlink(missing_ok=True)
                raise BrainHubError("Move failed; original card retained") from None
        else:
            atomic_write(source, markdown(meta, body), replace=True)
        vault.audit("review_" + action, key, before, target_status, note)
    return dict(id=key, before=before, status=target_status)


def list_inbox(vault: Vault) -> list[dict]:
    return [
        dict(id=m["id"], type=m.get("type"), status=m.get("status"))
        for p, m in vault.assets()
        if p.is_relative_to(vault.path("01_Inbox/Cards"))
    ]
