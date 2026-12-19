"""Deploy only a dedicated BrainHub scanner from an approved cached image."""

import argparse
import os
from pathlib import Path
import re
import subprocess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm-brainhub-only", action="store_true")
    parser.add_argument("--wsl-distro", default="DevHub-Ubuntu")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    image = os.environ.get("BRAINHUB_CLAMAV_IMAGE", "")
    if args.confirm_brainhub_only and not image:
        image_file = root / ".local" / "services" / "clamav-image.txt"
        if image_file.is_file():
            image = image_file.read_text(encoding="utf-8").strip()
    if not args.confirm_brainhub_only or not re.fullmatch(
        r"(?:[a-zA-Z0-9][a-zA-Z0-9.-]*(?::[0-9]{1,5})?/)?"
        r"[a-z0-9][a-z0-9._/-]*(?::[a-zA-Z0-9._-]+)?@sha256:[0-9a-f]{64}",
        image,
    ):
        parser.error("Explicit confirmation and approved sha256 image required")
    prefix = ["wsl.exe", "-d", args.wsl_distro, "--"]
    translated = subprocess.run(
        prefix + ["wslpath", "-a", root.as_posix()], capture_output=True, text=True, check=True
    ).stdout.strip()
    # No automatic login, registry credential copy, public pull, or daemon reconfiguration.
    result = subprocess.run(
        prefix
        + [
            "env",
            "BRAINHUB_CLAMAV_IMAGE=" + image,
            "docker",
            "compose",
            "--project-name",
            "brainhub-antivirus",
            "--project-directory",
            translated + "/deploy",
            "-f",
            translated + "/deploy/compose.clamav.yaml",
            "up",
            "-d",
            "--pull",
            "never",
        ],
        capture_output=True,
    )
    print(
        "BrainHub scanner started; freshness/EICAR acceptance required."
        if not result.returncode
        else "SCANNER_START_FAILED: approved cached image/configuration required; details redacted."
    )
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
