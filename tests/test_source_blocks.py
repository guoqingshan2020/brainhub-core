"""Fictional immutable block inventory and bounded inspection."""

import hashlib

import pytest

from brainhub.parsers.documents import parse_document
from brainhub.platform.errors import PlatformError
from brainhub.platform.source_blocks import block_page


def test_raw_blocks_are_complete_and_hash_bound(tmp_path):
    source = tmp_path / "fiction.md"
    source.write_text(
        "# Synthetic\n\nFictional original body.\n\nOther evidence.", encoding="utf-8"
    )
    parsed = parse_document(source)
    blocks = parsed["structure"]["source_blocks"]
    assert len(blocks) == len(parsed["paragraphs"]) == 2
    for i, (block, paragraph) in enumerate(zip(blocks, parsed["paragraphs"]), 1):
        assert block["id"] == f"block-{i}"
        assert block["text"] == paragraph["text"]
        assert block["sha256"] == hashlib.sha256(paragraph["text"].encode()).hexdigest()
        assert block["locator"]["paragraph_start"] == i


def inventory(count=30, text="Fictional source."):
    return {
        "source_blocks_version": "source-blocks-v1",
        "source_blocks": [
            {
                "id": f"block-{i + 1}",
                "sha256": "f" * 64,
                "text": text,
                "locator": {
                    "page_start": i % 2 + 1,
                    "excluded_from_distillation": i % 3 == 0,
                    "table_cells": ["not sent"],
                },
            }
            for i in range(count)
        ],
    }


def test_inventory_pagination_noise_filter_and_page():
    structure = inventory()
    first = block_page(structure)
    assert len(first["items"]) == 20 and first["next_offset"] == 20
    assert len(block_page(structure, 20)["items"]) == 10
    assert first["read_only"] is True
    assert "table_cells" not in first["items"][0]["locator"]
    assert block_page(structure, noise_only=True)["total"] == 10
    assert block_page(structure, page=2)["total"] == 15
    assert block_page(structure, page=2, noise_only=True)["total"] == 5
    assert block_page(structure, 100)["next_offset"] is None


def test_response_budget_does_not_truncate_saved_evidence():
    structure = inventory(text="x" * 10000)
    result = block_page(structure)
    assert len(result["items"]) == 6 and result["next_offset"] == 6
    assert all(i["truncated"] and i["text_length"] == 10000 for i in result["items"])
    assert sum(len(i["text"]) for i in result["items"]) == 24000
    assert len(structure["source_blocks"][0]["text"]) == 10000


def test_legacy_inventory_is_never_fabricated():
    with pytest.raises(PlatformError) as error:
        block_page({"sections": []})
    assert error.value.code == "SOURCE_BLOCKS_UNAVAILABLE"
    for offset, page in [(-1, None), (True, None), (0, 0), (0, 1001)]:
        with pytest.raises(PlatformError):
            block_page(inventory(), offset, page)
