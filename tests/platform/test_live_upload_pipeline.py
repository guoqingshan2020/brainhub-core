"""Opt-in HTTP upload/real scanner/scoped MinIO/disposable PostgreSQL acceptance."""

import hashlib
import os
import socket
from uuid import UUID

import pytest

from test_postgres import login, pg as disposable_database  # noqa: F401

pytestmark = [pytest.mark.postgres, pytest.mark.live_services]


@pytest.fixture(autouse=True)
def explicit_pipeline_opt_in():
    if os.environ.get("BRAINHUB_TEST_LIVE_UPLOADS") != "1":
        pytest.skip("explicit synthetic live upload acceptance not enabled")
    if os.environ.get("BRAINHUB_STORAGE_BACKEND") != "s3":
        pytest.fail("scoped local MinIO configuration required")


def test_http_upload_real_scan_storage_and_isolation(request, monkeypatch):
    from brainhub.platform.storage import S3Storage, configured_storage
    from brainhub.worker.runtime import TaskWorker

    pg = request.getfixturevalue("disposable_database")
    monkeypatch.setenv("BRAINHUB_AV_MODE", "required")
    storage = configured_storage()
    assert isinstance(storage, S3Storage)
    client = pg.client()
    headers, _ = login(client)
    other, _ = login(client, "fixture_beta")
    wid = pg.first["workspace_id"]
    prefix = f"workspaces/{wid}/"
    base = f"/api/v1/workspaces/{wid}"
    keys = set()

    def upload(payload):
        book = client.post(base + "/books", headers=headers, json={"title": "Synthetic scan book"})
        assert book.status_code == 200
        bid = book.json()["data"]["id"]
        response = client.post(
            base + f"/books/{bid}/uploads",
            headers=headers,
            json={
                "filename": "synthetic.txt",
                "content_type": "text/plain",
                "expected_size": len(payload),
                "expected_sha256": hashlib.sha256(payload).hexdigest(),
            },
        )
        assert response.status_code == 200
        uid = response.json()["data"]["id"]
        key = pg.execute(
            "SELECT object_key FROM brainhub.upload_sessions WHERE id=%s", (UUID(uid),)
        )[0][0]
        assert key.startswith(prefix)
        keys.update({key, key.replace("/uploads/", "/objects/", 1)})
        path = base + f"/uploads/{uid}"
        assert client.put(path + "/content", headers=headers, content=payload).status_code == 200
        assert storage.read_bytes(key) == payload
        for method, suffix, kwargs in (
            (client.get, "", {}),
            (client.put, "/content", {"content": payload}),
            (client.post, "/complete", {"json": {}}),
        ):
            assert method(path + suffix, headers=other, **kwargs).status_code == 404
        return bid, path, key

    def assert_blocked(bid, path, key):
        response = client.post(path + "/complete", headers=headers, json={})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "QUARANTINE_FAILED"
        assert client.get(path, headers=headers).json()["data"]["status"] == "verifying"
        assert pg.execute(
            "SELECT count(*) FROM brainhub.book_files WHERE book_id=%s", (UUID(bid),)
        ) == [(0,)]
        task = client.post(base + f"/books/{bid}/parse", headers=headers, json={"payload": {}})
        assert task.status_code == 409
        assert task.json()["error"]["code"] == "VERIFIED_SOURCE_REQUIRED"
        promoted = key.replace("/uploads/", "/objects/", 1)
        listing = storage.client.list_objects_v2(Bucket=storage.bucket, Prefix=promoted)
        assert listing.get("KeyCount", 0) == 0

    try:
        clean = b"A fictional learner practices recalling ideas and checks feedback."
        bid, path, key = upload(clean)
        response = client.post(path + "/complete", headers=headers, json={})
        assert response.status_code == 200
        completed = response.json()["data"]
        assert completed["validation"] == "clamav+structural-v1"
        assert completed["sha256"] == hashlib.sha256(clean).hexdigest()
        report, promoted = pg.execute(
            "SELECT scan_report,object_key FROM brainhub.book_files WHERE id=%s",
            (UUID(completed["file_id"]),),
        )[0]
        assert report["status"] == "clean" and report["engine"].startswith("ClamAV ")
        assert report["database_version"].isdigit() and report["signature_date"]
        assert promoted == key.replace("/uploads/", "/objects/", 1)
        assert storage.read_bytes(promoted) == clean
        replay = client.post(path + "/complete", headers=headers, json={})
        assert replay.json()["data"]["file_id"] == completed["file_id"]
        task = client.post(base + f"/books/{bid}/parse", headers=headers, json={"payload": {}})
        assert task.status_code == 200
        assert TaskWorker(pg.worker_dsn, storage=storage).run_once() == "succeeded"
        assert pg.execute("SELECT count(*) FROM brainhub.parsed_documents") == [(1,)]
        assert pg.execute("SELECT count(*) FROM brainhub.knowledge_revisions") == [(0,)]

        # Standard harmless test signature, assembled only in memory; no real malware.
        eicar = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
        assert_blocked(*upload(eicar))

        # A bound but non-listening loopback socket guarantees an unavailable scanner
        # without stopping or altering the actual shared scanner service.
        with socket.socket() as unavailable:
            unavailable.bind(("127.0.0.1", 0))
            monkeypatch.setenv("BRAINHUB_CLAMD_PORT", str(unavailable.getsockname()[1]))
            assert_blocked(*upload(b"Fictional unavailable scanner acceptance."))
        assert pg.execute("SELECT count(*) FROM brainhub.book_files") == [(1,)]
    finally:
        # Only this generated workspace's explicitly recorded synthetic keys.
        failures = 0
        for key in keys:
            assert key.startswith(prefix)
            try:
                storage.delete(key)
            except Exception:
                failures += 1
        assert failures == 0, "Synthetic object cleanup incomplete; details redacted"
        if keys:
            remaining = storage.client.list_objects_v2(Bucket=storage.bucket, Prefix=prefix)
            assert remaining.get("KeyCount", 0) == 0, "Synthetic workspace objects remain"
