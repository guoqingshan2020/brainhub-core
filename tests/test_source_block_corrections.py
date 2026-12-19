"""Immutable inclusion decisions and preview geometry, synthetic materials only."""

from copy import deepcopy
import base64
import hashlib

import pytest

from brainhub.parsers.corrections import corrected_document, validate_changes
from brainhub.parsers.documents import parse_document
from brainhub.chunker.service import chunk_document
from brainhub.platform.source_render import render_pdf


def fixture_document(tmp_path):
    file = tmp_path / "fiction.md"
    file.write_text(
        "# Fiction\n\nFirst fictional evidence.\n\nSecond fictional evidence.", encoding="utf-8"
    )
    parsed = parse_document(file)
    return {
        "id": "fictional-document",
        "parser_version": parsed["parser_version"],
        "content": "\n\n".join(p["text"] for p in parsed["paragraphs"]),
        "structure": parsed["structure"],
    }


def choice(doc, index=0, included=False):
    block = doc["structure"]["source_blocks"][index]
    return {"block_id": block["id"], "sha256": block["sha256"], "included": included}


def test_exclusion_reinclusion_and_history_do_not_mutate_old_snapshot(tmp_path):
    doc = fixture_document(tmp_path)
    original = deepcopy(doc)
    parsed = corrected_document(
        doc, [choice(doc)], actor_id="actor", reason="fictional correction", structure_version=3
    )
    assert doc == original
    assert parsed["structure"]["block_correction"]["revision"] == 1
    assert parsed["structure"]["block_correction"]["parent_structure_version"] == 3
    assert parsed["structure"]["block_correction"]["changes"][0]["previous_included"] is True
    chunks = chunk_document(parsed, "fiction", "f" * 64)
    assert len(chunks) == 1 and chunks[0]["text"] == "Second fictional evidence."
    assert not parsed["structure"]["human_confirmed"]
    assert parsed["structure"]["sections"][0]["status"] == "unverified"
    new_doc = {**doc, "id": "new-fictional-document", "structure": parsed["structure"]}
    restored = corrected_document(
        new_doc,
        [choice(new_doc, included=True)],
        actor_id="other",
        reason="restored",
        structure_version=0,
    )
    assert len(chunk_document(restored, "fiction", "f" * 64)) == 2
    assert restored["structure"]["block_correction"]["revision"] == 2
    assert (
        restored["structure"]["block_correction"]["parent_document_id"] == "new-fictional-document"
    )
    assert new_doc["structure"]["source_blocks"][0]["locator"]["excluded_from_distillation"]


def test_hash_changes_unknown_duplicate_unchanged_and_all_excluded_rejected(tmp_path):
    doc = fixture_document(tmp_path)
    cases = [
        [],
        [choice(doc), choice(doc)],
        [{**choice(doc), "sha256": "0" * 64}],
        [{**choice(doc), "block_id": "block-999"}],
        [{**choice(doc), "included": 1}],
        [choice(doc, included=True)],
        [choice(doc, 0), choice(doc, 1)],
        [{**choice(doc), "text": "must not replace source"}],
    ]
    for changes in cases:
        with pytest.raises(ValueError):
            validate_changes(doc["structure"], changes)
    tampered = deepcopy(doc)
    tampered["structure"]["source_blocks"][0]["text"] += "changed"
    with pytest.raises(ValueError, match="SOURCE_BLOCK_HASH_MISMATCH"):
        corrected_document(
            tampered, [choice(tampered)], actor_id="actor", reason="fixture", structure_version=0
        )
    tampered = deepcopy(doc)
    tampered["content"] += "changed"
    with pytest.raises(ValueError, match="SOURCE_BLOCK_CONTENT_MISMATCH"):
        corrected_document(
            tampered, [choice(tampered)], actor_id="actor", reason="fixture", structure_version=0
        )


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_pdf_highlight_matches_rotated_page_without_changing_source(rotation):
    fitz = pytest.importorskip("pymupdf")
    with fitz.open() as doc:
        page = doc.new_page(width=300, height=400)
        page.insert_text((40, 100), "Fictional evidence")
        page.set_rotation(rotation)
        data = doc.tobytes()
    digest = hashlib.sha256(data).hexdigest()
    plain = render_pdf(data, 1)
    marked = render_pdf(data, 1, [30, 70, 180, 110])
    assert plain["highlight_bbox"] is None and marked["highlight_bbox"] == [30, 70, 180, 110]
    assert plain["png_base64"] != marked["png_base64"]
    assert hashlib.sha256(data).hexdigest() == digest
    # The orange overlay must cover the expected rotated rectangle, not a mirrored region.
    pix = fitz.Pixmap(base64.b64decode(marked["png_base64"]))
    point = fitz.Point(35, 80)
    with fitz.open(stream=data, filetype="pdf") as doc:
        point = point * doc[0].rotation_matrix
        width, height = doc[0].rect.width, doc[0].rect.height
    rgb = pix.pixel(int(point.x / width * pix.width), int(point.y / height * pix.height))
    assert rgb[0] > rgb[2] + 20


def test_invalid_pdf_highlight_is_rejected():
    fitz = pytest.importorskip("pymupdf")
    with fitz.open() as doc:
        doc.new_page()
        data = doc.tobytes()
    for rect in ([0, 0], [0, 0, float("nan"), 3], [10000, 10000, 10010, 10010], [True, 0, 4, 5]):
        with pytest.raises(ValueError, match="INVALID_HIGHLIGHT"):
            render_pdf(data, 1, rect)
