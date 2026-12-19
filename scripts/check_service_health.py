"""Read-only local readiness probes. No credentials, model calls or object writes."""

import argparse
import json
import os
import urllib.request

from brainhub.platform.local_model import NoRedirect
from brainhub.platform.scanning import ClamScanner, ScanRejected

SCAN_CODES = {
    "SCANNER_UNAVAILABLE",
    "SCANNER_SIGNATURES_STALE_OR_INVALID",
    "MALWARE_OR_SCAN_ERROR",
}


def check_clamav():
    try:
        scanner = ClamScanner(
            os.environ.get("BRAINHUB_CLAMD_HOST", "127.0.0.1"),
            os.environ.get("BRAINHUB_CLAMD_PORT", "13310"),
        )
        # VERSION freshness and actual INSTREAM readiness, not PONG alone.
        report = scanner.scan(b"Fictional local scanner readiness probe.")
        return {
            "service": "clamav",
            "ready": True,
            "database_version": report["database_version"],
            "signature_date": report["signature_date"],
        }
    except ScanRejected as error:
        code = str(error) if str(error) in SCAN_CODES else "SCANNER_CHECK_FAILED"
    except Exception:
        code = "SCANNER_CHECK_FAILED"
    return {"service": "clamav", "ready": False, "code": code}


def check_minio():
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        # Fixed dedicated BrainHub loopback listener. Never uses root/application keys.
        with opener.open("http://127.0.0.1:19000/minio/health/ready", timeout=3) as response:
            if response.status != 200:
                raise ValueError("not ready")
        return {"service": "minio", "ready": True}
    except Exception:
        return {"service": "minio", "ready": False, "code": "MINIO_NOT_READY"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--service", choices=("all", "clamav", "minio"), default="all")
    args = parser.parse_args()
    results = []
    if args.service in {"all", "clamav"}:
        results.append(check_clamav())
    if args.service in {"all", "minio"}:
        results.append(check_minio())
    ready = all(item["ready"] for item in results)
    print(json.dumps({"ready": ready, "services": results}, ensure_ascii=True))
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
