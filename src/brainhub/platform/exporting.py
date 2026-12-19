"""Local-only export bundles. No network, Git writes or Vault authority changes."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import zipfile
from pathlib import Path


def render_bundle(export):
    """Pure in-memory ZIP with fixed paths: no private filesystem/object keys."""
    import io

    markdown = export["markdown"].encode("utf-8")
    manifest = {
        "format": "brainhub-export-v1",
        "revision_id": export["revision_id"],
        "files": {"card.md": hashlib.sha256(markdown).hexdigest()},
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in [
            ("card.md", markdown),
            ("manifest.json", json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode()),
        ]:
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o600 << 16
            archive.writestr(entry, content)
    return output.getvalue()


def archive_bundle(export, root):
    """Explicit separate local staging, NOT a commit/push or production archiver."""
    data = render_bundle(export)
    digest = hashlib.sha256(data).hexdigest()
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    # Only generated digest is used as a path; never a supplied filename or title.
    destination = root / (digest + ".zip")
    descriptor, temporary = tempfile.mkstemp(prefix=".pending-", dir=root)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return {"bundle_sha256": digest, "size_bytes": len(data)}
