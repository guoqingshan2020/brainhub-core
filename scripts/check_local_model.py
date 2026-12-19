"""Explicit synthetic-only model contract check. Never prints source or candidates."""

import argparse
import json
import time
from uuid import uuid4

from brainhub.platform.local_model import LocalModel, TRANSIENT_MODEL_ERRORS
from brainhub.worker.processing import ProcessingError

CASES = (
    (
        "retrieval-en",
        "A fictional learner recalls ideas without looking at notes. Immediate feedback identifies mistakes. Repeating retrieval over several days improves retention.",
    ),
    (
        "retrieval-zh",
        "虚构学习者先合上笔记回忆概念，再对照答案检查错误。将练习分散到不同日期，有助于减少集中练习带来的疲劳。以上内容仅用于虚构样本验收。",
    ),
)
SAFE_ERROR_CODES = TRANSIENT_MODEL_ERRORS | {
    "LOCAL_MODEL_PATH_FORBIDDEN",
    "LOCAL_MODEL_RESPONSE_LIMIT",
    "LOCAL_MODEL_REQUEST_REJECTED",
    "LOCAL_MODEL_AUTH_REQUIRED",
    "LOCAL_MODEL_API_NOT_IMPLEMENTED",
    "LOCAL_MODEL_ACCESS_DENIED",
    "LOCAL_MODEL_OR_API_NOT_FOUND",
    "REMOTE_OR_UNVERIFIED_MODEL_FORBIDDEN",
    "PARSE_REQUIRED",
    "MODEL_BATCH_INPUT_LIMIT",
    "MODEL_EVIDENCE_OR_SCHEMA_INVALID",
    "MODEL_SYNTHETIC_CONTRACT_FAILED",
    "DISTILLATION_MODEL_CHANGED",
}


def evaluate(factory=LocalModel):
    results, identity = [], None
    for name, content in CASES:
        started = time.monotonic()
        try:
            candidates = factory().distill([{"id": uuid4(), "content": content}])
            if not candidates or not all(
                c["quote"] in content
                and c["body"].strip() != c["quote"].strip()
                and c.get("model_fingerprint")
                and c.get("method") == "local-ollama-v1"
                for c in candidates
            ):
                raise ProcessingError("MODEL_SYNTHETIC_CONTRACT_FAILED")
            current = tuple(
                candidates[0].get(k) for k in ("model", "model_fingerprint", "prompt_version")
            )
            if identity is not None and current != identity:
                raise ProcessingError("DISTILLATION_MODEL_CHANGED")
            identity = current
            results.append(
                {
                    "case": name,
                    "status": "passed",
                    "candidates": len(candidates),
                    "prompt_tokens": candidates[0]["prompt_tokens"],
                    "completion_tokens": candidates[0]["completion_tokens"],
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                }
            )
        except ProcessingError as error:
            code = str(error)
            if code not in SAFE_ERROR_CODES:
                code = "MODEL_EVALUATION_FAILED"
            results.append(
                {
                    "case": name,
                    "status": "failed",
                    "code": code,
                    "retryable": code in TRANSIENT_MODEL_ERRORS,
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                }
            )
            break
        except Exception:
            results.append({"case": name, "status": "failed", "code": "MODEL_EVALUATION_FAILED"})
            break
    passed = len(results) == len(CASES) and all(r["status"] == "passed" for r in results)
    return {
        "suite": "synthetic-model-contract-v1",
        "passed": passed,
        "cases_planned": len(CASES),
        "results": results,
        "semantic_quality": "not-evaluated",
        "business_data_used": False,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm-synthetic-model-calls", action="store_true")
    args = parser.parse_args()
    if not args.confirm_synthetic_model_calls:
        parser.error("Explicit synthetic-only model call confirmation required")
    result = evaluate()
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
