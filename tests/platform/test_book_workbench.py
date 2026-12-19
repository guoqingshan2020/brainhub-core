"""Disposable PostgreSQL, fictional sources, fake model transport only."""

import pytest
from test_postgres import pg as postgres_fixture, login, m3_book
from brainhub.platform.summary_model import SummaryModel
from brainhub.worker.runtime import TaskWorker

pg = postgres_fixture
pytestmark = pytest.mark.postgres


def test_summary_consent_revocation_and_safe_duplicate_marks(pg, tmp_path, monkeypatch):
    from uuid import uuid4

    c, h, url, worker, snapshot, body = setup_book(pg, tmp_path, monkeypatch)
    assert c.put(url + "/structure", headers=h, json=body).status_code == 200
    admin, _ = login(c, "fixture_admin")
    assert (
        c.put(
            f"/api/v1/admin/workspaces/{pg.first['workspace_id']}/model-policy",
            headers=admin,
            json={"cloud_enabled": True},
        ).status_code
        == 200
    )
    monkeypatch.setattr(
        SummaryModel,
        "__init__",
        lambda self, *a: setattr(
            self,
            "identity",
            {"model": "fixture", "model_fingerprint": "fixture", "prompt_version": "fixture"},
        ),
    )
    monkeypatch.setattr(SummaryModel, "summarize", fake_summary)
    request = {
        "document_id": snapshot["document_id"],
        "structure_version": 1,
        "operation": "chapter-summary",
        "section_id": body["sections"][0]["id"],
        "model_backend": "authorized-cloud",
        "cloud_consent": True,
    }
    tid = c.post(url + "/analyses", headers=h, json=request).json()["data"]["id"]
    assert worker.run_once(tid) == "batch_committed"
    assert (
        c.post(url.rsplit("/books/", 1)[0] + f"/tasks/{tid}/revoke-cloud", headers=h).status_code
        == 204
    )
    monkeypatch.setattr(
        SummaryModel, "summarize", lambda *_: pytest.fail("revoked consent must not call model")
    )
    assert finish(worker, tid) is None
    assert pg.execute("SELECT status FROM brainhub.tasks WHERE id=%s", (tid,)) == [("cancelled",)]
    assert pg.execute(
        "SELECT count(*) FROM brainhub.model_reservations WHERE task_id=%s", (tid,)
    ) == [(1,)]
    ids = sorted([str(uuid4()), str(uuid4())])
    for rid in ids:
        pg.execute(
            "INSERT INTO brainhub.knowledge_revisions(id,workspace_id,book_id,title,body,created_by) SELECT %s,workspace_id,id,'Fictional title','Identical fictional source summary.',owner_user_id FROM brainhub.books WHERE id=%s RETURNING id",
            (rid, url.rsplit("/", 1)[1]),
        )
    suggestions = c.get(url + "/duplicates", headers=h).json()["data"]["items"]
    assert len(suggestions) == 1 and suggestions[0]["similarity"] == 1
    decision = {"candidate_id": ids[0], "other_id": ids[1], "decision": "duplicate"}
    beta, _ = login(c, "fixture_beta")
    assert c.put(url + "/duplicates", headers=beta, json=decision).status_code in (403, 404)
    result = c.put(url + "/duplicates", headers=h, json=decision)
    assert result.status_code == 200 and result.json()["data"]["deleted"] is False
    assert (
        c.get(url + "/duplicates", headers=h).json()["data"]["items"][0]["decision"] == "duplicate"
    )
    assert pg.execute("SELECT count(*) FROM brainhub.knowledge_revisions") == [(2,)]


def setup_book(pg, tmp_path, monkeypatch):
    content = (
        "# Assembly\n\n"
        + "\n\n".join(f"Fictional assembly evidence number {i}." for i in range(8))
        + "\n\n# Inspection\n\nFictional inspection evidence."
    )
    c, h, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch, content=content.encode())
    worker = TaskWorker(pg.worker_dsn, explicit_models_only=True)
    tid = c.post(base + f"/books/{bid}/parse", headers=h, json={"payload": {}}).json()["data"]["id"]
    assert worker.run_once(tid) == "succeeded"
    url = base + f"/books/{bid}"
    snapshot = c.get(url + "/structure", headers=h).json()["data"]
    sections = [
        {
            "id": n["id"],
            "title": n["title"],
            "level": n["level"],
            "range_precision": "paragraph",
            "start": n["paragraph_start"],
            "end": n["paragraph_end"],
        }
        for n in snapshot["structure"]["sections"]
    ]
    body = {"document_id": snapshot["document_id"], "expected_version": 0, "sections": sections}
    return c, h, url, worker, snapshot, body


def fake_summary(self, sources, operation):
    return {
        "title": "Fictional summary",
        "body": "Fictional reviewed summary.",
        "evidence": [s["evidence"][0] for s in sources],
        "metadata": {**self.identity, "prompt_tokens": 100, "completion_tokens": 50},
    }


def finish(worker, tid):
    for _ in range(20):
        state = worker.run_once(tid)
        if state != "batch_committed":
            return state
    pytest.fail("summary did not finish within bounded checkpoints")


def test_correction_validation_conflicts_and_private_scope(pg, tmp_path, monkeypatch):
    c, h, url, worker, snapshot, body = setup_book(pg, tmp_path, monkeypatch)
    for invalid in (None, 23, {}, ["wrong"]):
        bad = {**body, "sections": [{**body["sections"][0], "id": invalid}]}
        assert c.put(url + "/structure", headers=h, json=bad).status_code == 422
    bad = {**body, "sections": [{**body["sections"][0], "end": 99999}]}
    assert c.put(url + "/structure", headers=h, json=bad).status_code == 422
    beta, _ = login(c, "fixture_beta")
    assert c.put(url + "/structure", headers=beta, json=body).status_code in (403, 404)
    assert c.put(url + "/structure", headers=h, json=body).status_code == 200
    assert c.put(url + "/structure", headers=h, json=body).status_code == 409
    preview = c.get(url + "/structure", headers=h).json()["data"]
    assert preview["structure_version"] == 1 and preview["structure"]["human_confirmed"]
    large = {
        **body,
        "expected_version": 1,
        "sections": [
            {
                **body["sections"][0],
                "id": f"section-{i + 1}",
                "title": "Fictional chapter title " + ("x" * 150),
            }
            for i in range(262)
        ],
    }
    assert c.put(url + "/structure", headers=h, json=large).status_code == 200
    assert pg.execute("SELECT structure->>'human_confirmed' FROM brainhub.parsed_documents") == [
        ("false",)
    ]
    assert (
        c.get(
            url + "/analyses",
            headers=h,
            params={"document_id": snapshot["document_id"], "structure_version": 1, "offset": -1},
        ).status_code
        == 422
    )
    assert pg.execute("SELECT count(*) FROM brainhub.model_reservations") == [(0,)]


def test_legacy_pdf_candidate_shared_page_can_be_confirmed_without_reparse(pg, tmp_path, monkeypatch):
    import brainhub.worker.runtime as runtime

    c, h, url, worker, _, _ = setup_book(pg, tmp_path, monkeypatch)
    original = {
        'sections': [
            {'id': 'section-1', 'title': 'Fictional A', 'level': 1, 'range_precision': 'physical-page', 'page_start': 1, 'page_end': 3},
            {'id': 'section-2', 'title': 'Fictional child', 'level': 2, 'range_precision': 'physical-page', 'page_start': 4, 'page_end': 4},
            {'id': 'section-3', 'title': 'Fictional B', 'level': 1, 'range_precision': 'physical-page', 'page_start': 4, 'page_end': 6},
        ], 'page_count': 6, 'human_confirmed': False,
    }
    parse_source = runtime.parse_source

    def legacy_parser(*args):
        parsed, chunks = parse_source(*args)
        parsed['structure'] = original
        return parsed, chunks

    # Insert a fictional legacy result through the Worker, never mutate a snapshot.
    monkeypatch.setattr(runtime, 'parse_source', legacy_parser)
    task = c.post(url + '/parse', headers=h, json={'payload': {}}).json()['data']['id']
    assert worker.run_once(task) == 'succeeded'
    preview = c.get(url + '/structure', headers=h).json()['data']
    snapshot = preview
    assert preview['structure_version'] == 0
    assert not preview['structure']['human_confirmed']
    assert preview['structure']['sections'][0]['page_end'] == 4
    assert preview['structure']['warnings']
    assert pg.execute('SELECT structure FROM brainhub.parsed_documents WHERE id=%s',
                      (snapshot['document_id'],)) == [(original,)]
    body = {'document_id': snapshot['document_id'], 'expected_version': 0, 'sections': [
        {'id': n['id'], 'title': n['title'], 'level': n['level'], 'range_precision': 'physical-page',
         'start': n['page_start'], 'end': n['page_end']}
        for n in preview['structure']['sections']
    ]}
    assert c.put(url + '/structure', headers=h, json=body).status_code == 200
    saved = c.get(url + '/structure', headers=h).json()['data']
    assert saved['structure_version'] == 1 and saved['structure']['human_confirmed']
    # Human edits must still be checked strictly, never silently expanded.
    body['expected_version'] = 1
    body['sections'][0]['end'] = 3
    invalid = c.put(url + '/structure', headers=h, json=body)
    assert invalid.status_code == 422 and 'section-2' in invalid.json()['error']['message']
    assert c.get(url + '/structure', headers=h).json()['data']['structure_version'] == 1
    assert pg.execute('SELECT structure FROM brainhub.parsed_documents WHERE id=%s',
                      (snapshot['document_id'],)) == [(original,)]
    assert pg.execute('SELECT count(*) FROM brainhub.model_reservations') == [(0,)]


def test_hierarchical_summaries_review_synthesis_and_revision_fence(pg, tmp_path, monkeypatch):
    c, h, url, worker, snapshot, body = setup_book(pg, tmp_path, monkeypatch)
    assert c.put(url + "/structure", headers=h, json=body).status_code == 200
    monkeypatch.setattr(
        SummaryModel,
        "__init__",
        lambda self, *a: setattr(
            self,
            "identity",
            {"model": "fictional", "model_fingerprint": "fixture-v1", "prompt_version": "fixture"},
        ),
    )
    monkeypatch.setattr(SummaryModel, "summarize", fake_summary)
    request = {
        "document_id": snapshot["document_id"],
        "structure_version": 1,
        "operation": "book-synthesis",
        "model_backend": "local-ollama",
        "cloud_consent": False,
    }
    assert c.post(url + "/analyses", headers=h, json=request).status_code == 409
    summaries = []
    for section in body["sections"]:
        chapter = {**request, "operation": "chapter-summary", "section_id": section["id"]}
        assert (
            c.post(
                url + "/analyses", headers=h, json={**chapter, "model_backend": "authorized-cloud"}
            ).status_code
            == 403
        )
        response = c.post(url + "/analyses", headers=h, json=chapter)
        assert response.status_code == 200, response.text
        tid = response.json()["data"]["id"]
        summaries.append(tid)
        assert finish(worker, tid) == "succeeded", c.get(
            url.rsplit("/books/", 1)[0] + f"/tasks/{tid}", headers=h
        ).json()["data"]["error_code"]
        assert (
            c.put(
                url + f"/analyses/{tid}/review",
                headers=h,
                json={"status": "confirmed", "expected_version": 0},
            ).status_code
            == 200
        )
        assert (
            c.put(
                url + f"/analyses/{tid}/review",
                headers=h,
                json={"status": "confirmed", "expected_version": 0},
            ).status_code
            == 409
        )
    result = c.post(url + "/analyses", headers=h, json=request)
    assert result.status_code == 200, result.text
    assert finish(worker, result.json()["data"]["id"]) == "succeeded"
    page = c.get(
        url + "/analyses",
        headers=h,
        params={
            "document_id": snapshot["document_id"],
            "structure_version": 1,
            "section_id": body["sections"][0]["id"],
        },
    ).json()["data"]
    assert len(page["items"]) == 2 and all(t["result"]["evidence"] for t in page["items"])
    assert pg.execute("SELECT count(*) FROM brainhub.knowledge_revisions") == [(0,)]
    assert (
        pg.execute(
            "SELECT count(*) FROM brainhub.book_analysis_nodes WHERE task_id=%s", (summaries[0],)
        )[0][0]
        > 1
    )
    pending = c.post(
        url + "/analyses",
        headers=h,
        json={**request, "operation": "chapter-summary", "section_id": body["sections"][0]["id"]},
    ).json()["data"]["id"]
    assert (
        c.put(url + "/structure", headers=h, json={**body, "expected_version": 1}).status_code
        == 200
    )
    assert finish(worker, pending) == "failed"
    assert pg.execute("SELECT error_code FROM brainhub.tasks WHERE id=%s", (pending,)) == [
        ("STRUCTURE_REVISION_CHANGED",)
    ]
