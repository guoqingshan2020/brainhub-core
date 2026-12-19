"""Private object storage; server-owned keys, bounded reads and immutable promotion."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

MAX_OBJECT = 32 * 1024 * 1024


@dataclass(frozen=True)
class UploadTarget:
    object_key: str
    upload_url: str


class Storage:
    def create_upload_target(self, workspace_id, book_id, upload_id, filename):
        key = f"workspaces/{workspace_id}/books/{book_id}/uploads/{upload_id}/{uuid4().hex}"
        return UploadTarget(key, "")

    def put_bytes(self, object_key, data):
        raise NotImplementedError

    def read_bytes(self, object_key):
        raise NotImplementedError

    def head(self, object_key):
        data = self.read_bytes(object_key)
        return {"size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}

    def delete(self, object_key):
        raise NotImplementedError

    def quarantine(self, object_key):
        return self._copy(object_key, object_key.replace("/uploads/", "/quarantine/", 1))

    def promote(self, object_key):
        # Keep original until a separately authorized cleanup job removes it.
        return self._copy(object_key, object_key.replace("/uploads/", "/objects/", 1))

    def _copy(self, source, target):
        if source == target:
            raise ValueError("object cannot be promoted from this namespace")
        self.put_bytes(target, self.read_bytes(source))
        return target


class LocalStorage(Storage):
    def __init__(self, root=None):
        self.root = Path(
            root or os.environ.get("BRAINHUB_STORAGE_PATH", "/tmp/brainhub-storage")
        ).resolve()
        if os.name == "nt" and not str(self.root).startswith("\\\\?\\"):
            self.root = Path("\\\\?\\" + str(self.root))
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key):
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise ValueError("invalid object key")
        return path

    def put_bytes(self, object_key, data):
        if not data or len(data) > MAX_OBJECT:
            raise ValueError("object size limit")
        path = self._path(object_key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
        try:
            with temporary.open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        return hashlib.sha256(data).hexdigest()

    def read_bytes(self, object_key):
        with self._path(object_key).open("rb") as stream:
            data = stream.read(MAX_OBJECT + 1)
        if len(data) > MAX_OBJECT:
            raise ValueError("object size limit")
        return data

    def delete(self, object_key):
        self._path(object_key).unlink(missing_ok=True)


class S3Storage(Storage):
    """S3/MinIO private bucket adapter, injectable SDK client for offline tests.

    No public URLs or bucket policy changes. Credentials use the SDK's server-side
    provider chain, never client request fields. Multipart uploads are not enabled.
    """

    def __init__(self, client, bucket):
        if not bucket:
            raise ValueError("private bucket required")
        self.client, self.bucket = client, bucket

    def put_bytes(self, object_key, data):
        if not data or len(data) > MAX_OBJECT:
            raise ValueError("object size limit")
        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=object_key,
                Body=data,
                ContentType="application/octet-stream",
            )
        except Exception:
            raise RuntimeError("PRIVATE_OBJECT_WRITE_UNAVAILABLE") from None
        return hashlib.sha256(data).hexdigest()

    def read_bytes(self, object_key):
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=object_key)
            stream = response["Body"]
            try:
                data = stream.read(MAX_OBJECT + 1)
            finally:
                stream.close()
        except Exception:
            raise RuntimeError("PRIVATE_OBJECT_READ_UNAVAILABLE") from None
        if len(data) > MAX_OBJECT:
            raise ValueError("object size limit")
        return data

    def delete(self, object_key):
        try:
            self.client.delete_object(Bucket=self.bucket, Key=object_key)
        except Exception:
            raise RuntimeError("PRIVATE_OBJECT_DELETE_UNAVAILABLE") from None


def s3_origin_guard(endpoint):
    from urllib.parse import urlsplit

    expected = urlsplit(endpoint)
    origin = (
        expected.scheme,
        expected.hostname,
        expected.port or (443 if expected.scheme == "https" else 80),
    )

    def guard(request, **kwargs):
        actual = urlsplit(request.url)
        if (
            actual.scheme,
            actual.hostname,
            actual.port or (443 if actual.scheme == "https" else 80),
        ) != origin:
            raise RuntimeError("S3 endpoint redirect prohibited")

    return guard


def configured_storage():
    backend = os.environ.get("BRAINHUB_STORAGE_BACKEND", "local")
    if backend == "local":
        return LocalStorage()
    if backend != "s3":
        raise RuntimeError("unsupported storage backend")
    import ipaddress
    from urllib.parse import urlsplit

    endpoint = os.environ.get("BRAINHUB_S3_ENDPOINT", "")
    url = urlsplit(endpoint)
    try:
        local = ipaddress.ip_address(url.hostname).is_loopback
    except (ValueError, TypeError):
        local = url.hostname == "minio"
    if (
        not local
        or url.scheme not in {"http", "https"}
        or url.path not in {"", "/"}
        or url.username
        or url.password
        or url.query
        or url.fragment
    ):
        raise RuntimeError("Explicit local S3 endpoint required")
    access_path = os.environ.get("BRAINHUB_S3_ACCESS_KEY_FILE")
    secret_path = os.environ.get("BRAINHUB_S3_SECRET_KEY_FILE")
    if not access_path or not secret_path:
        raise RuntimeError("Server-only S3 credential files required")
    try:
        access = Path(access_path).read_text(encoding="utf-8").strip()
        secret = Path(secret_path).read_text(encoding="utf-8").strip()
    except OSError:
        raise RuntimeError("S3 credential configuration unavailable") from None
    if not access or not secret:
        raise RuntimeError("S3 credentials are empty")
    import boto3
    from botocore.config import Config

    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access,
        aws_secret_access_key=secret,
        region_name="us-east-1",
        config=Config(
            proxies={},
            connect_timeout=3,
            read_timeout=15,
            retries={"max_attempts": 2},
            s3={"addressing_style": "path"},
        ),
    )
    client.meta.events.register("before-send.s3", s3_origin_guard(endpoint))
    return S3Storage(client, os.environ.get("BRAINHUB_S3_BUCKET"))
