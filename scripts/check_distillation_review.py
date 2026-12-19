"""Fixed fictional offline review rehearsal. Labels are SIMULATED, never human review."""

import argparse
import copy
import hashlib
import json
from pathlib import Path

from brainhub.platform import distillation_review as review


def fixture_package():
    paragraphs = ["本次练习未测试纸轮的耐磨程度。只有纸轮干燥且轴孔对齐时，才开始装配。"
                  "先将纸轮按直径分组，再在各组内部按厚度排序。",
                  "涂色三次不一定比涂色两次更均匀。"]
    sources = [{"id": f"paragraph-{i}", "text": text} for i, text in enumerate(paragraphs)]
    core = []
    for index, source in enumerate(sources):
        offset = 0
        for text in source["text"].split("。")[:-1]:
            text += "。"
            evidence = [{"source_id": source["id"], "start": offset,
                         "end": offset + len(text), "quote": text}]
            core.append({"id": f"core-{len(core)}", "text": text, "required": True,
                         "evidence": evidence})
            offset += len(text)
    # Authored core ledger frozen before adding authored candidate paraphrases.
    ledger = {"sources": sources, "core_claims": core}
    ledger_hash = review.freeze_ledger(ledger)
    bodies = ["这次练习没有测试纸轮的耐磨程度。", "纸轮干燥且轴孔对齐时，方可开始装配。",
              "先按直径对纸轮分组，然后在各组内部按厚度排序。",
              "与涂色两次相比，涂色三次不必然更均匀。"]
    claims = [{"id": f"claim-{i}", "text": text,
               "evidence": copy.deepcopy(core[i]["evidence"])} for i, text in enumerate(bodies)]
    return {"version": review.VERSION, **ledger, "ledger_sha256": ledger_hash,
            "claims": claims, "generation": {"method": "authored-fiction-not-model-output",
            "run_id": "offline-review-development", "protocol_sha256": "0" * 64}}


def fixture_review(package, reviewer_id, labels=None):
    labels = labels or {}
    decisions = []
    for index, claim in enumerate(package["claims"]):
        label = labels.get(claim["id"], "supported")
        decisions.append({"claim_id": claim["id"], "label": label,
                          "reason": "固定虚构场景的流程模拟标注，不代表人工语义审核。",
                          "evidence_valid": bool(claim["evidence"]),
                          "covered_core_ids": [f"core-{index}"] if label == "supported" else []})
    return {"version": review.VERSION, "package_sha256": review.validate_package(package),
            "reviewer_id": reviewer_id, "kind": "simulated", "decisions": decisions}


def run():
    package = fixture_package()
    a = fixture_review(package, "sim-a")
    b = fixture_review(package, "sim-b")
    conflict = fixture_review(package, "sim-b", {"claim-2": "unsupported"})
    third = fixture_review(package, "sim-c", {"claim-2": "unsupported"})
    results = []

    def record(name, expected, reviews, adjudication=None, candidate=package):
        actual = review.assess_reviews(candidate, reviews, adjudication)
        results.append({"case": name, "expected_status": expected,
                        "passed": actual["status"] == expected, "assessment": actual})

    record("no-reviews", "awaiting_review", [])
    record("single-review", "awaiting_review", [a])
    record("agreement", "ready_for_quality_review", [a, b])
    record("disagreement", "needs_adjudication", [a, conflict])
    record("adjudicated-unsupported", "blocked", [a, conflict], {
        "parent_review_sha256": [review.digest(a), review.digest(conflict)], "review": third})
    ambiguous = [fixture_review(package, who, {"claim-3": "ambiguous"})
                 for who in ("sim-a", "sim-b")]
    record("ambiguous", "needs_review", ambiguous)
    gap = copy.deepcopy([a, b])
    for row in gap:
        row["decisions"][0]["covered_core_ids"] = []
    record("coverage-gap", "coverage_gap", gap)
    changed = copy.deepcopy(package)
    changed["claims"][2]["text"] += "由小到大。"
    try:
        review.assess_reviews(changed, [a, b])
        code = "NO_ERROR"
    except review.ReviewError as error:
        code = str(error)
    results.append({"case": "stale-review", "expected_code": "REVIEW_CONTENT_CHANGED",
                    "actual_code": code, "passed": code == "REVIEW_CONTENT_CHANGED"})
    return {"suite": "offline-distillation-review-v1", "date": "2026-12-09",
            "scope": "fixed-fictional-workflow-simulation-not-semantic-evaluation",
            "fingerprints": {"module": hashlib.sha256(Path(review.__file__).read_bytes()).hexdigest(),
                             "runner": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()},
            "case_count": len(results), "passed": all(c["passed"] for c in results),
            "cases": results, "cloud_calls": False, "business_data_used": False,
            "human_semantic_review": "pending", "model_quality": "not-evaluated",
            "acceptance": "not-established", "publication_allowed": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, help="Exclusive-write synthetic statistics")
    args = parser.parse_args()
    result = run()
    if args.report:
        with args.report.open("x", encoding="utf-8") as out:
            json.dump(result, out, indent=2)
            out.write("\n")
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
