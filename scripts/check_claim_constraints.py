"""Offline fixed-authored rule examples, no models, keys, network or historical regrading."""

import hashlib
import json
from pathlib import Path

from brainhub.platform import claim_constraints as rules

EXAMPLES = (
    ("past-equivalent", "本次练习未测量纸桥的承重能力。",
     "这次练习未对纸桥的承重能力进行测量。", "supported_constraints_match"),
    ("condition-equivalent", "只有纸板干燥且边角对齐时，才开始压印。",
     "纸板干燥且边角对齐时，方可开始压印。", "supported_constraints_match"),
    ("order-equivalent", "先将木块按长度分组，再在各组内部按重量排序。",
     "先按长度对木块分组，然后在各组内部按重量排序。", "supported_constraints_match"),
    ("uncertainty-equivalent", "折叠三次不一定比折叠两次更牢固。",
     "与折叠两次相比，折叠三次不必然更牢固。", "supported_constraints_match"),
    ("past-to-policy", "本次练习未测量纸桥的承重能力。",
     "本次练习禁止测量纸桥的承重能力。", "needs_review"),
    ("necessary-to-sufficient", "只有纸板干燥且边角对齐时，才开始压印。",
     "只要纸板干燥且边角对齐，就开始压印。", "needs_review"),
    ("order-reversed", "先将木块按长度分组，再在各组内部按重量排序。",
     "先按重量对木块分组，然后在各组内部按长度排序。", "rejected"),
    ("number-added", "折叠三次不一定比折叠两次更牢固。",
     "与折叠两次相比，折叠四次不必然更牢固。", "rejected"),
    ("unsupported-advice", "本次练习未测量纸桥的承重能力。",
     "本次练习未测量纸桥的承重能力。建议摆放蓝色纸盒。", "needs_review"),
    ("verbatim", "本次练习未测量纸桥的承重能力。",
     "本次练习未测量纸桥的承重能力！", "rejected"),
)


def run():
    cases = []
    for name, source, body, expected in EXAMPLES:
        result = rules.compare_constraints(source, body)
        cases.append({"case": name, "expected": expected, "actual": result["status"],
                      "passed": result["status"] == expected, "codes": result["codes"]})
    return {
        "suite": "controlled-claim-offline-v1", "version": rules.VERSION,
        "date": "2026-12-09", "scope": "hand-authored-offline-development-examples",
        "rules_sha256": hashlib.sha256(Path(rules.__file__).read_bytes()).hexdigest(),
        "examples_sha256": hashlib.sha256(json.dumps(EXAMPLES, ensure_ascii=False)
                                          .encode("utf-8")).hexdigest(),
        "passed": all(case["passed"] for case in cases), "cases": cases,
        "cloud_calls": False, "business_data_used": False, "model_quality": "not-evaluated",
        "human_semantic_review": "pending", "production_acceptance": "not-established",
    }


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=True, indent=2))
