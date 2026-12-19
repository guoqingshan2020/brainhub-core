"""Identity-fenced, rate-limited local MinIO recovery. Never kills a process."""

import argparse
from contextlib import redirect_stdout
import hashlib
import io
import json
import math
import os
from pathlib import Path
import socket
import sys
import time
import urllib.request

from brainhub.platform.local_model import NoRedirect
from brainhub.platform.native_minio import (
    ServiceRefusal,
    atomic_json,
    lifecycle_lock,
    query_process,
    validate_record,
)

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / ".local" / "services"


def local_json(path):
    if (
        path.is_symlink()
        or path.resolve().parent != path.parent.resolve()
        or path.stat().st_size > 16384
    ):
        raise ServiceRefusal("SERVICE_STATE_INVALID")
    return json.loads(path.read_text(encoding="utf-8"))


def readiness():
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open("http://127.0.0.1:19000/minio/health/ready", timeout=3) as response:
            return response.status == 200
    except Exception:
        return False


def ports_free():
    try:
        for port in (19000, 19001):
            with socket.socket() as probe:
                if os.name == "nt":
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                probe.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False


def evaluate(directory, binary, *, recover=False, launch=None):
    """Caller holds lifecycle lock. Tests inject only process/health/launch functions."""
    if (directory / "minio-maintenance").exists():
        return "maintenance"
    data = directory / "minio-data"
    if not data.is_dir() or data.resolve() != directory.resolve() / "minio-data":
        raise ServiceRefusal("SERVICE_DATA_INVALID")
    record = local_json(directory / "minio-process.json")
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    # Validate stored paths/hash before querying even a PID from the handle.
    validate_record(record, directory, binary, digest, None)
    process = query_process(record["pid"])
    validate_record(record, directory, binary, digest, process)
    if process is not None:
        return "healthy" if readiness() else "SERVICE_RUNNING_NOT_READY"
    if not recover:
        return "SERVICE_STOPPED"
    if not ports_free():
        raise ServiceRefusal("SERVICE_PORT_CONFLICT")
    for name in ("minio_user", "minio_password"):
        path = directory / name
        if (
            not path.is_file()
            or path.is_symlink()
            or path.resolve().parent != directory.resolve()
            or not path.stat().st_size
        ):
            raise ServiceRefusal("SERVICE_CREDENTIAL_FILES_REQUIRED")
    now = time.time()
    attempts_path = directory / "minio-recovery-attempts.json"
    attempts = local_json(attempts_path) if attempts_path.exists() else []
    if not isinstance(attempts, list) or any(
        type(x) not in {float, int} or not math.isfinite(x) or x < 0 or x > now + 5
        for x in attempts
    ):
        raise ServiceRefusal("SERVICE_STATE_INVALID")
    attempts = [x for x in attempts if x > now - 900]
    if len(attempts) >= 3 or (attempts and now - max(attempts) < 60):
        raise ServiceRefusal("SERVICE_RECOVERY_RATE_LIMITED")
    # Reserve before starting; failed launches still consume an attempt.
    atomic_json(attempts_path, attempts + [now])
    try:
        if launch is None or launch(binary) != 0:
            raise ValueError("failed")
        updated = local_json(directory / "minio-process.json")
        process = query_process(updated["pid"])
        if process is None:
            raise ValueError("process exited")
        validate_record(updated, directory, binary, digest, process)
        # A successful launcher response alone is not proof that a process survived.
        if not readiness():
            raise ValueError("not ready")
    except Exception:
        raise ServiceRefusal("SERVICE_RECOVERY_FAILED") from None
    return "recovered"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--confirm-brainhub-only", action="store_true")
    parser.add_argument("--recover", action="store_true")
    args = parser.parse_args()
    if not args.confirm_brainhub_only or os.name != "nt":
        parser.error("Windows and explicit BrainHub confirmation required")
    import start_native_minio as launcher

    def launch(binary):
        with redirect_stdout(io.StringIO()):
            return launcher.start(binary)

    try:
        if DIRECTORY.resolve() != ROOT / ".local" / "services":
            raise ServiceRefusal("SERVICE_DATA_INVALID")
        with lifecycle_lock(DIRECTORY):
            try:
                status = evaluate(
                    DIRECTORY,
                    args.binary.resolve(strict=True),
                    recover=args.recover,
                    launch=launch,
                )
            except ServiceRefusal as error:
                status = str(error)
            except Exception:
                status = "SERVICE_CHECK_FAILED"
            atomic_json(
                DIRECTORY / "minio-guard-status.json",
                {"status": status, "checked_at_epoch": time.time()},
            )
    except ServiceRefusal as error:
        status = str(error)
    except Exception:
        status = "SERVICE_CHECK_FAILED"
    if sys.stdout is not None:
        print(json.dumps({"service": "minio", "status": status}))
    return 0 if status in {"healthy", "recovered", "maintenance"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
