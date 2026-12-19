"""Disposable PostgreSQL and fictional books; no live model or real Vault."""

import pytest

from test_postgres import pg as postgres_fixture, login
from test_book_workbench import setup_book, finish
from brainhub.platform.knowledge_model import KnowledgeModel
from brainhub.platform.onnx_embedding import LocalOnnxEmbedding
from brainhub.platform.book_knowledge import BookKnowledgeService
from brainhub.platform.db import transaction
from brainhub.platform.errors import PlatformError
from brainhub.platform.security import token_hash

pg = postgres_fixture
pytestmark = pytest.mark.postgres


def fake_extract(self, sources, operation):
    assert operation == "knowledge-extraction"
    units = [
        {
            "kind": "concept",
            "name": "Fictional concept",
            "statement": "A fictional assembly concept.",
            "conditions": ["dry fictional box"],
            "exceptions": ["damaged fictional box"],
            "evidence": [s["evidence"][0]],
        }
        for s in sources
    ]
    return {
        "title": "Fictional units",
        "body": "Fictional extraction",
        "evidence": [s["evidence"][0] for s in sources],
        "metadata": {
            **self.identity,
            "units": units,
            "uncovered_sources": [],
            "prompt_tokens": 100,
            "completion_tokens": 50,
        },
    }


def setup_units(pg, tmp_path, monkeypatch):
    c, h, url, worker, snapshot, body = setup_book(pg, tmp_path, monkeypatch)
    assert c.put(url + "/structure", headers=h, json=body).status_code == 200
    monkeypatch.setattr(
        KnowledgeModel,
        "__init__",
        lambda self, *a: setattr(
            self,
            "identity",
            {
                "model": "fictional",
                "model_fingerprint": "fixture",
                "prompt_version": "concept-fixture",
            },
        ),
    )
    monkeypatch.setattr(KnowledgeModel, "summarize", fake_extract)
    scope = {"document_id": snapshot["document_id"], "structure_version": 1}
    request = {
        **scope,
        "operation": "knowledge-extraction",
        "section_id": body["sections"][0]["id"],
        "model_backend": "local-ollama",
        "cloud_consent": False,
    }
    response = c.post(url + "/analyses", headers=h, json=request)
    assert response.status_code == 200, response.text
    assert (
        c.post(
            url + "/analyses", headers=h, json={**request, "model_backend": "authorized-cloud"}
        ).status_code
        == 403
    )
    tid = response.json()["data"]["id"]
    assert finish(worker, tid) == "succeeded"
    page = c.get(url + "/knowledge-units", headers=h, params=scope)
    assert page.status_code == 200, page.text
    return c, h, url, worker, scope, page.json()["data"], body


def test_individual_reviews_merge_union_revoke_and_coverage(pg, tmp_path, monkeypatch):
    c, h, url, worker, scope, page, body = setup_units(pg, tmp_path, monkeypatch)
    units = page["items"]
    assert len(units) >= 2 and all(u["review_status"] == "pending" for u in units)
    before = pg.execute("SELECT count(*) FROM brainhub.book_analysis_nodes")
    report = c.get(url + "/knowledge-coverage", headers=h, params=scope).json()["data"]
    assert (
        report["semantic_coverage"] is None and report["semantic_acceptance"] == "not-established"
    )
    assert report["sections"][0]["processed_chunks"] > 0
    assert report["sections"][0]["accepted"] == 0
    assert report["sections"][1]["task_status"] == "not-started"
    merge = {
        **scope,
        "unit_ids": [u["id"] for u in units[:2]],
        "name": "Fictional canonical term",
        "expected_review_versions": {u["id"]: 1 for u in units[:2]},
        "statement": "Fictional combined definition.",
        "reason": "Human checked equivalence",
    }
    assert c.post(url + "/knowledge-merges", headers=h, json=merge).status_code == 409
    with monkeypatch.context() as audit_failure:

        def fail_audit(*args):
            raise PlatformError(503, "FIXTURE_AUDIT_FAILURE", "Fictional audit unavailable")

        audit_failure.setattr(BookKnowledgeService, "_audit", fail_audit)
        review = {
            **scope,
            "unit_id": units[0]["id"],
            "status": "accepted",
            "expected_version": 0,
            "reason": "Fictional check",
        }
        assert c.put(url + "/knowledge-units/review", headers=h, json=review).status_code == 503
        assert pg.execute("SELECT count(*) FROM brainhub.book_unit_reviews") == [(0,)]
        assert pg.execute("SELECT count(*) FROM brainhub.book_unit_review_events") == [(0,)]
    for unit in units[:2]:
        review = {
            **scope,
            "unit_id": unit["id"],
            "status": "accepted",
            "expected_version": 0,
            "reason": "Fictional evidence and conditions verified",
        }
        assert c.put(url + "/knowledge-units/review", headers=h, json=review).status_code == 200
        assert c.put(url + "/knowledge-units/review", headers=h, json=review).status_code == 409
    beta, beta_token = login(c, "fixture_beta")
    assert c.get(url + "/knowledge-units", headers=beta, params=scope).status_code in (403, 404)
    assert c.post(url + "/knowledge-merges", headers=beta, json=merge).status_code in (403, 404)
    pg.execute(
        "INSERT INTO brainhub.memberships(workspace_id,user_id,role) VALUES(%s,%s,'member') RETURNING user_id",
        (pg.first["workspace_id"], pg.second["user_id"]),
    )
    with transaction(pg.settings.business_dsn, "app", token_hash(beta_token)) as conn:
        assert (
            conn.execute("SELECT count(*) AS n FROM brainhub.book_unit_reviews").fetchone()["n"]
            == 0
        )
        assert (
            conn.execute(
                "SELECT brainhub.own_book_unit(%s,%s,%s,%s,%s) AS ok",
                (
                    pg.first["workspace_id"],
                    url.rsplit("/", 1)[1],
                    units[0]["task_id"],
                    units[0]["position"],
                    units[0]["unit_index"],
                ),
            ).fetchone()["ok"]
            is False
        )
    result = c.post(url + "/knowledge-merges", headers=h, json=merge)
    assert result.status_code == 200, result.text
    stale = {**merge, "expected_review_versions": {u["id"]: 0 for u in units[:2]}}
    assert c.post(url + "/knowledge-merges", headers=h, json=stale).status_code == 409
    saved = result.json()["data"]
    assert saved["originals_unchanged"] and saved["unit"]["published"] is False
    assert saved["unit"]["conditions"] == ["dry fictional box"]
    assert saved["unit"]["exceptions"] == ["damaged fictional box"]
    assert all(e in saved["unit"]["evidence"] for u in units[:2] for e in u["evidence"])
    assert c.post(url + "/knowledge-merges", headers=h, json=merge).status_code == 409
    assert pg.execute("SELECT count(*) FROM brainhub.book_analysis_nodes") == before
    assert (
        c.get(url + "/knowledge-coverage", headers=h, params=scope).json()["data"][
            "effective_merges"
        ]
        == 1
    )
    reject = {
        **scope,
        "unit_id": units[0]["id"],
        "status": "rejected",
        "expected_version": 1,
        "reason": "Human found a missing exception",
    }
    assert c.put(url + "/knowledge-units/review", headers=h, json=reject).status_code == 200
    assert (
        c.get(url + "/knowledge-coverage", headers=h, params=scope).json()["data"][
            "effective_merges"
        ]
        == 0
    )
    audited = c.get(url + "/knowledge-units", headers=h, params=scope).json()["data"]["items"][0][
        "review_history"
    ]
    assert [event["version"] for event in audited] == [2, 1]
    revoke = {**scope, "expected_version": 1}
    assert (
        c.put(
            url + "/knowledge-merges/" + saved["id"] + "/revoke", headers=h, json=revoke
        ).status_code
        == 200
    )
    assert (
        c.put(
            url + "/knowledge-merges/" + saved["id"] + "/revoke", headers=h, json=revoke
        ).status_code
        == 409
    )
    changed = {**body, "expected_version": 1}
    assert c.put(url + "/structure", headers=h, json=changed).status_code == 200
    assert c.get(url + "/knowledge-coverage", headers=h, params=scope).status_code == 409
    assert pg.execute("SELECT count(*) FROM brainhub.knowledge_revisions") == [(0,)]


def test_semantic_suggestions_are_explicit_offline_bounded_and_fail_closed(
    pg, tmp_path, monkeypatch
):
    c, h, url, worker, scope, page, body = setup_units(pg, tmp_path, monkeypatch)
    monkeypatch.setattr(LocalOnnxEmbedding, "ensure_local", lambda _: "fictional-encoder")
    monkeypatch.setattr(
        LocalOnnxEmbedding, "embed", lambda _, texts: [[1.0] + [0.0] * 7 for _ in texts]
    )
    result = c.post(url + "/semantic-duplicates", headers=h, json=scope)
    assert result.status_code == 200, result.text
    data = result.json()["data"]
    assert data["items"] and data["method"] == "local-onnx-cosine" and data["calibrated"] is False
    assert data["semantic_equivalence"] == "requires-human-confirmation"
    monkeypatch.setattr(
        LocalOnnxEmbedding, "ensure_local", lambda _: (_ for _ in ()).throw(ValueError("fixture"))
    )
    result = c.post(url + "/semantic-duplicates", headers=h, json=scope)
    assert (
        result.status_code == 503 and result.json()["error"]["code"] == "LOCAL_EMBEDDING_NOT_READY"
    )
    assert pg.execute("SELECT count(*) FROM brainhub.book_unit_merges") == [(0,)]


def test_real_parser_table_context_reaches_restricted_worker(pg, tmp_path, monkeypatch):
    import hashlib

    fitz = pytest.importorskip("fitz")
    from test_postgres import m3_book
    from brainhub.worker.runtime import TaskWorker

    c, h, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch)
    url = base + "/books/" + bid
    with fitz.open() as document:
        page = document.new_page()
        for x in (70, 210, 350):
            page.draw_line((x, 100), (x, 180))
        for y in (100, 140, 180):
            page.draw_line((70, y), (350, y))
        for x, y, text in [
            (80, 125, "Fictional key"),
            (220, 125, "Fictional value"),
            (80, 165, "Alpha"),
            (220, 165, "Dry only"),
        ]:
            page.insert_text((x, y), text)
        data = document.tobytes()
    uploaded = c.post(
        url + "/uploads",
        headers=h,
        json={
            "filename": "fictional-table.pdf",
            "content_type": "application/pdf",
            "expected_size": len(data),
            "expected_sha256": hashlib.sha256(data).hexdigest(),
        },
    )
    assert uploaded.status_code == 200, uploaded.text
    uid = uploaded.json()["data"]["id"]
    assert c.put(base + "/uploads/" + uid + "/content", headers=h, content=data).status_code == 200
    assert c.post(base + "/uploads/" + uid + "/complete", headers=h, json={}).status_code == 200
    worker = TaskWorker(pg.worker_dsn, explicit_models_only=True)
    tid = c.post(url + "/parse", headers=h, json={"payload": {}}).json()["data"]["id"]
    assert worker.run_once(tid) == "succeeded"
    snapshot = c.get(url + "/structure", headers=h).json()["data"]
    did = snapshot["document_id"]
    structure = {
        "document_id": did,
        "expected_version": 0,
        "sections": [
            {
                "id": "section-1",
                "title": "Fictional table",
                "level": 1,
                "range_precision": "physical-page",
                "start": 1,
                "end": 1,
            }
        ],
    }
    assert c.put(url + "/structure", headers=h, json=structure).status_code == 200
    seen = []
    monkeypatch.setattr(
        KnowledgeModel,
        "__init__",
        lambda self, *a: setattr(
            self,
            "identity",
            {"model": "fixture", "model_fingerprint": "fixture", "prompt_version": "fixture"},
        ),
    )

    def table_extract(self, sources, operation):
        seen.extend(sources)
        return fake_extract(self, sources, operation)

    monkeypatch.setattr(KnowledgeModel, "summarize", table_extract)
    request = {
        "document_id": did,
        "structure_version": 1,
        "operation": "knowledge-extraction",
        "section_id": "section-1",
        "model_backend": "local-ollama",
    }
    response = c.post(url + "/analyses", headers=h, json=request)
    assert response.status_code == 200, response.text
    assert finish(worker, response.json()["data"]["id"]) == "succeeded"
    contexts = [
        s["table_context"] for s in seen if s.get("table_context", {}).get("status") == "unverified"
    ]
    assert contexts and contexts[0]["rows"] == [
        ["Fictional key", "Fictional value"],
        ["Alpha", "Dry only"],
    ]
    assert all(e["chunk_id"] and e["quote"] for e in contexts[0]["evidence"])
