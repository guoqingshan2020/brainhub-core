"""Read-only storage deployment preflight. No Docker/network calls or credential output."""

import argparse
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
APP = {"minio_app_user", "minio_app_password"}
ADMIN = {"minio_user", "minio_password"}


class PreflightError(ValueError):
    pass


def check_layout(document):
    services = document["services"]
    definitions = document["secrets"]
    for service in services.values():
        if not isinstance(service, dict):
            raise PreflightError("STORAGE_LAYOUT_INVALID")
    for name in ("api", "worker"):
        service = services[name]
        if service.get("secrets") != ["minio_app_user", "minio_app_password"]:
            raise PreflightError("APPLICATION_SECRET_MOUNTS_INVALID")
        expected = {
            "BRAINHUB_S3_ACCESS_KEY_FILE": "/run/secrets/minio_app_user",
            "BRAINHUB_S3_SECRET_KEY_FILE": "/run/secrets/minio_app_password",
            "BRAINHUB_S3_ENDPOINT": "http://minio:9000",
        }
        if any(service["environment"].get(key) != value for key, value in expected.items()):
            raise PreflightError("APPLICATION_STORAGE_CONFIG_INVALID")
    for name, service in services.items():
        if name != "minio" and any(
            (secret if isinstance(secret, str) else secret.get("source")) in ADMIN
            for secret in service.get("secrets", [])
        ):
            raise PreflightError("ADMIN_SECRET_EXPOSED_TO_APPLICATION")
    minio = services["minio"]
    if minio.get("secrets") != ["minio_user", "minio_password"] or any(
        minio["environment"].get(key) != value
        for key, value in {
            "MINIO_ROOT_USER_FILE": "/run/secrets/minio_user",
            "MINIO_ROOT_PASSWORD_FILE": "/run/secrets/minio_password",
        }.items()
    ):
        raise PreflightError("ADMIN_STORAGE_CONFIG_INVALID")
    for name in APP | ADMIN:
        if definitions.get(name) != {"file": "../.local/services/" + name}:
            raise PreflightError("STORAGE_SECRET_SOURCE_INVALID")


def check_files(directory):
    # Only equality/shape checks. This does not prove IAM, ACLs, endpoint identity or availability.
    values, paths = {}, []
    directory = directory.resolve(strict=True)
    for name in sorted(APP | ADMIN):
        path = directory / name
        resolved = path.resolve(strict=True)
        if (
            path.is_symlink()
            or resolved.parent != directory
            or any(resolved.samefile(previous) for previous in paths)
        ):
            raise PreflightError("STORAGE_SECRET_FILE_ALIAS")
        paths.append(resolved)
        if not path.is_file() or path.stat().st_size > 4096:
            raise PreflightError("STORAGE_SECRET_FILE_INVALID")
        value = path.read_text(encoding="ascii").strip()
        if not value or any(char.isspace() or ord(char) < 33 or ord(char) > 126 for char in value):
            raise PreflightError("STORAGE_SECRET_VALUE_INVALID")
        values[name] = value
    # Refuse duplicated credentials, including accidental swaps between user/password files.
    if len(set(values.values())) != 4:
        raise PreflightError("STORAGE_IDENTITIES_NOT_SEPARATE")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check-secret-files", action="store_true")
    args = parser.parse_args()
    try:
        document = yaml.safe_load(
            (ROOT / "deploy/compose.platform-services.yaml").read_text(encoding="utf-8")
        )
        check_layout(document)
        if args.check_secret_files:
            check_files(ROOT / ".local/services")
    except PreflightError as error:
        print(json.dumps({"ready": False, "code": str(error)}))
        return 1
    except Exception:
        print(json.dumps({"ready": False, "code": "STORAGE_PREFLIGHT_INPUT_INVALID"}))
        return 1
    print(
        json.dumps(
            {
                "ready": True,
                "layout_checked": True,
                "secret_separation_checked": args.check_secret_files,
                "iam_verified": False,
                "container_s3_verified": False,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
