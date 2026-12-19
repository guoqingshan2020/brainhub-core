"""Opt-in real private model -> restricted worker -> temporary PG review/evidence.

Uses only fictional content and disposable database/objects. No publication, Vault or cloud calls.
Upload scan is disabled in this narrowly scoped model test, not a full upload security acceptance.
"""

import os
import pytest
from test_postgres import pg as disposable_database, m3_book, login  # noqa: F401
from brainhub.platform.local_model import LocalModel
from brainhub.platform.model_quality import DISTILLATION_CASES, grade_distillation
from brainhub.worker.runtime import TaskWorker

pytestmark = [pytest.mark.postgres, pytest.mark.live_services]


@pytest.fixture(autouse=True)
def opt_in():
    if os.environ.get("BRAINHUB_TEST_REAL_DISTILLATION") != "1":
        pytest.skip("explicit synthetic private-model pipeline acceptance not enabled")


def test_real_model_worker_review_evidence_budget_and_acl(request, tmp_path, monkeypatch):
    pg = request.getfixturevalue("disposable_database")
    case = DISTILLATION_CASES[0]
    model = LocalModel()
    fingerprint = model.ensure_local()
    monkeypatch.setenv("BRAINHUB_STORAGE_BACKEND", "local")
    client, headers, base, bid, _, _ = m3_book(
        pg, tmp_path, monkeypatch, content=case["text"].encode("utf-8")
    )
    worker = TaskWorker(pg.worker_dsn)
    response = client.post(base + f"/books/{bid}/parse", headers=headers, json={"payload": {}})
    assert response.status_code == 200
    assert worker.run_once() == "succeeded"
    monkeypatch.setenv("BRAINHUB_DISTILLATION_BACKEND", "local-ollama")
    response = client.post(base + f"/books/{bid}/distill", headers=headers, json={"payload": {}})
    assert response.status_code == 200
    task = response.json()["data"]
    assert worker.run_once() == "succeeded"
    result = pg.execute("SELECT result FROM brainhub.distillation_runs")[0][0]
    assert result["method"] == "local-ollama-v1"
    assert result["model"] == model.model and result["model_fingerprint"] == fingerprint
    assert result["prompt_version"] == model.prompt_version
    assert result["output_mode"] == model.output_mode
    assert result["coverage"] == "all-chunks-processed"
    assert 0 < result["prompt_tokens"] <= 8192
    assert 0 < result["completion_tokens"] <= 1536
    assert pg.execute("SELECT sum(tokens) FROM brainhub.model_reservations") == [(9728,)]
    rows = pg.execute(
        "SELECT r.body,e.quote,ch.content,r.status FROM brainhub.knowledge_revisions r JOIN brainhub.revision_evidence e ON e.revision_id=r.id JOIN brainhub.parsed_chunks ch ON ch.id=e.chunk_id"
    )
    assert rows and all(
        quote in source and body != quote and status == "review"
        for body, quote, source, status in rows
    )
    assert grade_distillation(case, [{"body": body, "quote": quote} for body, quote, _, _ in rows])[
        "passed"
    ]
    assert pg.execute("SELECT count(*) FROM brainhub.cards") == [(0,)]
    assert pg.execute("SELECT count(*) FROM brainhub.embedding_index") == [(0,)]
    assert (
        client.get(base + "/search", headers=headers, params={"q": "回忆"}).json()["data"]["items"]
        == []
    )
    other, _ = login(client, "fixture_beta")
    assert client.get(base + f"/tasks/{task['id']}", headers=other).status_code == 404
    assert client.get(base + "/candidates", headers=other).status_code == 404
    assert client.get(base + f"/books/{bid}", headers=other).status_code == 404
    assert worker.run_once() is None
    assert len(pg.execute("SELECT id FROM brainhub.knowledge_revisions")) == len(rows)
