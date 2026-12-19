"""Explicit real HTTP container namespace acceptance, without business API changes."""

import hashlib
import os
from uuid import UUID

import httpx
import pytest

from test_postgres import login, pg as disposable_database  # noqa: F401
from test_service_scripts import load

pytestmark = [pytest.mark.postgres, pytest.mark.live_services]


@pytest.fixture(autouse=True)
def explicit_container_acceptance():
    if os.environ.get("BRAINHUB_TEST_CONTAINER_UPLOADS") != "1":
        pytest.skip("explicit synthetic disposable container acceptance not enabled")


def test_container_http_scan_parse_and_failure_isolation(request):
    pg = request.getfixturevalue("disposable_database")
    module = load("container_upload_acceptance")
    fixture = module.ContainerAcceptance(pg.settings, pg.worker_dsn)
    with fixture.provision():
        exercise_pipeline(pg, fixture)


def exercise_pipeline(pg, fixture, storage=None):
    with httpx.Client(base_url=fixture.url, trust_env=False, timeout=60) as client:
        headers, _ = login(client)
        other, _ = login(client, "fixture_beta")
        base = f"/api/v1/workspaces/{pg.first['workspace_id']}"

        def upload(content):
            book = client.post(
                base + "/books", headers=headers, json={"title": "Fictional container book"}
            )
            assert book.status_code == 200
            bid = book.json()["data"]["id"]
            response = client.post(
                base + f"/books/{bid}/uploads",
                headers=headers,
                json={
                    "filename": "fictional.txt",
                    "content_type": "text/plain",
                    "expected_size": len(content),
                    "expected_sha256": hashlib.sha256(content).hexdigest(),
                },
            )
            assert response.status_code == 200
            path = base + "/uploads/" + response.json()["data"]["id"]
            assert (
                client.put(path + "/content", headers=headers, content=content).status_code == 200
            )
            if storage:
                key = pg.execute(
                    "SELECT object_key FROM brainhub.upload_sessions WHERE id=%s",
                    (UUID(response.json()["data"]["id"]),),
                )[0][0]
                assert storage.read_bytes(key) == content
            assert client.get(path, headers=other).status_code == 404
            assert (
                client.put(
                    path + "/content", headers=other, content=b"Fictional denied replacement."
                ).status_code
                == 404
            )
            assert client.post(path + "/complete", headers=other, json={}).status_code == 404
            return bid, path

        clean = b"Fictional container learner practices recalling concepts with feedback."
        bid, path = upload(clean)
        response = client.post(path + "/complete", headers=headers, json={})
        assert response.status_code == 200
        result = response.json()["data"]
        assert result["validation"] == "clamav+structural-v1"
        assert result["sha256"] == hashlib.sha256(clean).hexdigest()
        if storage:
            key = pg.execute(
                "SELECT object_key FROM brainhub.book_files WHERE id=%s", (UUID(result["file_id"]),)
            )[0][0]
            assert storage.read_bytes(key) == clean
        assert (
            client.post(path + "/complete", headers=headers, json={}).json()["data"]["file_id"]
            == result["file_id"]
        )
        report = pg.execute(
            "SELECT scan_report FROM brainhub.book_files WHERE id=%s",
            (UUID(result["file_id"]),),
        )[0][0]
        assert report["status"] == "clean" and report["engine"].startswith("ClamAV ")
        response = client.post(base + f"/books/{bid}/parse", headers=headers, json={"payload": {}})
        assert response.status_code == 200
        fixture.parse_once()
        assert pg.execute("SELECT count(*) FROM brainhub.parsed_documents") == [(1,)]
        assert pg.execute("SELECT count(*) FROM brainhub.knowledge_revisions") == [(0,)]

        def blocked(content):
            bid, path = upload(content)
            response = client.post(path + "/complete", headers=headers, json={})
            assert (
                response.status_code == 422
                and response.json()["error"]["code"] == "QUARANTINE_FAILED"
            )
            assert client.get(path, headers=headers).json()["data"]["status"] == "verifying"
            if storage:
                uid = UUID(path.rsplit("/", 1)[-1])
                key = pg.execute(
                    "SELECT object_key FROM brainhub.upload_sessions WHERE id=%s", (uid,)
                )[0][0]
                formal = key.replace("/uploads/", "/objects/", 1)
                assert not storage.client.list_objects_v2(Bucket=storage.bucket, Prefix=formal).get(
                    "Contents"
                )
            assert pg.execute(
                "SELECT count(*) FROM brainhub.book_files WHERE book_id=%s", (UUID(bid),)
            ) == [(0,)]
            response = client.post(
                base + f"/books/{bid}/parse", headers=headers, json={"payload": {}}
            )
            assert response.status_code == 409

        eicar = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
        blocked(eicar)
        fixture.stop_test_scanner()
        blocked(b"Fictional unavailable sidecar acceptance.")
        assert pg.execute("SELECT count(*) FROM brainhub.book_files") == [(1,)]
