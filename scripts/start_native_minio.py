"""Start only BrainHub's private Windows MinIO, never reference-project data.

Credentials stay in ACL-protected ignored files/environment, never argv or output.
This launcher does not switch the running business API's storage backend.
"""

import argparse
import hashlib
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time
import urllib.request

from brainhub.platform.native_minio import atomic_json, lifecycle_lock
from brainhub.platform.local_model import NoRedirect

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / ".local" / "services"


def protect(directory):
    directory.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        directory.chmod(0o700)
        return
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
    import re

    if not re.fullmatch(r"S-1-[0-9-]+", sid):
        raise RuntimeError("LOCAL_IDENTITY_UNAVAILABLE")
    subprocess.run(
        ["icacls", str(directory), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F"],
        capture_output=True,
        check=True,
    )


def secret_file(name, prefix=""):
    path = DIRECTORY / name
    if not path.exists():
        with path.open("x", encoding="ascii") as stream:
            stream.write(prefix + secrets.token_hex(24))
        if os.name != "nt":
            path.chmod(0o600)
    return path.read_text(encoding="ascii").strip()


def service_environment():
    # The service never needs caller DB, registry or model credentials.
    allowed = {
        "systemroot",
        "windir",
        "path",
        "pathext",
        "temp",
        "tmp",
        "userprofile",
        "homedrive",
        "homepath",
        "programdata",
        "localappdata",
        "appdata",
        "comspec",
        "processor_architecture",
        "number_of_processors",
    }
    return {key: value for key, value in os.environ.items() if key.lower() in allowed}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--confirm-brainhub-only", action="store_true")
    args = parser.parse_args()
    if not args.confirm_brainhub_only or os.name != "nt":
        parser.error("Windows and --confirm-brainhub-only required")
    binary = args.binary.resolve(strict=True)
    protect(DIRECTORY)
    with lifecycle_lock(DIRECTORY):
        result = start(binary)
        (DIRECTORY / "minio-maintenance").unlink(missing_ok=True)
        return result


def start(binary):
    # Refuse any occupied port, even if it appears to belong to MinIO.
    for port in (19000, 19001):
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind(("127.0.0.1", port))
    data = DIRECTORY / "minio-data"
    data.mkdir(exist_ok=True)
    if data.is_symlink() or data.resolve().parent != DIRECTORY.resolve():
        raise RuntimeError("DATA_DIRECTORY_ESCAPE")
    env = service_environment()
    env.update(
        MINIO_ROOT_USER=secret_file("minio_user", "bh-"),
        MINIO_ROOT_PASSWORD=secret_file("minio_password"),
        MINIO_UPDATE="off",
        MINIO_BROWSER="on",
    )
    with (
        (DIRECTORY / "minio.stdout.log").open("ab") as out,
        (DIRECTORY / "minio.stderr.log").open("ab") as err,
    ):
        process = subprocess.Popen(
            [
                str(binary),
                "server",
                str(data),
                "--address",
                "127.0.0.1:19000",
                "--console-address",
                "127.0.0.1:19001",
            ],
            cwd=ROOT,
            env=env,
            stdout=out,
            stderr=err,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    # Record identity, not credentials; stop operations must validate this handle.
    record = {
        "pid": process.pid,
        "binary": str(binary),
        "data": str(data),
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "started_at_epoch": time.time(),
    }
    atomic_json(DIRECTORY / "minio-process.json", record)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    for _ in range(40):
        if process.poll() is not None:
            raise RuntimeError("MINIO_EXITED_DIAGNOSTICS_LOCAL_ONLY")
        try:
            with opener.open("http://127.0.0.1:19000/minio/health/live", timeout=2) as response:
                if response.status == 200:
                    print("BrainHub MinIO healthy: loopback API 19000, console 19001.")
                    print("Dedicated ignored data/secrets; root account is bootstrap/test only.")
                    return 0
        except OSError:
            time.sleep(0.5)
    raise RuntimeError("MINIO_START_TIMEOUT_HANDLE_PRESERVED")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        print("MINIO_START_FAILED: inspect protected local state; no secrets printed.")
        raise SystemExit(1) from None
