"""One-shot, frozen, synthetic-only cloud experiment; no production integration."""

import argparse
import hashlib
import json
from pathlib import Path

from scripts import check_fact_sidecar as sidecar

legacy = sidecar.legacy
cloud = legacy.cloud
ROOT = Path(__file__).resolve().parents[1]
FREEZE = ROOT / "docs/development/cloud-sidecar-2026-12-09-freeze.json"
REPORT = ROOT / "docs/development/cloud-sidecar-2026-12-09.json"
ARTIFACTS = ROOT / ".local/model-quality/cloud-sidecar-2026-12-09"
CASES = (
    {"id": "fabric", "sentences": (
        "本次练习未测量布片的拉伸强度。",
        "只有布片干燥且四角平整时，才开始拼接。",
        "先将布片按宽度分组，再在各组内部按长度排序。",
    ), "protected": (("未测量", "拉伸"), ("只有", "干燥", "且", "平整", "才"),
                     ("先", "宽度", "再", "长度")),
       "ordered": (("先", "宽度", "再", "长度"),)},
    {"id": "bamboo", "sentences": (
        "本次观察未测试竹片的弯曲程度。",
        "弯折三次不一定比弯折两次更柔软。",
        "先将竹片按厚度分组，再在各组内部按宽度排序。",
    ), "protected": (("未测试", "弯曲"), ("三次", "不一定", "两次", "柔软"),
                     ("先", "厚度", "再", "宽度")),
       "ordered": (("先", "厚度", "再", "宽度"),)},
    {"id": "rings", "sentences": (
        "本次记录没有比较不同陶环的重量。",
        "只有陶环干燥且表面平整时，才开始描边。",
        "描边三次不一定比描边两次更清晰。",
    ), "protected": (("没有比较", "重量"), ("只有", "干燥", "且", "平整", "才"),
                     ("三次", "不一定", "两次", "清晰"))},
)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode("utf-8")).hexdigest()


def allowed_payloads():
    result = []
    for case in CASES:
        plan = [{"sentence_id": i, "quote": source}
                for i, source in enumerate(case["sentences"])]
        result.extend((legacy.payload(case), legacy.payload(case, plan)))
    return result


def manifest():
    modules = {"runner": __file__, "sidecar": sidecar.__file__, "legacy": legacy.__file__,
               "constraints": sidecar.constraints.__file__, "transport": cloud.__file__}
    return {"suite": "cloud-fact-sidecar-v1", "date": "2026-12-09",
            "scope": "synthetic-development-not-independent-holdout", "region": "beijing",
            "model": cloud.GENERATION_MODEL, "payload_sha256": list(map(digest, allowed_payloads())),
            "cases_sha256": digest(CASES), "case_ids": [case["id"] for case in CASES],
            "fingerprints": {name: hashlib.sha256(Path(path).read_bytes()).hexdigest()
                             for name, path in modules.items()},
            "max_requests": 6, "max_output_tokens_per_request": 1536,
            "no_retry": True, "no_fallback": True, "business_data_used": False,
            "cloud_calls": False, "human_semantic_review": "pending",
            "automatic_gate": "all original scores pass AND all sidecar statuses match; not acceptance",
            "review_rule": "independently inspect conditions, negation, tense, scope, additions and copy"}


def freeze():
    with FREEZE.open("x", encoding="utf-8") as out:
        json.dump(manifest(), out, indent=2)
        out.write("\n")


class BoundedClient(cloud.Client):
    def __init__(self, region, key):
        super().__init__(region, key)
        self.allowed = set(map(digest, allowed_payloads()))
        self.sent = set()

    def post(self, route, payload):
        identity = digest(payload)
        if (route != "chat/completions" or self.attempted >= 6
                or identity not in self.allowed or identity in self.sent):
            raise cloud.CloudError("CLOUD_REQUEST_LIMIT")
        self.sent.add(identity)  # Do not retry even if the request fails.
        result = super().post(route, payload)
        # Fixed fictional response only; no headers, credentials, response ID or HTTP error body.
        content = result["choices"][0]["message"]["content"]
        with (ARTIFACTS / f"response-{self.attempted}.json").open("x", encoding="utf-8") as out:
            json.dump({"content": content}, out, ensure_ascii=False, indent=2)
        return result


def run(confirmed=False):
    report = {"suite": "cloud-fact-sidecar-v1", "date": "2026-12-09",
              "scope": "synthetic-development-not-independent-holdout",
              "status": "preflight-only", "automatic_checks_passed": False,
              "cloud_calls": False, "business_data_used": False,
              "acceptance": "not-established", "human_semantic_review": "pending",
              "production_quality": "not-evaluated", "requests_attempted": 0,
              "requests_successful": 0, "usage": [], "cases": []}
    client = None
    try:
        frozen = json.loads(FREEZE.read_text(encoding="utf-8"))
        if digest(frozen) != digest(manifest()):
            raise ValueError
        report["protocol_sha256"] = digest(frozen)
        if confirmed and REPORT.exists():
            raise FileExistsError
        key = cloud.load_key()
        report["credentials_present"] = True
        if not confirmed:
            return report
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        with (ARTIFACTS / "consumed.json").open("x", encoding="utf-8") as out:
            json.dump({"protocol_sha256": digest(frozen)}, out)
        client = BoundedClient("beijing", key)
        for case in CASES:
            result = sidecar.evaluate_case(client, case)
            report["cases"].append({"case": case["id"], **result})
        report["legacy_all_passed"] = all(
            row["assessment"] is not None and row["assessment"]["legacy"]["passed"]
            for row in report["cases"])
        report["sidecar_all_matched"] = all(
            row["assessment"] is not None
            and row["assessment"]["sidecar"]["status"] == "supported_constraints_match"
            for row in report["cases"])
        report["automatic_checks_passed"] = report["legacy_all_passed"] and report["sidecar_all_matched"]
        report["status"] = "live-evaluation"
    except Exception as error:
        report["status"] = "not-executed" if client is None else "interrupted"
        report["code"] = (cloud.sanitized_error(error) if isinstance(error, cloud.CloudError)
                          else "SIDECAR_PROTOCOL_OR_LOCAL_STATE_INVALID")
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
        print("SIDECAR_PROTOCOL_FROZEN_NO_NETWORK")
        return 0
    result = run(args.confirm_cloud_synthetic_calls)
    if result["cloud_calls"]:
        with REPORT.open("x", encoding="utf-8") as out:
            json.dump(result, out, indent=2)
            out.write("\n")
    print(json.dumps(result, indent=2))
    return 0 if result["automatic_checks_passed"] or result["status"] == "preflight-only" else 1


if __name__ == "__main__":
    raise SystemExit(main())
