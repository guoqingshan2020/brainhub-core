"""Temporary pure-Python S3 SDK bundle from installed packages; never downloads.

Acceptance tooling only, not a production image or a dependency-lock mechanism.
The fixed allowlist excludes site-packages metadata, native binaries and credentials.
"""

import argparse
from contextlib import contextmanager
import hashlib
import importlib.metadata
import importlib.util
import json
from pathlib import Path
import tempfile

from container_upload_acceptance import ContainerAcceptance, ROOT

PACKAGES = {
    "boto3": "boto3",
    "botocore": "botocore",
    "s3transfer": "s3transfer",
    "jmespath": "jmespath",
    "dateutil": "python-dateutil",
    "urllib3": "urllib3",
    "six": "six",
}
NATIVE_SUFFIXES = {".pyd", ".so", ".dll", ".dylib", ".exe"}


def source_path(name):
    spec = importlib.util.find_spec(name)
    if not spec or not spec.origin:
        raise RuntimeError("OFFLINE_SDK_PACKAGE_MISSING")
    path = Path(spec.origin)
    return path.parent if spec.submodule_search_locations else path


def build_bundle(destination):
    destination = Path(destination)
    destination.mkdir(exist_ok=False)
    manifest = {"packages": {}, "files": {}}
    for name, distribution in PACKAGES.items():
        source = source_path(name)
        manifest["packages"][name] = importlib.metadata.version(distribution)
        if source.is_symlink():
            raise RuntimeError("OFFLINE_SDK_SOURCE_ALIAS")
        package = source.is_dir()
        if not package and name != "six":
            raise RuntimeError("OFFLINE_SDK_PACKAGE_LAYOUT_INVALID")
        candidates = sorted(source.rglob("*")) if package else [source]
        for path in candidates:
            relative = path.relative_to(source) if package else Path("six.py")
            if "__pycache__" in relative.parts or path.suffix == ".pyc":
                continue
            if path.is_symlink():
                raise RuntimeError("OFFLINE_SDK_SOURCE_ALIAS")
            if not path.is_file():
                continue
            if path.suffix.lower() in NATIVE_SUFFIXES:
                raise RuntimeError("OFFLINE_SDK_NATIVE_CODE_REJECTED")
            target_relative = Path(name) / relative if package else relative
            target = destination / target_relative
            target.parent.mkdir(parents=True, exist_ok=True)
            data = path.read_bytes()
            target.write_bytes(data)
            manifest["files"][target_relative.as_posix()] = hashlib.sha256(data).hexdigest()
    (destination / "bundle-manifest.json").write_text(
        json.dumps(manifest, sort_keys=True), encoding="utf-8"
    )
    verify_bundle(destination)
    return manifest


def verify_bundle(directory):
    directory = Path(directory)
    manifest = json.loads((directory / "bundle-manifest.json").read_text(encoding="utf-8"))
    if set(manifest["packages"]) != set(PACKAGES) or not manifest["files"]:
        raise RuntimeError("OFFLINE_SDK_MANIFEST_INVALID")
    expected = set(manifest["files"]) | {"bundle-manifest.json"}
    actual = set()
    for path in directory.rglob("*"):
        if path.is_symlink():
            raise RuntimeError("OFFLINE_SDK_SOURCE_ALIAS")
        if path.is_file():
            actual.add(path.relative_to(directory).as_posix())
    if actual != expected:
        raise RuntimeError("OFFLINE_SDK_CONTENT_MISMATCH")
    for name, digest in manifest["files"].items():
        relative = Path(name)
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or name != relative.as_posix()
            or not (
                (
                    relative.parts[0] in PACKAGES
                    and relative.parts[0] != "six"
                    and len(relative.parts) > 1
                )
                or name == "six.py"
            )
            or relative.suffix.lower() in NATIVE_SUFFIXES | {".pyc"}
            or "__pycache__" in relative.parts
        ):
            raise RuntimeError("OFFLINE_SDK_MANIFEST_INVALID")
        if hashlib.sha256((directory / relative).read_bytes()).hexdigest() != digest:
            raise RuntimeError("OFFLINE_SDK_CONTENT_MISMATCH")


@contextmanager
def temporary_bundle():
    directory = ROOT / ".local/services"
    if not directory.is_dir() or directory.resolve() != directory:
        raise RuntimeError("PROTECTED_LOCAL_DIRECTORY_REQUIRED")
    with tempfile.TemporaryDirectory(prefix="container-sdk-", dir=directory) as temporary:
        target = Path(temporary) / "sdk"
        build_bundle(target)
        yield target


def sdk_mount_args(fixture, directory):
    verify_bundle(directory)
    return ["--mount", f"type=bind,src={fixture.translated(directory)},dst=/offline-sdk,readonly"]


def probe(fixture, directory):
    # Dummy static credentials, no provider-chain discovery or network calls. Exercise
    # model loading/signing, not just imports, to catch absent botocore package data.
    code = (
        "import os;assert os.geteuid()!=0;"
        "import boto3,botocore,s3transfer,jmespath,dateutil,urllib3,six;"
        "from botocore.config import Config;"
        "s=boto3.client('s3',endpoint_url='http://127.0.0.1:9',"
        "aws_access_key_id='fictional',aws_secret_access_key='fictional-only',"
        "region_name='us-east-1',config=Config(proxies={},s3={'addressing_style':'path'}));"
        "u=s.generate_presigned_url('get_object',Params={'Bucket':'fictional','Key':'fixture'},ExpiresIn=60);"
        "assert u.startswith('http://127.0.0.1:9/fictional/fixture?');"
        "assert s.meta.service_model.operation_model('PutObject').name=='PutObject';"
        "assert boto3.__version__ and botocore.__version__;s.close()"
    )
    image = fixture.inspect("deploy-api", "image")["Id"]
    fixture.run(
        fixture.stem + "-sdk",
        "--rm",
        "--network",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges:true",
        "--env",
        "PYTHONPATH=/offline-sdk",
        "--env",
        "PYTHONDONTWRITEBYTECODE=1",
        "--env",
        "AWS_EC2_METADATA_DISABLED=true",
        *sdk_mount_args(fixture, directory),
        "--entrypoint",
        "python",
        image,
        "-c",
        code,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm-local-container-check", action="store_true")
    args = parser.parse_args()
    if not args.confirm_local_container_check:
        parser.error("Explicit local container check confirmation required")
    fixture = ContainerAcceptance(None, None)
    try:
        with temporary_bundle() as directory:
            try:
                probe(fixture, directory)
            finally:
                # Remove owned containers before releasing bind-mounted files, including timeouts.
                fixture.cleanup()
    except Exception:
        print(json.dumps({"ready": False, "code": "OFFLINE_CONTAINER_SDK_CHECK_FAILED"}))
        return 1
    print(
        json.dumps(
            {
                "ready": True,
                "offline_sdk_verified": True,
                "container_s3_verified": False,
                "release_image_verified": False,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
