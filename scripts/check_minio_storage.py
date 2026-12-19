"""Synthetic SDK acceptance using only the configured scoped application identity."""

from uuid import uuid4

from brainhub.platform.storage import S3Storage, configured_storage


def main():
    storage = configured_storage()
    if not isinstance(storage, S3Storage):
        raise RuntimeError("EXPLICIT_S3_CONFIGURATION_REQUIRED")
    target = storage.create_upload_target(
        "synthetic-workspace", "synthetic-book", str(uuid4()), "fixture.txt"
    )
    key, promoted = target.object_key, None
    payload = b"Fictional scoped private object acceptance."
    try:
        digest = storage.put_bytes(key, payload)
        if storage.head(key)["sha256"] != digest:
            raise RuntimeError("OBJECT_DIGEST_MISMATCH")
        promoted = storage.promote(key)
        storage.delete(key)
        if storage.read_bytes(promoted) != payload:
            raise RuntimeError("PROMOTED_OBJECT_MISMATCH")
        print("Scoped application SDK write/head/promote/delete-source/read passed.")
    finally:
        storage.delete(key)
        if promoted:
            storage.delete(promoted)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        print("SCOPED_S3_ACCEPTANCE_FAILED: diagnostics redacted.")
        raise SystemExit(1) from None
