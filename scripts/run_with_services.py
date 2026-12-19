"""Apply ignored server-only service configuration to an explicit child command."""

import argparse
import os
from pathlib import Path
import subprocess

ALLOWED = {
    "BRAINHUB_EMBEDDING_BACKEND",
    "BRAINHUB_EMBEDDING_MODEL",
    "BRAINHUB_EMBEDDING_MODEL_DIR",
    "BRAINHUB_LOCAL_MODEL_URL",
    "BRAINHUB_LOCAL_MODEL_APPROVED_ORIGIN",
    "BRAINHUB_LOCAL_MODEL",
    "BRAINHUB_LOCAL_MODEL_DISABLE_THINKING",
    "BRAINHUB_LOCAL_MODEL_OUTPUT_MODE",
    "BRAINHUB_DISTILLATION_BACKEND",
    "BRAINHUB_AV_MODE",
    "BRAINHUB_CLAMD_HOST",
    "BRAINHUB_CLAMD_PORT",
    "BRAINHUB_S3_ENDPOINT",
    "BRAINHUB_S3_BUCKET",
    "BRAINHUB_S3_ACCESS_KEY_FILE",
    "BRAINHUB_S3_SECRET_KEY_FILE",
    "BRAINHUB_STORAGE_BACKEND",
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        parser.error("An explicit child command is required")
    root = Path(__file__).resolve().parents[1]
    path = root / ".local" / "services" / "runtime.env"
    env = os.environ.copy()
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        key, value = line.split("=", 1)
        if key not in ALLOWED:
            raise ValueError("UNSUPPORTED_SERVICE_SETTING")
        env[key] = value
    return subprocess.run(command, cwd=root, env=env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
