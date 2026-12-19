"""Prepare local-only service credentials. Never downloads images or exposes secret values."""

import argparse
import os
from pathlib import Path
import re
import secrets
import subprocess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm-local-services", action="store_true")
    parser.add_argument("--start", action="store_true")
    parser.add_argument("--wsl-distro", default="DevHub-Ubuntu")
    args = parser.parse_args()
    if not args.confirm_local_services:
        parser.error("--confirm-local-services required")
    for key in ("BRAINHUB_MINIO_IMAGE", "BRAINHUB_CLAMAV_IMAGE", "BRAINHUB_OLLAMA_IMAGE"):
        if not re.fullmatch(
            r"[a-zA-Z0-9./_-]+(?:\:[a-zA-Z0-9._-]+)?@sha256:[0-9a-f]{64}", os.environ.get(key, "")
        ):
            parser.error("All service images require approved sha256 digests")
    root = Path(__file__).resolve().parents[1]
    directory = root / ".local" / "services"
    directory.mkdir(parents=True, exist_ok=True)
    for name, value in (
        ("minio_user", "bh-local-" + secrets.token_hex(8)),
        ("minio_password", secrets.token_urlsafe(48)),
    ):
        path = directory / name
        if not path.exists():
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="ascii") as stream:
                stream.write(value)
    if os.name == "nt":
        sid = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                "[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        if not re.fullmatch(r"S-1-[0-9-]+", sid):
            raise RuntimeError("Cannot determine local security identity")
        subprocess.run(
            ["icacls", str(directory), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F"],
            capture_output=True,
            check=True,
        )
    print("Local credential files prepared; values redacted; local account-only ACL requested.")
    if args.start:
        # Passing explicit IMAGE values only, not .env DSNs or credentials, across WSL.
        translated = subprocess.run(
            ["wsl.exe", "-d", args.wsl_distro, "--", "wslpath", "-a", str(root)],
            capture_output=True,
            check=True,
            text=True,
        ).stdout.strip()
        images = [
            f"{key}={os.environ[key]}"
            for key in ("BRAINHUB_MINIO_IMAGE", "BRAINHUB_CLAMAV_IMAGE", "BRAINHUB_OLLAMA_IMAGE")
        ]
        result = subprocess.run(
            [
                "wsl.exe",
                "-d",
                args.wsl_distro,
                "--",
                "env",
                *images,
                "docker",
                "compose",
                "--project-name",
                "brainhub-local-services",
                "--project-directory",
                translated + "/deploy",
                "-f",
                translated + "/deploy/compose.local-services.yaml",
                "up",
                "-d",
                "--pull",
                "never",
            ],
            capture_output=True,
        )
        if result.returncode:
            print(
                "Local services failed to start; diagnostics redacted. Images must already be loaded."
            )
            return 1
        print("Local service containers started; run explicit live checks before enabling.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
