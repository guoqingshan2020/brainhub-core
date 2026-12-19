"""Explicit synthetic-only generation/embedding baseline; sanitized report, no payloads."""

import argparse
import json
import time

from brainhub.platform.local_model import LocalModel, TRANSIENT_MODEL_ERRORS
from brainhub.platform.model_quality import SUITE, evaluate_distillation, evaluate_embeddings
from brainhub.worker.processing import ProcessingError

SAFE_ERRORS = TRANSIENT_MODEL_ERRORS | {
    "LOCAL_MODEL_AUTH_REQUIRED",
    "LOCAL_MODEL_API_NOT_IMPLEMENTED",
    "LOCAL_MODEL_ACCESS_DENIED",
    "LOCAL_MODEL_REQUEST_REJECTED",
    "LOCAL_MODEL_OR_API_NOT_FOUND",
    "REMOTE_OR_UNVERIFIED_MODEL_FORBIDDEN",
    "MODEL_EVIDENCE_OR_SCHEMA_INVALID",
    "DISTILLATION_MODEL_CHANGED",
    "EMBEDDING_MODEL_CHANGED",
    "INVALID_EMBEDDING",
    "LOCAL_EMBEDDING_NOT_READY",
}


def run(suite="all", generation_factory=LocalModel, embedding_factory=None):
    results = {}
    for name in ("distillation", "embedding"):
        if suite not in ("all", name):
            continue
        started = time.monotonic()
        try:
            if name == "distillation":
                result = evaluate_distillation(generation_factory)
            else:
                if embedding_factory is None:
                    from brainhub.platform.embedding import configured_embedding

                    embedding_factory = configured_embedding
                result = evaluate_embeddings(embedding_factory())
        except ProcessingError as error:
            code = str(error) if str(error) in SAFE_ERRORS else "MODEL_QUALITY_CHECK_FAILED"
            result = {"passed": False, "code": code}
        except Exception:
            result = {"passed": False, "code": "MODEL_QUALITY_CHECK_FAILED"}
        results[name] = {**result, "elapsed_seconds": round(time.monotonic() - started, 3)}
    return {
        "suite": SUITE,
        "passed": bool(results) and all(r["passed"] for r in results.values()),
        "results": results,
        "business_data_used": False,
        "cloud_calls": False,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm-synthetic-model-calls", action="store_true")
    parser.add_argument("--suite", choices=("all", "distillation", "embedding"), default="all")
    args = parser.parse_args()
    if not args.confirm_synthetic_model_calls:
        parser.error("Explicit synthetic-only model call confirmation required")
    result = run(args.suite)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
