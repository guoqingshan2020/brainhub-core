"""Real disposable PostgreSQL, synthetic sources, targeted workers, no models."""

import pytest

from test_postgres import pg as postgres_fixture, login
from test_book_workbench import setup_book

pg = postgres_fixture
pytestmark = pytest.mark.postgres


def test_excluded_tail_keeps_original_chapter_bounds_and_audit_failure_rolls_back(
    pg, tmp_path, monkeypatch
):
    import psycopg

    c, h, url, worker, snapshot, chapter = setup_book(pg, tmp_path, monkeypatch)
    blocks = c.get(
        url + "/source-blocks", headers=h, params={"document_id": snapshot["document_id"]}
    ).json()["data"]["items"]
    tail = blocks[-1]
    body = {
        "document_id": snapshot["document_id"],
        "structure_version": 0,
        "reason": "Fictional tail exclusion",
        "changes": [{"block_id": tail["id"], "sha256": tail["sha256"], "included": False}],
    }
    endpoint = url + "/source-block-corrections"
    tid = c.post(endpoint, headers=h, json=body).json()["data"]["id"]
    assert worker.run_once(tid) == "succeeded"
    new = c.get(url + "/structure", headers=h).json()["data"]
    assert new["chunks_total"] == snapshot["chunks_total"] - 1
    assert (
        c.put(
            url + "/structure", headers=h, json={**chapter, "document_id": new["document_id"]}
        ).status_code
        == 200
    )
    with psycopg.connect(pg.admin_dsn) as conn:
        conn.execute(
            "CREATE FUNCTION brainhub.fixture_block_audit_failure() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'synthetic audit unavailable'; END $$"
        )
        conn.execute(
            "CREATE TRIGGER fixture_block_audit_failure BEFORE INSERT ON brainhub.domain_events FOR EACH ROW EXECUTE FUNCTION brainhub.fixture_block_audit_failure()"
        )
    before = pg.execute("SELECT count(*) FROM brainhub.tasks")
    response = c.post(endpoint, headers=h, json=request_for(c, h, url, new, version=1))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert pg.execute("SELECT count(*) FROM brainhub.tasks") == before


def request_for(c, h, url, snapshot, included=False, version=0):
    block = c.get(
        url + "/source-blocks", headers=h, params={"document_id": snapshot["document_id"]}
    ).json()["data"]["items"][0]
    return {
        "document_id": snapshot["document_id"],
        "structure_version": version,
        "reason": "Fictional noise correction",
        "changes": [{"block_id": block["id"], "sha256": block["sha256"], "included": included}],
    }


def test_correction_commit_reinclusion_audit_isolation_and_old_scope(pg, tmp_path, monkeypatch):
    c, h, url, worker, snapshot, chapter = setup_book(pg, tmp_path, monkeypatch)
    assert c.put(url + "/structure", headers=h, json=chapter).status_code == 200
    original = c.get(url + "/structure", headers=h).json()["data"]
    old_summary = c.post(
        url + "/analyses",
        headers=h,
        json={
            "document_id": snapshot["document_id"],
            "structure_version": 1,
            "operation": "chapter-summary",
            "section_id": "section-1",
            "model_backend": "local-ollama",
        },
    ).json()["data"]["id"]
    body = request_for(c, h, url, snapshot, version=1)
    endpoint = url + "/source-block-corrections"
    beta, _ = login(c, "fixture_beta")
    assert c.post(endpoint, headers=beta, json=body).status_code in (403, 404)
    assert c.get(endpoint, headers=beta).status_code in (403, 404)
    assert c.post(endpoint, headers=h, json={**body, "structure_version": 0}).status_code == 409
    response = c.post(endpoint, headers=h, json=body)
    assert response.status_code == 200, response.text
    tid = response.json()["data"]["id"]
    assert c.post(endpoint, headers=h, json=body).status_code == 409
    assert c.get(endpoint, headers=h).json()["data"]["items"][0]["status"] == "queued"
    assert pg.execute(
        "SELECT count(*) FROM brainhub.domain_events WHERE resource_id=%s AND action='book.source_blocks.correction_requested'",
        (tid,),
    ) == [(1,)]
    assert worker.run_once(tid) == "succeeded"
    new = c.get(url + "/structure", headers=h).json()["data"]
    assert new["document_id"] != snapshot["document_id"]
    assert new["structure_version"] == 0 and not new["structure"]["human_confirmed"]
    assert new["chunks_total"] == original["chunks_total"] - 1
    assert (
        c.get(
            url + "/structure", headers=h, params={"document_id": snapshot["document_id"]}
        ).json()["data"]
        == original
    )
    history = c.get(endpoint, headers=h).json()["data"]["items"][0]
    assert history["document_id"] == new["document_id"] and history["revision"] == 1
    assert history["status"] == "succeeded" and history["reason"] == body["reason"]
    assert pg.execute(
        "SELECT status,payload->>'document_id' FROM brainhub.tasks WHERE id=%s", (old_summary,)
    ) == [("queued", snapshot["document_id"])]
    restored = c.post(endpoint, headers=h, json=request_for(c, h, url, new, included=True)).json()[
        "data"
    ]["id"]
    assert worker.run_once(restored) == "succeeded"
    final = c.get(url + "/structure", headers=h).json()["data"]
    assert final["chunks_total"] == original["chunks_total"]
    assert c.get(endpoint, headers=h).json()["data"]["items"][0]["revision"] == 2
    assert c.post(endpoint, headers=h, json=body).status_code == 409
    assert pg.execute("SELECT count(*) FROM brainhub.model_reservations") == [(0,)]


def test_queued_correction_cannot_overwrite_newer_parse_or_structure(pg, tmp_path, monkeypatch):
    c, h, url, worker, snapshot, chapter = setup_book(pg, tmp_path, monkeypatch)
    endpoint = url + "/source-block-corrections"
    tid = c.post(endpoint, headers=h, json=request_for(c, h, url, snapshot)).json()["data"]["id"]
    assert c.put(url + "/structure", headers=h, json=chapter).status_code == 200
    assert worker.run_once(tid) == "failed"
    assert pg.execute("SELECT error_code FROM brainhub.tasks WHERE id=%s", (tid,)) == [
        ("STRUCTURE_CHANGED",)
    ]
    tid = c.post(endpoint, headers=h, json=request_for(c, h, url, snapshot, version=1)).json()[
        "data"
    ]["id"]
    parse = c.post(url + "/parse", headers=h, json={"payload": {}}).json()["data"]["id"]
    assert worker.run_once(parse) == "succeeded"
    assert worker.run_once(tid) == "failed"
    assert pg.execute("SELECT error_code FROM brainhub.tasks WHERE id=%s", (tid,)) == [
        ("DOCUMENT_CHANGED",)
    ]
    assert pg.execute("SELECT count(*) FROM brainhub.parsed_documents") == [(2,)]
    assert pg.execute("SELECT count(*) FROM brainhub.model_reservations") == [(0,)]
