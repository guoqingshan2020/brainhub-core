"""Opt-in live services: synthetic data only. No image/model downloads, no public endpoints."""

import os
from uuid import uuid4
import pytest

pytestmark = pytest.mark.live_services


@pytest.fixture(autouse=True)
def explicit_opt_in():
    if os.environ.get("BRAINHUB_TEST_LIVE_SERVICES") != "1":
        pytest.skip("explicit live local service acceptance not enabled")


def test_live_local_model_generates_evidence_bound_summary():
    from brainhub.platform.local_model import LocalModel

    chunks = [
        {
            "id": uuid4(),
            "content": "A fictional learner remembers concepts better by recalling them without looking at the notes. Immediate feedback helps identify mistakes. Repeated retrieval over several days improves retention.",
        }
    ]
    candidates = LocalModel().distill(chunks)
    assert candidates and all(c["quote"] in chunks[0]["content"] for c in candidates)
    assert all(c["method"] == "local-ollama-v1" and c["model_fingerprint"] for c in candidates)
    assert any(c["body"] != c["quote"] for c in candidates)


def test_live_clamav_clean_and_eicar_rejection():
    from brainhub.platform.scanning import ClamScanner, ScanRejected

    scanner = ClamScanner(port=int(os.environ.get("BRAINHUB_CLAMD_PORT", "13310")))
    assert scanner.scan(b"Fictional clean document for local acceptance.")["status"] == "clean"
    # Standard harmless antivirus test signature, constructed in memory only.
    signature = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
    with pytest.raises(ScanRejected, match="MALWARE"):
        scanner.scan(signature)


def test_live_minio_private_roundtrip_and_immutable_promotion(monkeypatch):
    pytest.importorskip("boto3")
    from brainhub.platform.storage import configured_storage

    monkeypatch.setenv("BRAINHUB_STORAGE_BACKEND", "s3")
    monkeypatch.setenv("BRAINHUB_S3_BUCKET", "brainhub-test-" + uuid4().hex)
    storage = configured_storage()
    assert storage.bucket.startswith("brainhub-test-")
    client = storage.client
    client.create_bucket(Bucket=storage.bucket)
    keys = []
    try:
        target = storage.create_upload_target(
            "synthetic-workspace", "synthetic-book", str(uuid4()), "fixture.txt"
        )
        keys.append(target.object_key)
        digest = storage.put_bytes(target.object_key, b"Fictional storage acceptance.")
        assert storage.head(target.object_key)["sha256"] == digest
        promoted = storage.promote(target.object_key)
        keys.append(promoted)
        assert storage.read_bytes(promoted) == b"Fictional storage acceptance."
        storage.delete(target.object_key)
        assert storage.read_bytes(promoted) == b"Fictional storage acceptance."
        import urllib.request
        import urllib.error

        url = os.environ["BRAINHUB_S3_ENDPOINT"].rstrip("/") + "/" + storage.bucket + "/" + promoted
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with pytest.raises(urllib.error.HTTPError) as exc:
            opener.open(url, timeout=5)
        assert exc.value.code in {401, 403}
    finally:
        for key in keys:
            client.delete_object(Bucket=storage.bucket, Key=key)
        client.delete_bucket(Bucket=storage.bucket)
