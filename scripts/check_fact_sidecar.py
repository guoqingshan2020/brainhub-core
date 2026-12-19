"""Offline dual assessment for the experimental pipeline. Never grants publication."""

import hashlib
import json
from pathlib import Path

from brainhub.platform import claim_constraints as constraints
from scripts import check_fact_distillation as legacy

VERSION = "fact-constraint-sidecar-v1"


def span_summary(text):
    claim = constraints.parse_claim(text)
    if claim is None:
        return None
    # Do not expose slot values, matched text, titles, quotes or exception bodies.
    return {"kind": claim.kind, "slots": [
        {"role": slot.role, "start": slot.start, "end": slot.end} for slot in claim.slots]}


def assess(response, case):
    """Keep the original score intact; invalid schema/evidence blocks diagnostics."""
    report = {"version": VERSION, "legacy_version": legacy.VERSION,
              "constraint_version": constraints.VERSION,
              "legacy": None, "sidecar": {"status": "not-run", "facts": []},
              "acceptance": "not-established", "review_required": True,
              "human_semantic_review": "pending", "production_quality": "not-evaluated"}
    try:
        cards, original = legacy.validate_cards(response, case)
    except Exception as error:
        code = (str(error) if isinstance(error, legacy.FactError)
                and str(error) in legacy.SAFE_FACT_ERRORS else "SIDECAR_INPUT_INVALID")
        report["legacy"] = {"passed": False, "code": code}
        report["sidecar"]["status"] = "blocked-by-input"
        return report
    report["legacy"] = original
    if any("FACT_SOURCE_INVALID" in row["codes"] for row in original["facts"]):
        report["sidecar"]["status"] = "blocked-by-input"
        return report
    rows = []
    for card in cards:
        index = card["sentence_id"]
        source = case["sentences"][index]
        try:
            result = constraints.compare_constraints(source, card["body"])
            result = {**result, "sentence_id": index,
                      "source_spans": span_summary(source),
                      "body_spans": span_summary(card["body"])}
        except Exception:
            result = {"sentence_id": index, "status": "needs_review",
                      "codes": ["SIDECAR_CHECK_FAILED"], "review_required": True}
        rows.append(result)
    if any(row["status"] == "rejected" for row in rows):
        status = "rejected"
    elif any(row["status"] != "supported_constraints_match" for row in rows):
        status = "needs_review"
    else:
        status = "supported_constraints_match"
    report["sidecar"] = {"status": status, "facts": rows}
    return report


def evaluate_case(client, case):
    """Experimental two-stage seam; caller owns explicit authorization and call budget.

    No transport is created here. The offline CLI passes a deterministic fictional
    transport; production workers do not call this function.
    """
    try:
        plan = legacy.validate_plan(
            client.post("chat/completions", legacy.payload(case)), case)
    except Exception as error:
        code = (str(error) if isinstance(error, legacy.FactError)
                and str(error) in legacy.SAFE_FACT_ERRORS else "SIDECAR_PLAN_FAILED")
        return {"plan": {"passed": False, "code": code}, "assessment": None,
                "acceptance": "not-established", "review_required": True}
    try:
        candidate = client.post("chat/completions", legacy.payload(case, plan))
    except Exception:
        return {"plan": {"passed": True, "facts": len(plan)}, "assessment": None,
                "code": "SIDECAR_REWRITE_FAILED", "acceptance": "not-established",
                "review_required": True}
    return {"plan": {"passed": True, "facts": len(plan)}, "assessment": assess(candidate, case),
            "acceptance": "not-established", "review_required": True}


CASE = {
    "id": "offline-sidecar-development",
    "sentences": (
        "本次练习未测量纸板的承重能力。",
        "只有纸板干燥且边缘平整时，才开始压印。",
        "先将木块按长度分组，再在各组内部按重量排序。",
    ),
    "protected": (("未测量", "承重"), ("只有", "干燥", "且", "平整", "才"),
                  ("先", "长度", "再", "重量")),
    "ordered": (("先", "长度", "再", "重量"),),
}


def response(bodies):
    # Only authored fictional examples. No paths or arbitrary CLI input accepted.
    cards = [{"sentence_id": i, "source_index": 0, "title": "虚构开发卡",
              "quote": source, "body": body}
             for i, (source, body) in enumerate(zip(CASE["sentences"], bodies))]
    return {"choices": [{"finish_reason": "stop", "message": {
        "content": json.dumps({"cards": cards}, ensure_ascii=False)}}]}


BODIES = (
    "本次练习未对纸板的承重能力进行测量。",
    "纸板干燥且边缘平整时，方可开始压印。",
    "先按长度对木块分组，然后在各组内部按重量排序。",
)
LEGACY_PASS_BODIES = (
    "本次练习未测量木板的承重能力。",
    "只有在纸板干燥且边缘平整时，才开始压印。",
    "先按长度对木块分组，再在各组内部按重量排序。",
)


def run():
    scenarios = (
        ("equivalent-but-legacy-rejected", response(BODIES), False, "supported_constraints_match"),
        ("changed-object-legacy-passed", response(LEGACY_PASS_BODIES), True, "rejected"),
        ("unknown-addition-legacy-passed", response((
            "本次练习未测量纸板的承重能力。建议放置蓝色纸盒。",
            *LEGACY_PASS_BODIES[1:])), True, "needs_review"),
        ("verbatim", response(CASE["sentences"]), False, "rejected"),
        ("invalid-evidence", {"choices": []}, False, "blocked-by-input"),
    )
    rows = []
    for name, candidate, expected_legacy, expected_sidecar in scenarios:
        class AuthoredTransport:
            def __init__(self):
                self.calls = 0

            def post(self, route, payload):
                self.calls += 1
                if self.calls == 1:
                    facts = [{"sentence_id": i, "quote": s}
                             for i, s in enumerate(CASE["sentences"])]
                    return {"choices": [{"finish_reason": "stop", "message": {
                        "content": json.dumps({"facts": facts}, ensure_ascii=False)}}]}
                return candidate

        pipeline = evaluate_case(AuthoredTransport(), CASE)
        result = pipeline["assessment"]
        rows.append({"case": name, "expected_legacy_passed": expected_legacy,
                     "expected_sidecar_status": expected_sidecar,
                     "passed": (result["legacy"]["passed"] == expected_legacy
                                and result["sidecar"]["status"] == expected_sidecar),
                     "plan": pipeline["plan"], "assessment": result})
    return {"suite": VERSION, "date": "2026-12-09", "scope": "authored-offline-integration",
            "passed": all(row["passed"] for row in rows), "cases": rows,
            "cloud_calls": False, "business_data_used": False, "model_quality": "not-evaluated",
            "acceptance": "not-established", "human_semantic_review": "pending",
            "rule_fingerprints": {
                name: hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()
                for name, module in (("legacy", legacy), ("constraints", constraints))},
            "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=True, indent=2))
