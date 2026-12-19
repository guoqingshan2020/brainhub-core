"""Opt-in container HTTP/scanner/worker to existing native MinIO over local stdio."""

import os

import pytest

from test_container_upload_pipeline import exercise_pipeline
from test_postgres import pg as disposable_database  # noqa: F401
from test_service_scripts import ROOT

pytestmark = [pytest.mark.postgres, pytest.mark.live_services]


def test_container_pipeline_with_existing_native_minio(request, monkeypatch):
    if os.environ.get("BRAINHUB_TEST_CONTAINER_NATIVE_S3") != "1":
        pytest.skip("explicit native MinIO container acceptance not enabled")
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from container_s3_acceptance import NativeS3Acceptance
    from brainhub.platform.storage import configured_storage

    pg = request.getfixturevalue("disposable_database")
    directory = ROOT / ".local/services"
    for name, value in {
        "BRAINHUB_STORAGE_BACKEND": "s3",
        "BRAINHUB_S3_ENDPOINT": "http://127.0.0.1:19000",
        "BRAINHUB_S3_BUCKET": "brainhub-private",
        "BRAINHUB_S3_ACCESS_KEY_FILE": str(directory / "minio_app_user"),
        "BRAINHUB_S3_SECRET_KEY_FILE": str(directory / "minio_app_password"),
    }.items():
        monkeypatch.setenv(name, value)
    storage = configured_storage()
    prefix = f"workspaces/{pg.first['workspace_id']}/"
    fixture = NativeS3Acceptance(pg.settings, pg.worker_dsn)
    try:
        with fixture.provision():
            exercise_pipeline(pg, fixture, storage)
    finally:
        # Random disposable workspace only. Includes rejected-upload quarantine objects.
        paginator = storage.client.get_paginator("list_objects_v2")
        keys = [
            item["Key"]
            for page in paginator.paginate(Bucket=storage.bucket, Prefix=prefix)
            for item in page.get("Contents", [])
        ]
        for key in keys:
            if not key.startswith(prefix):
                raise RuntimeError("S3_ACCEPTANCE_CLEANUP_PREFIX_INVALID")
            storage.delete(key)
        assert not storage.client.list_objects_v2(Bucket=storage.bucket, Prefix=prefix).get(
            "Contents"
        )
        storage.client.close()
