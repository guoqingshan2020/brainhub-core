"""Pure processing, storage and bundle tests: only synthetic content."""

import hashlib
import io
import json
import zipfile
from uuid import uuid4

import pytest

from brainhub.platform.exporting import archive_bundle, render_bundle
from brainhub.platform.storage import LocalStorage, S3Storage
from brainhub.worker.processing import ProcessingError, parse_source, prepare_candidates


def source(storage, data, filename):
    target = storage.create_upload_target("w", "b", "u", filename)
    digest = storage.put_bytes(target.object_key, data)
    return {"id": uuid4(), "object_key": target.object_key, "sha256": digest, "filename": filename}


def test_parse_markdown_exact_source_locations_and_candidates(tmp_path):
    storage = LocalStorage(tmp_path)
    file = source(storage, b"# Chapter one\n\nPractice develops skill.\n", "fixture.md")
    parsed, chunks = parse_source(storage, file)
    assert parsed["parser_version"]
    assert chunks[0]["locator"]["heading_path"] == ["Chapter one"]
    assert chunks[0]["text"] == "Practice develops skill."
    candidates = prepare_candidates([{"id": uuid4(), "content": chunks[0]["text"]}])
    assert candidates[0]["quote"] == candidates[0]["body"]
    assert candidates[0]["method"] == "local-extractive-v1"
    with pytest.raises(ProcessingError):
        parse_source(storage, {**file, "sha256": "0" * 64})
    with pytest.raises(ProcessingError):
        prepare_candidates([])


def test_parse_real_synthetic_pdf_and_docx(tmp_path):
    fitz = pytest.importorskip("fitz")
    docx = pytest.importorskip("docx")
    storage = LocalStorage(tmp_path / "objects")
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "Synthetic book. Evidence is traceable.")
    data = pdf.tobytes()
    pdf.close()
    _, chunks = parse_source(storage, source(storage, data, "fixture.pdf"))
    assert chunks[0]["locator"]["page_start"] == 1
    document = docx.Document()
    document.add_heading("Synthetic chapter", 1)
    document.add_paragraph("Fictional paragraph for verification.")
    output = io.BytesIO()
    document.save(output)
    _, chunks = parse_source(storage, source(storage, output.getvalue(), "fixture.docx"))
    assert "Fictional paragraph" in chunks[0]["text"]


class FakeS3:
    def __init__(self):
        self.objects = {}

    def put_object(self, **kwargs):
        self.objects[(kwargs["Bucket"], kwargs["Key"])] = kwargs["Body"]

    def get_object(self, **kwargs):
        return {"Body": io.BytesIO(self.objects[(kwargs["Bucket"], kwargs["Key"])])}

    def delete_object(self, **kwargs):
        self.objects.pop((kwargs["Bucket"], kwargs["Key"]), None)


def test_s3_private_roundtrip_and_promotion():
    storage = S3Storage(FakeS3(), "private-fixtures")
    target = storage.create_upload_target("w", "b", "u", "fixture.txt")
    storage.put_bytes(target.object_key, b"fixture")
    assert storage.head(target.object_key)["sha256"] == hashlib.sha256(b"fixture").hexdigest()
    promoted = storage.promote(target.object_key)
    assert "/objects/" in promoted and storage.read_bytes(promoted) == b"fixture"
    storage.delete(target.object_key)
    assert storage.read_bytes(promoted) == b"fixture"


def test_bundle_manifest_and_local_archive(tmp_path):
    export = {"revision_id": str(uuid4()), "markdown": "# Fixture\n\nSynthetic body.\n"}
    bundle = render_bundle(export)
    with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
        assert set(archive.namelist()) == {"card.md", "manifest.json"}
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["files"]["card.md"] == hashlib.sha256(archive.read("card.md")).hexdigest()
    result = archive_bundle(export, tmp_path)
    assert (tmp_path / (result["bundle_sha256"] + ".zip")).exists()


def test_archive_cli_rejects_vault_and_descendants(tmp_path):
    import runpy
    from pathlib import Path

    validate = runpy.run_path(
        str(Path(__file__).resolve().parents[2] / "scripts" / "stage_local_archive.py")
    )["archive_root"]
    vault = tmp_path / "live-vault"
    for path in (vault, vault / "exports", vault / "a" / ".." / "exports"):
        with pytest.raises(ValueError, match="live Vault tree"):
            validate(path, vault)
    assert validate(tmp_path / "archive", vault) == (tmp_path / "archive").resolve()


def test_bundle_is_reproducible_and_metadata_cannot_add_paths():
    export = {"revision_id": "fictional", "markdown": "# Fixture", "filename": "../../private"}
    assert render_bundle(export) == render_bundle(export)
    with zipfile.ZipFile(io.BytesIO(render_bundle(export))) as archive:
        assert archive.namelist() == ["card.md", "manifest.json"]
        assert all(item.date_time == (1980, 1, 1, 0, 0, 0) for item in archive.infolist())
