from pathlib import Path

from brainhub.platform.storage import LocalStorage


def test_local_storage_round_trip_and_key_containment(tmp_path: Path):
    storage = LocalStorage(tmp_path)
    target = storage.create_upload_target("w", "b", "u", "book.pdf")
    digest = storage.put_bytes(target.object_key, b"fixture")
    head = storage.head(target.object_key)
    assert head["size_bytes"] == 7
    assert head["sha256"] == digest
    storage.delete(target.object_key)
    try:
        storage.head(target.object_key)
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("deleted object still exists")


def test_local_storage_rejects_path_escape(tmp_path: Path):
    storage = LocalStorage(tmp_path)
    try:
        storage.put_bytes("../outside", b"x")
    except ValueError:
        pass
    else:
        raise AssertionError("path escape was accepted")
