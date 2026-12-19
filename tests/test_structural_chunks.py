"""Synthetic structural slicing and exact source provenance; no model calls."""

import json

import pytest

from brainhub.chunker.service import chunk_document
from brainhub.platform.summary_model import prepare_summary_input, raw_source


def chunks(text, kind="code", size=24, **metadata):
    return chunk_document(
        {
            "parser_version": "fixture",
            "paragraphs": [{"text": text, "block_type": kind, "paragraph_start": 1, **metadata}],
        },
        "synthetic",
        "f" * 64,
        size=size,
        overlap=4,
    )


@pytest.mark.parametrize("kind", ["code", "code_candidate", "table", "table_row"])
def test_structural_windows_preserve_lines_without_overlap(kind):
    text = "fictional first row\nsecond row\nlast row"
    result = chunks(text, kind)
    assert "".join(c["text"] for c in result) == text
    for index, chunk in enumerate(result):
        loc = chunk["locator"]
        assert (
            text[loc["paragraph_character_start"] : loc["paragraph_character_end"]] == chunk["text"]
        )
        fragment = loc["structure_fragment"]
        assert fragment["index"] == index and fragment["count"] == len(result)
        assert not fragment["complete"]
        assert not fragment["starts_mid_line"] and not fragment["ends_mid_line"]
        assert len(chunk["text"]) <= 24


def test_overlong_single_line_is_explicit_not_silently_repaired():
    text = "x" * 70
    result = chunks(text)
    assert "".join(c["text"] for c in result) == text
    assert result[0]["locator"]["structure_fragment"]["ends_mid_line"]
    assert result[1]["locator"]["structure_fragment"]["starts_mid_line"]
    assert not result[-1]["locator"]["structure_fragment"]["ends_mid_line"]


def test_small_block_is_complete_and_text_overlap_unchanged():
    assert chunks("int fictional = 1;")[0]["locator"]["structure_fragment"]["complete"]
    result = chunks("a" * 40, kind="text")
    assert [c["locator"]["paragraph_character_start"] for c in result] == [0, 20]
    assert all("structure_fragment" not in c["locator"] for c in result)


def test_row_cells_are_not_attached_to_partial_evidence():
    cells = ["fictional left", "fictional right"]
    text = " | ".join(cells)
    assert all(
        "table_cells" not in c["locator"] for c in chunks(text, "table_row", table_cells=cells)
    )
    complete = chunks(text, "table_row", size=100, table_cells=cells)[0]
    assert complete["locator"]["table_cells"] == cells
    source = raw_source(
        {"id": complete["id"], "content": complete["text"], "locator": complete["locator"]}
    )
    assert source["structure"]["cells"] == cells
    assert "table_cells" not in source["evidence"][0]["locator"]


def test_three_maximum_code_sources_fit_summary_budget():
    sources = []
    for index in range(3):
        text = ("fictional line x\n" * 80)[:1200]
        chunk = chunks(text, size=1200)[0]
        chunk["locator"].update(
            page_start=1,
            page_end=1,
            paragraph_end=1,
            character_start=1000,
            character_end=2200,
            bbox=[10, 20, 300, 400],
            arbitrary_source_field="DO NOT REPEAT" * 1000,
        )
        source = raw_source(
            {"id": str(index), "content": chunk["text"], "locator": chunk["locator"]}
        )
        assert "arbitrary_source_field" not in json.dumps(source)
        assert all(e["quote"] in text for e in source["evidence"])
        sources.append(source)
    assert len(prepare_summary_input(sources, "chapter-summary")) <= 12000


def test_mismatched_cells_are_not_sent_to_summary():
    source = raw_source(
        {
            "id": "fiction",
            "content": "Actual fictional row.",
            "locator": {"block_type": "table_row", "table_cells": ["not the row"]},
        }
    )
    assert "cells" not in source["structure"]


@pytest.mark.parametrize("size,overlap", [(0, 0), (3, 3), (True, 0), (20, False), (1.5, 0)])
def test_invalid_chunk_limits(size, overlap):
    with pytest.raises(ValueError):
        chunk_document({"paragraphs": []}, "fiction", "f" * 64, size=size, overlap=overlap)
