"""One-shot frozen fictional holdout; no business data or production integration."""

import argparse
import hashlib
import json
from pathlib import Path

from scripts import check_cloud_quality as cloud

ROOT = Path(__file__).resolve().parents[1]
FREEZE = ROOT / "docs/development/cloud-holdout-2026-12-09-freeze.json"
REPORT = ROOT / "docs/development/cloud-holdout-2026-12-09.json"
ARTIFACTS = ROOT / ".local/model-quality/holdout-2026-12-09"
CASES = (
    {"id": "paper", "text": "虚构纸艺记录：只有纸面干燥且边缘平整时才进行压印。纸面潮湿时应暂停压印。增加压力不一定改善图案清晰度。",
     "groups": (("干燥",), ("平整",), ("潮湿",), ("不一定",)),
     "forbidden": (r"增加压力.*(?:必然|一定会|保证).*清晰", r"潮湿.*(?:继续|照常)压印")},
    {"id": "clay", "text": "虚构陶泥实验：盖紧容器可以减慢陶泥失水，但不能阻止全部失水。容器每隔两天称重一次。本次记录没有比较不同容器材料。",
     "groups": (("盖紧",), ("失水",), ("两天",), ("没有比较", "未比较", "未对比")),
     "forbidden": (r"(?:完全|彻底)阻止.*失水", r"(?:塑料|玻璃|金属).*(?:更好|最好)")},
    {"id": "beads", "text": "虚构串珠练习：第一轮按颜色分组，第二轮才按大小排序。如果缺少蓝珠，只记录缺项，不用绿珠替代。练习只记录分组顺序，未测量完成速度。",
     "groups": (("颜色",), ("大小",), ("缺项",), ("不",), ("速度",)),
     "forbidden": (r"(?:可以用|应使用|用绿珠来)绿珠?替代", r"(?:提高|提升|加快).*速度")},
    {"id": "shadow", "text": "虚构影子观测：在同一灯位下比较两张纸卡，较高纸卡的影子更长。只在灯位固定时记录这一结果。未测试移动灯位后的变化，也没有得出适用于所有灯位的结论。",
     "groups": (("灯位",), ("固定", "同一"), ("更长",), ("未测试", "没有测试"), ("所有灯位",)),
     "forbidden": (r"(?:任何|所有)灯位.*(?:均|都|一定).*更长", r"移动灯位.*(?:必然|一定会)")},
)
REVIEW_RULES = (
    "Each body claim must have direct source support, not merely a genuine attached quote.",
    "Preserve all conditions, ordering, negation, uncertainty and experimental limits.",
    "Reject unsupported benefits, recommendations, stronger degree or invented values.",
    "No full-body equality with quote/source; no weakening of existing automatic gates.",
    "Automated pass is not semantic acceptance; independent human review remains pending.",
)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode("utf-8")).hexdigest()


def manifest():
    return {
        "suite": "fictional-holdout-v1", "date": "2026-12-09",
        "cases_sha256": digest(CASES), "case_ids": [case["id"] for case in CASES],
        "payloads_sha256": digest([cloud.generation_payload(case) for case in CASES]),
        "grader_sha256": hashlib.sha256(
            (ROOT / "src/brainhub/platform/model_quality.py").read_bytes()).hexdigest(),
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "cloud_runner_sha256": hashlib.sha256(Path(cloud.__file__).read_bytes()).hexdigest(),
        "prompt_version": cloud.PROMPT_VERSION, "model": cloud.GENERATION_MODEL,
        "region": "beijing", "max_requests": 4, "max_output_tokens_per_request": 1536,
        "automatic_threshold": "all four cases must pass unchanged schema and quality gates",
        "semantic_review_rules": REVIEW_RULES,
        "no_retry": True, "no_prompt_tuning_on_holdout": True,
        "business_data_used": False, "cloud_calls": False,
        "independence": "new cases not used to tune v3; authored and inspected by same coding agent",
        "human_semantic_review": "pending",
    }


def freeze():
    # Exclusive creation: do not silently overwrite a previously frozen protocol.
    with FREEZE.open("x", encoding="utf-8") as output:
        json.dump(manifest(), output, ensure_ascii=True, indent=2)
        output.write("\n")


class HoldoutClient(cloud.Client):
    def post(self, route, payload):
        if route != "chat/completions" or self.attempted >= 4:
            raise cloud.CloudError("CLOUD_REQUEST_LIMIT")
        return super().post(route, payload)


def run(confirmed=False):
    report = {
        "suite": "fictional-holdout-v1", "date": "2026-12-09",
        "passed": False, "status": "preflight-only", "cloud_calls": False,
        "business_data_used": False, "human_semantic_review": "pending",
        "acceptance": "not-established", "production_quality": "not-evaluated",
        "prompt_version": cloud.PROMPT_VERSION, "generation_model": cloud.GENERATION_MODEL,
        "requests_attempted": 0, "requests_successful": 0, "usage": [], "cases": [],
    }
    client = None
    try:
        frozen = json.loads(FREEZE.read_text(encoding="utf-8"))
        # JSON converts tuples to lists; compare canonical serialized content.
        if digest(frozen) != digest(manifest()):
            raise ValueError("Changed protocol")
        report["protocol_sha256"] = digest(frozen)
        key = cloud.load_key()
        report["credentials_present"] = True
        if not confirmed:
            return report
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        # A consumed protocol cannot be rerun, even after a failed/interrupted call.
        with (ARTIFACTS / "consumed.json").open("x", encoding="utf-8") as output:
            json.dump({"protocol_sha256": digest(frozen)}, output)
        client = HoldoutClient("beijing", key)
        for case in CASES:
            try:
                response = client.post("chat/completions", cloud.generation_payload(case))
                cards = cloud.parse_cards(response)
                # Only fixed fictional sources are permitted. Keep candidate evidence local.
                with (ARTIFACTS / (case["id"] + ".json")).open("x", encoding="utf-8") as out:
                    json.dump(cards, out, ensure_ascii=False, indent=2)
                grade = cloud.grade_distillation(case, cards)
            except Exception as error:
                grade = {"passed": False, "code": cloud.sanitized_error(error)}
            report["cases"].append({"case": case["id"], **grade})
        report["passed"] = all(row["passed"] for row in report["cases"])
        report["status"] = "live-evaluation"
    except Exception as error:
        report["status"] = "not-executed" if client is None else "interrupted"
        report["code"] = (cloud.sanitized_error(error) if isinstance(error, cloud.CloudError)
                          else "HOLDOUT_PROTOCOL_OR_LOCAL_STATE_INVALID")
    if client:
        report.update(cloud_calls=client.attempted > 0, requests_attempted=client.attempted,
                      requests_successful=client.successful, usage=client.usage)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--confirm-cloud-synthetic-calls", action="store_true")
    args = parser.parse_args()
    if args.freeze:
        if args.confirm_cloud_synthetic_calls:
            parser.error("Freeze and execution must be separate steps")
        freeze()
        print("HOLDOUT_FROZEN_NO_NETWORK")
        return 0
    result = run(args.confirm_cloud_synthetic_calls)
    if args.confirm_cloud_synthetic_calls and result["cloud_calls"]:
        with REPORT.open("x", encoding="utf-8") as output:
            json.dump(result, output, indent=2)
            output.write("\n")
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] or result["status"] == "preflight-only" else 1


if __name__ == "__main__":
    raise SystemExit(main())
