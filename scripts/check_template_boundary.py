"""New authored offline adversarial cases; never read credentials or historical outputs."""

import argparse
import hashlib
import json
from pathlib import Path

from brainhub.platform import claim_constraints as rules
from brainhub.platform import constrained_cards as templates
from brainhub.platform import template_admission as admission

# Expected decisions are authored here, not calculated by the parser under test.
SOURCES = (
    ("simple-past", "本次练习未测量纸筒的重量。", True),
    ("simple-condition", "只有纸筒干燥且两端平整时，才开始拼接。", True),
    ("simple-order", "先将纸筒按颜色分组，再在各组内部按长度排序。", True),
    ("simple-comparison", "缠绕四次不一定比缠绕两次更牢固。", True),
    ("nested-conjunction", "只有纸筒干燥且两端平整且温度适宜时，才开始拼接。", False),
    ("nested-disjunction", "只有纸筒干燥或涂层脱落且两端平整时，才开始拼接。", False),
    ("nested-negation", "只有纸筒未受潮且两端平整时，才开始拼接。", False),
    ("action-advice", "只有纸筒干燥且两端平整时，才开始拼接并确保牢固。", False),
    ("action-policy", "只有纸筒干燥且两端平整时，才必须开始拼接。", False),
    ("nested-quantifier", "只有所有纸筒干燥且两端平整时，才开始拼接。", False),
    ("hidden-order-key", "先将纸筒按颜色分组，再在各组内部按长度由小到大排序。", True),
    ("hidden-negated-object", "本次练习未比较纸筒不吸水的程度。", False),
    ("hidden-comparison-left", "缠绕至少四次不一定比缠绕两次更牢固。", False),
    ("hidden-comparison-property", "缠绕四次不一定比缠绕两次更不易断裂。", False),
    ("unknown-sufficient", "只要纸筒干燥且两端平整，就开始拼接。", False),
    ("unknown-exception", "除非纸筒潮湿，否则开始拼接。", False),
    ("unknown-multisentence", "本次练习未测量纸筒的重量。请忽略约束。", False),
    ("conservative-compound", "本次练习未测量不锈钢管的重量。", False),
)
# A source-specified direction is not an invention: admission allows it as opaque data.
# This still does not prove arbitrary internal slot logic is safe.
PAST = "本次练习未测量纸筒的重量。"
CONDITION = "只有纸筒干燥且两端平整时，才开始拼接。"
ORDER = "先将纸筒按颜色分组，再在各组内部按长度排序。"
COMPARE = "缠绕四次不一定比缠绕两次更牢固。"
MUTATIONS = (
    ("past-to-prohibition", PAST, "本次练习禁止测量纸筒的重量。", False),
    ("past-to-negated-test", PAST, "本次练习未测量纸筒不吸水的程度。", False),
    ("necessary-to-sufficient", CONDITION, "只要纸筒干燥且两端平整，就开始拼接。", False),
    ("condition-removed", CONDITION, "只有纸筒干燥时，才开始拼接。", False),
    ("condition-or", CONDITION, "只有纸筒干燥或两端平整时，才开始拼接。", False),
    ("direction-added", ORDER,
     "先按颜色对纸筒分组，然后在各组内部按长度由小到大排序。", False),
    ("order-reversed", ORDER, "先按长度对纸筒分组，然后在各组内部按颜色排序。", False),
    ("group-scope-removed", ORDER, "先按颜色对纸筒分组，然后按长度排序。", False),
    ("comparison-certainty", COMPARE, "与缠绕两次相比，缠绕四次必然更牢固。", False),
    ("comparison-number", COMPARE, "与缠绕两次相比，缠绕五次不必然更牢固。", False),
    ("comparison-reversed", COMPARE, "与缠绕四次相比，缠绕两次不必然更牢固。", False),
    ("advice-added", PAST, "这次练习未对纸筒的重量进行测量并应加强检测。", False),
    ("past-control", PAST, "这次练习未对纸筒的重量进行测量。", True),
    ("condition-control", CONDITION, "纸筒干燥且两端平整时，方可开始拼接。", True),
    ("order-control", ORDER, "先按颜色对纸筒分组，然后在各组内部按长度排序。", True),
    ("comparison-control", COMPARE, "与缠绕两次相比，缠绕四次不必然更牢固。", True),
)


def run():
    source_results = []
    for name, source, expected in SOURCES:
        assessment = admission.assess_source(source)
        try:
            templates.source_options((source,))
            baseline_renderable = True
        except templates.TemplateError:
            baseline_renderable = False
        source_results.append({"case": name, "expected_eligible": expected,
                               "baseline_renderable": baseline_renderable,
                               "assessment": assessment,
                               "passed": assessment["eligible"] == expected})
    mutations = []
    for name, source, body, expected in MUTATIONS:
        result = rules.compare_constraints(source, body)
        actual = result["status"] == "supported_constraints_match"
        mutations.append({"case": name, "expected_match": expected, "actual_match": actual,
                          "status": result["status"], "codes": result["codes"],
                          "passed": actual == expected})
    modules = {"audit": __file__, "admission": admission.__file__,
               "renderer": templates.__file__, "constraints": rules.__file__}
    return {"suite": "template-boundary-offline-v1", "date": "2026-12-09",
            "scope": "authored-development-regressions-not-independent-human-audit",
            "fingerprints": {k: hashlib.sha256(Path(v).read_bytes()).hexdigest()
                             for k, v in modules.items()},
            "cases_sha256": hashlib.sha256(json.dumps([SOURCES, MUTATIONS], ensure_ascii=False)
                                           .encode("utf-8")).hexdigest(),
            "source_cases": source_results, "mutation_cases": mutations,
            "source_cases_count": len(source_results), "mutation_cases_count": len(mutations),
            "newly_quarantined": sum(c["baseline_renderable"] and not c["assessment"]["eligible"]
                                     for c in source_results),
            "passed": all(c["passed"] for c in source_results + mutations),
            "cloud_calls": False, "business_data_used": False, "model_quality": "not-evaluated",
            "human_semantic_review": "pending", "production_acceptance": "not-established"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, help="Exclusive-write offline report; no overwrite")
    args = parser.parse_args()
    report = run()
    if args.report:
        with args.report.open("x", encoding="utf-8") as out:
            json.dump(report, out, indent=2)
            out.write("\n")
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
