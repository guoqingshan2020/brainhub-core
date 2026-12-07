from __future__ import annotations

import subprocess
import zipfile

import pytest

from brainhub.parsers.documents import MAX_FILE, parse_document
from brainhub.parsers.service import parse_file
from brainhub.vault.store import BrainHubError


def test_pdf_page_locators_and_no_invented_printed_pages(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")
    file = tmp_path / "synthetic.pdf"
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "Synthetic first-page evidence.")
    document.new_page().insert_text((72, 72), "Synthetic second-page evidence.")
    document.save(file)
    document.close()
    parsed = parse_file(file)
    assert [p["page_start"] for p in parsed["paragraphs"]] == [1, 2]
    assert all(p["printed_page"] == "unknown" for p in parsed["paragraphs"])
    assert parsed["parser_version"].startswith("pymupdf-")


def test_pdf_encryption_rejected(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")
    file = tmp_path / "protected.pdf"
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "Synthetic encrypted material")
    document.save(
        file,
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="fixture-owner",
        user_pw="fixture-user",
    )
    document.close()
    with pytest.raises(BrainHubError, match="Parsing failed"):
        parse_file(file)


def test_empty_pdf_requires_ocr_not_fabricated_text(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")
    file = tmp_path / "blank.pdf"
    document = pymupdf.open()
    document.new_page()
    document.save(file)
    document.close()
    with pytest.raises(ValueError, match="OCR"):
        parse_document(file)


def test_docx_headings_paragraphs_tables_and_order(tmp_path):
    docx = pytest.importorskip("docx")
    file = tmp_path / "synthetic.docx"
    document = docx.Document()
    document.add_heading("Synthetic heading", level=1)
    document.add_paragraph("First evidence paragraph")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Key"
    table.cell(0, 1).text = "Value"
    document.add_paragraph("Last evidence paragraph")
    document.save(file)
    parsed = parse_file(file)
    parts = parsed["paragraphs"]
    assert [p["text"] for p in parts] == [
        "First evidence paragraph",
        "Key | Value",
        "Last evidence paragraph",
    ]
    assert all(p["heading_path"] == ["Synthetic heading"] for p in parts)
    assert parts[1]["block_type"] == "table_row"
    assert parsed["parser_version"].startswith("python-docx-")


def test_docx_dtd_rejected_before_dependency_load(tmp_path):
    file = tmp_path / "dtd.docx"
    with zipfile.ZipFile(file, "w") as archive:
        archive.writestr("word/document.xml", '<!DOCTYPE d [<!ENTITY e "synthetic">]><d/>')
    with pytest.raises(ValueError, match="DTD"):
        parse_document(file)


def test_office_expansion_limit(tmp_path):
    file = tmp_path / "large.docx"
    with zipfile.ZipFile(file, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for i in range(2001):
            archive.writestr(str(i) + ".xml", "x")
    with pytest.raises(ValueError, match="exceeds limit"):
        parse_document(file)


def test_parser_timeout_is_sanitized(tmp_path, monkeypatch):
    file = tmp_path / "safe.md"
    file.write_text("Synthetic input", encoding="utf-8")

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(["SYNTHETIC_PRIVATE_PATH"], 1)

    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(BrainHubError, match="timed out") as caught:
        parse_file(file)
    assert "SYNTHETIC_PRIVATE_PATH" not in str(caught.value)


def test_unsupported_and_size_limits(tmp_path):
    file = tmp_path / "unsafe.exe"
    file.write_bytes(b"Synthetic executable")
    with pytest.raises(BrainHubError, match="Unsupported"):
        parse_file(file)
    file = tmp_path / "huge.md"
    with file.open("wb") as stream:
        stream.truncate(MAX_FILE + 1)
    with pytest.raises(BrainHubError, match="limit"):
        parse_file(file)


def test_corrupt_pdf_does_not_leak_parser_output(tmp_path):
    file = tmp_path / "bad.pdf"
    file.write_bytes(b"SYNTHETIC_PRIVATE_CONTENT")
    with pytest.raises(BrainHubError) as caught:
        parse_file(file)
    assert "SYNTHETIC_PRIVATE_CONTENT" not in str(caught.value)
