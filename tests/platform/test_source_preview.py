"""Original-file preview: temporary fictional PDF/Markdown, never cloud."""

import base64
import hashlib

import pytest
from test_postgres import pg as postgres_fixture, login, m3_book

from brainhub.platform.source_preview import markdown_window
from brainhub.platform.source_render import render_pdf
from brainhub.worker.runtime import TaskWorker

pg = postgres_fixture


def fictional_pdf():
    fitz = pytest.importorskip("pymupdf")
    with fitz.open() as doc:
        for text in ("Fictional first chapter", "Fictional second chapter"):
            page = doc.new_page(width=600, height=800)
            page.insert_text((50, 90), text, fontsize=24)
            page.draw_rect((50, 130, 450, 250), color=(0, 0, 1))
        doc.set_toc([[1, "First", 1], [1, "Second", 2]])
        return doc.tobytes()


def test_pdf_pages_are_bounded_original_rasters():
    result = render_pdf(fictional_pdf(), 2)
    assert result["page_count"] == 2 and result["page"] == 2
    assert result["width"] <= 1400 and result["height"] <= 2000
    assert base64.b64decode(result["png_base64"]).startswith(b"\x89PNG")
    with pytest.raises(ValueError, match="OUT_OF_RANGE"):
        render_pdf(fictional_pdf(), 3)


def test_markdown_uses_original_lines_and_stable_character_anchors():
    text = "# First\n\noriginal body\n\n# Second\n\n```c\nint x = 2;\n```\n<script>not executed</script>\n"
    result = markdown_window(text, {1: text.index("original"), 2: text.index("```c")}, 2)
    assert "# Second" in result["text"] and "<script>" in result["text"]
    assert result["focus_line"] == 5 and result["format"] == "markdown"
    assert markdown_window(text, {1: 0}, line=8)["starts_in_code"]
    with pytest.raises(Exception):
        markdown_window(text, {1: 0}, paragraph=999)


@pytest.mark.postgres
def test_original_preview_is_scoped_version_pinned_and_hash_verified(pg, tmp_path, monkeypatch):
    content = b"# Fictional Chapter\n\nOriginal words.\n\n# Second\n\nOther words.\n"
    c, h, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch, content=content)
    url = base + f"/books/{bid}"
    worker = TaskWorker(pg.worker_dsn, explicit_models_only=True)

    def parse():
        tid = c.post(url + "/parse", headers=h, json={"payload": {}}).json()["data"]["id"]
        assert worker.run_once(tid) == "succeeded"
        return c.get(url + "/structure", headers=h).json()["data"]["document_id"]

    document = parse()
    endpoint = url + "/source-preview"
    md = c.get(endpoint, headers=h, params={"document_id": document, "paragraph": 2})
    assert md.status_code == 200, md.text
    assert md.json()["data"]["format"] == "markdown" and "# Second" in md.json()["data"]["text"]
    marked_md = c.get(endpoint, headers=h, params={"document_id": document, "block_id": "block-2"})
    assert marked_md.status_code == 200
    assert marked_md.json()["data"]["highlight_lines"] == [7, 7]
    assert (
        c.get(
            endpoint, headers=h, params={"document_id": document, "block_id": "block-999"}
        ).status_code
        == 404
    )
    beta, _ = login(c, "fixture_beta")
    assert c.get(endpoint, headers=beta, params={"document_id": document}).status_code in (403, 404)
    assert (
        c.get(
            endpoint, headers=h, params={"document_id": "00000000-0000-0000-0000-000000000001"}
        ).status_code
        == 404
    )
    assert (
        c.get(endpoint, headers=h, params={"document_id": document, "page": 0}).status_code == 422
    )
    data = fictional_pdf()
    upload = c.post(
        url + "/uploads",
        headers=h,
        json={
            "filename": "fixture.pdf",
            "content_type": "application/pdf",
            "expected_size": len(data),
            "expected_sha256": hashlib.sha256(data).hexdigest(),
        },
    ).json()["data"]["id"]
    assert c.put(base + f"/uploads/{upload}/content", headers=h, content=data).status_code == 200
    assert c.post(base + f"/uploads/{upload}/complete", headers=h, json={}).status_code == 200
    new_document = parse()
    image = c.get(endpoint, headers=h, params={"document_id": new_document, "page": 2})
    assert image.status_code == 200, image.text[:200]
    result = image.json()["data"]
    assert result["format"] == "pdf" and result["page"] == 2
    inventory = c.get(
        url + "/source-blocks", headers=h, params={"document_id": new_document}
    ).json()["data"]
    block = inventory["items"][0]
    marked_pdf = c.get(
        endpoint,
        headers=h,
        params={"document_id": new_document, "block_id": block["id"], "page": 2},
    )
    assert marked_pdf.status_code == 200
    assert marked_pdf.json()["data"]["page"] == block["locator"]["page_start"]
    assert marked_pdf.json()["data"]["highlight_bbox"] is not None
    assert base64.b64decode(result["png_base64"]).startswith(b"\x89PNG")
    assert (
        c.get(endpoint, headers=h, params={"document_id": document, "paragraph": 2}).json()["data"]
        == md.json()["data"]
    )
    from brainhub.platform.storage import LocalStorage

    key = pg.execute(
        "SELECT f.object_key FROM brainhub.book_files f JOIN brainhub.parsed_documents d ON d.source_file_id=f.id WHERE d.id=%s",
        (new_document,),
    )[0][0]
    LocalStorage(tmp_path).put_bytes(key, b"%PDF-tampered-fictional")
    assert c.get(endpoint, headers=h, params={"document_id": new_document}).status_code == 409
    assert pg.execute("SELECT count(*) FROM brainhub.model_reservations") == [(0,)]
