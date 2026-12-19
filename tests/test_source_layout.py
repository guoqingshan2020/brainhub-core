"""Synthetic layout fixtures only: no models, network, or actual knowledge vault."""

import pytest

from brainhub.chunker.service import chunk_document
from brainhub.parsers.documents import parse_document
from brainhub.parsers.layout import markdown_kind, pdf_layout


def test_pdf_noise_is_retained_but_not_distilled(tmp_path):
    fitz = pytest.importorskip("pymupdf")
    file = tmp_path / "fiction.pdf"
    with fitz.open() as doc:
        for i in range(3):
            page = doc.new_page()
            page.insert_text((72, 30), "FICTIONAL MANUAL")
            page.insert_text((72, 150), "Repeated body evidence stays.")
            page.insert_text((72, 210), "42")
            page.insert_text((72, 815), str(i + 1))
        doc.save(file)
    parsed = parse_document(file)
    noise = [p for p in parsed["paragraphs"] if p.get("excluded_from_distillation")]
    assert len(noise) == 6
    saved = parsed["structure"]["source_blocks"]
    assert len(saved) == len(parsed["paragraphs"])
    assert sum(b["locator"].get("excluded_from_distillation") is True for b in saved) == 6
    assert saved[0]["text"] == "FICTIONAL MANUAL"
    assert {p["noise_reason"] for p in noise} == {"repeated-header", "margin-page-number"}
    assert all(p["bbox"] and p["page_start"] == p["page_end"] for p in noise)
    chunks = chunk_document(parsed, "fiction", "a" * 64)
    assert len(chunks) == 6
    assert all("MANUAL" not in c["text"] for c in chunks)
    assert sum(c["text"] == "42" for c in chunks) == 3
    assert "layout-v2" in parsed["parser_version"]
    assert not parsed["structure"]["layout"]["human_confirmed"]


def test_toc_requires_heading_and_multiple_leader_entries(tmp_path):
    fitz = pytest.importorskip("pymupdf")
    file = tmp_path / "fiction.pdf"
    with fitz.open() as doc:
        p = doc.new_page()
        p.insert_text((72, 100), "Contents\nAlpha ........ 2\nBeta ........ 3")
        p = doc.new_page()
        p.insert_text((72, 100), "Contents\nOrdinary body evidence.")
        doc.save(file)
    parsed = parse_document(file)
    assert parsed["paragraphs"][0]["noise_reason"] == "printed-toc-candidate"
    assert not parsed["paragraphs"][1].get("excluded_from_distillation")
    assert chunk_document(parsed, "fiction", "b" * 64)[0]["locator"]["page_start"] == 2


def test_ruled_table_cells_and_code_candidate(tmp_path):
    fitz = pytest.importorskip("pymupdf")
    file = tmp_path / "fiction.pdf"
    with fitz.open() as doc:
        p = doc.new_page()
        for x in (70, 170, 270):
            p.draw_line((x, 100), (x, 180))
        for y in (100, 140, 180):
            p.draw_line((70, y), (270, y))
        for x, y, text in [(80, 125, "Key"), (180, 125, "Value"), (80, 165, "A"), (180, 165, "1")]:
            p.insert_text((x, y), text)
        p.insert_text((72, 250), "int example() {\n    return 0;\n}")
        doc.save(file)
    parsed = parse_document(file)
    tables = [r for r in parsed["structure"]["layout"]["regions"] if r["kind"] == "table"]
    assert len(tables) == 1
    assert tables[0]["rows"] == [["Key", "Value"], ["A", "1"]]
    assert any(p["block_type"] == "code_candidate" for p in parsed["paragraphs"])
    assert any(p.get("table_region_id") == tables[0]["id"] for p in parsed["paragraphs"])


def test_markdown_structures_are_annotated_without_fetching(tmp_path):
    file = tmp_path / "fiction.md"
    fence = chr(96) * 3
    file.write_text(
        f"# Synthetic\n\n{fence}c\nint x = 1;\n\n// preserved\n{fence}\n\n"
        "| Key | Value |\n| --- | --- |\n| A | 1 |\n\n"
        "![fictional](https://invalid.example/not-fetched.png)",
        encoding="utf-8",
    )
    parsed = parse_document(file)
    assert [p["block_type"] for p in parsed["paragraphs"]] == ["code", "table", "image_reference"]
    for part in parsed["paragraphs"]:
        source = file.read_text(encoding="utf-8")
        assert source[part["character_start"] : part["character_end"]] == part["text"]
    assert "// preserved" in parsed["paragraphs"][0]["text"]
    assert markdown_kind("A sentence with | punctuation") == "text"


def test_layout_text_limit_and_failure_visibility():
    class Page:
        class rect:
            height = 1000

        def get_text(self, *args, **kwargs):
            return [(10, 100, 200, 120, "Fictional", 0, 0)]

        def get_image_info(self):
            return [dict(bbox=[10, 200, 200, 300])]

        def find_tables(self, **kwargs):
            raise RuntimeError("Synthetic detector failure")

    with pytest.raises(ValueError, match="limit"):
        pdf_layout([Page()], 2)
    parts, layout = pdf_layout([Page()], 100)
    assert layout["table_detection_failures"] == 1
    assert layout["regions"][0]["interpretation"] == "not-performed"
    assert not parts[0].get("excluded_from_distillation")
