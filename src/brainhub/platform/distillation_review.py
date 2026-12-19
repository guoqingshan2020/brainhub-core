"""Offline review mechanics only; no identity attestation or publication authority."""

import hashlib
import json

from jsonschema import ValidationError, validate

VERSION = "offline-claim-review-v1"
ID = {"type": "string", "pattern": r"^[a-z][a-z0-9_-]{0,63}\Z"}
TEXT = {"type": "string", "minLength": 1, "maxLength": 4000}
HASH = {"type": "string", "pattern": r"^[a-f0-9]{64}\Z"}
LABELS = ["supported", "contradicted", "unsupported", "ambiguous", "unverifiable"]


def obj(properties):
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


def rows(items, minimum=0, maximum=128):
    return {"type": "array", "items": items, "minItems": minimum, "maxItems": maximum}


EVIDENCE = obj({"source_id": ID, "start": {"type": "integer", "minimum": 0},
                "end": {"type": "integer", "minimum": 1}, "quote": TEXT})
CORE = obj({"id": ID, "text": TEXT, "required": {"type": "boolean"},
            "evidence": rows(EVIDENCE, 1, 32)})
CLAIM = obj({"id": ID, "text": TEXT, "evidence": rows(EVIDENCE, 0, 32)})
LEDGER = obj({"sources": rows(obj({"id": ID, "text": {
    "type": "string", "minLength": 1, "maxLength": 20000}}), 1, 10),
    "core_claims": rows(CORE, 1)})
PACKAGE = obj({"version": {"const": VERSION}, **LEDGER["properties"],
               "ledger_sha256": HASH, "claims": rows(CLAIM, 1),
               "generation": obj({"method": TEXT, "run_id": ID, "protocol_sha256": HASH})})
DECISION = obj({"claim_id": ID, "label": {"enum": LABELS}, "reason": TEXT,
                "evidence_valid": {"type": "boolean"},
                "covered_core_ids": {**rows(ID), "uniqueItems": True}})
REVIEW = obj({"version": {"const": VERSION}, "package_sha256": HASH,
              "reviewer_id": ID, "kind": {"enum": ["simulated", "human-declared"]},
              "decisions": rows(DECISION, 1)})


class ReviewError(Exception):
    """Only fixed codes; do not include validator errors or content in logs."""


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False)
                          .encode("utf-8")).hexdigest()


def _schema(value, schema, code):
    try:
        validate(value, schema)
    except (ValidationError, TypeError, ValueError):
        raise ReviewError(code) from None


def _unique(items, field="id"):
    values = [item[field] for item in items]
    if len(set(values)) != len(values):
        raise ReviewError("REVIEW_DUPLICATE_ID")


def _evidence(items, sources):
    for item in items:
        seen = set()
        for ref in item["evidence"]:
            source = sources.get(ref["source_id"])
            start, end = ref["start"], ref["end"]
            if (source is None or type(start) is not int or type(end) is not int
                    or not 0 <= start < end <= len(source) or source[start:end] != ref["quote"]):
                raise ReviewError("REVIEW_EVIDENCE_INVALID")
            key = (ref["source_id"], start, end)
            if key in seen:
                raise ReviewError("REVIEW_EVIDENCE_DUPLICATE")
            seen.add(key)


def freeze_ledger(ledger):
    """Hash a pre-authored source ledger. Does not attest creation time or authorship."""
    _schema(ledger, LEDGER, "REVIEW_LEDGER_INVALID")
    _unique(ledger["sources"])
    _unique(ledger["core_claims"])
    _evidence(ledger["core_claims"], {s["id"]: s["text"] for s in ledger["sources"]})
    return digest(ledger)


def validate_package(package):
    _schema(package, PACKAGE, "REVIEW_PACKAGE_INVALID")
    expected = freeze_ledger({key: package[key] for key in ("sources", "core_claims")})
    if package["ledger_sha256"] != expected:
        raise ReviewError("REVIEW_LEDGER_BINDING_INVALID")
    _unique(package["claims"])
    _evidence(package["claims"], {s["id"]: s["text"] for s in package["sources"]})
    return digest(package)


def validate_review(package, review):
    fingerprint = validate_package(package)
    _schema(review, REVIEW, "REVIEW_RECORD_INVALID")
    if review["package_sha256"] != fingerprint:
        raise ReviewError("REVIEW_CONTENT_CHANGED")
    _unique(review["decisions"], "claim_id")
    claims = {c["id"]: c for c in package["claims"]}
    core = {c["id"] for c in package["core_claims"]}
    if {d["claim_id"] for d in review["decisions"]} != set(claims):
        raise ReviewError("REVIEW_DECISION_COVERAGE_INVALID")
    for decision in review["decisions"]:
        covered = set(decision["covered_core_ids"])
        if not decision["reason"].strip() or not covered <= core:
            raise ReviewError("REVIEW_DECISION_INVALID")
        if decision["evidence_valid"] and not claims[decision["claim_id"]]["evidence"]:
            raise ReviewError("REVIEW_EVIDENCE_DECLARATION_INVALID")
        if decision["label"] == "supported":
            if not decision["evidence_valid"] or not claims[decision["claim_id"]]["evidence"]:
                raise ReviewError("REVIEW_SUPPORTED_EVIDENCE_REQUIRED")
        elif covered:
            raise ReviewError("REVIEW_UNSUPPORTED_COVERAGE_INVALID")
    return digest(review)


def _vote(decision):
    return (decision["label"], decision["evidence_valid"],
            tuple(sorted(decision["covered_core_ids"])))


def _metric(numerator, denominator):
    return {"numerator": numerator, "denominator": denominator,
            "ratio": numerator / denominator if denominator else None}


def assess_reviews(package, reviews, adjudication=None):
    """Merge declared labels, not infer truth. All results remain non-authoritative."""
    fingerprint = validate_package(package)
    if not isinstance(reviews, (list, tuple)) or len(reviews) > 2:
        raise ReviewError("REVIEW_PANEL_INVALID")
    review_hashes = [validate_review(package, review) for review in reviews]
    if len({r["reviewer_id"] for r in reviews}) != len(reviews):
        raise ReviewError("REVIEW_PANEL_DISTINCT_IDS_REQUIRED")
    report = {"version": VERSION, "package_sha256": fingerprint,
              "review_sha256": review_hashes, "review_count": len(reviews),
              "review_basis": "simulated" if any(r["kind"] == "simulated" for r in reviews)
              else "human-declared-unverified" if reviews else "none",
              "identity_verified": False, "status": "awaiting_review", "metrics": None,
              "disagreement_count": 0, "adjudicated_count": 0,
              "review_required": True, "human_semantic_review": "pending",
              "acceptance": "not-established", "publication_allowed": False}
    if len(reviews) < 2:
        if adjudication is not None:
            raise ReviewError("REVIEW_ADJUDICATION_INVALID")
        return report
    maps = [{d["claim_id"]: d for d in r["decisions"]} for r in reviews]
    conflicts = {key for key in maps[0] if _vote(maps[0][key]) != _vote(maps[1][key])}
    report["disagreement_count"] = len(conflicts)
    resolved = dict(maps[0])
    if adjudication is not None:
        _schema(adjudication, obj({"parent_review_sha256": {
            **rows(HASH, 2, 2), "uniqueItems": True}, "review": REVIEW}),
            "REVIEW_ADJUDICATION_INVALID")
        third = adjudication["review"]
        adjudicator_hash = validate_review(package, third)
        if (not conflicts or set(adjudication["parent_review_sha256"]) != set(review_hashes)
                or third["reviewer_id"] in {r["reviewer_id"] for r in reviews}):
            raise ReviewError("REVIEW_ADJUDICATION_INVALID")
        for decision in third["decisions"]:
            key = decision["claim_id"]
            if key not in conflicts and _vote(decision) != _vote(resolved[key]):
                raise ReviewError("REVIEW_ADJUDICATION_SCOPE_INVALID")
            resolved[key] = decision
        report.update(adjudicated_count=len(conflicts), adjudication_sha256=adjudicator_hash)
        if third["kind"] == "simulated":
            report["review_basis"] = "simulated"
    elif conflicts:
        report["status"] = "needs_adjudication"
        return report
    counts = {label: sum(d["label"] == label for d in resolved.values()) for label in LABELS}
    required = {c["id"] for c in package["core_claims"] if c["required"]}
    covered = set().union(*(set(d["covered_core_ids"]) for d in resolved.values()))
    evidence_count = sum(d["evidence_valid"] for d in resolved.values())
    total = len(package["claims"])
    report["metrics"] = {"label_counts": counts,
                         "source_support": _metric(counts["supported"], total),
                         "required_coverage": _metric(len(required & covered), len(required)),
                         "declared_evidence_validity": _metric(evidence_count, total)}
    if any(counts[label] for label in ("contradicted", "unsupported", "unverifiable")):
        report["status"] = "blocked"
    elif counts["ambiguous"]:
        report["status"] = "needs_review"
    elif not required <= covered:
        report["status"] = "coverage_gap"
    else:
        report["status"] = "ready_for_quality_review"
    return report
