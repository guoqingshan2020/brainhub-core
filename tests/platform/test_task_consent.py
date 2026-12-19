"""Disposable DB and fictional sources; no network or real cloud calls."""
import json

import psycopg
import pytest
from test_postgres import pg as postgres_fixture, login, m3_book

from brainhub.worker.runtime import TaskWorker
from brainhub.platform.cloud_model import AuthorizedCloudModel, MODEL
from brainhub.platform.db import transaction
from brainhub.platform.security import token_hash

pg = postgres_fixture
pytestmark = pytest.mark.postgres


def prepared(pg, tmp_path, monkeypatch):
    client, headers, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch,
        content="固定虚构材料：只有纸盒干燥时才开始装配。".encode())
    assert client.post(base+f"/books/{bid}/parse", headers=headers, json={"payload": {}}).status_code == 200
    worker = TaskWorker(pg.worker_dsn, explicit_models_only=True)
    assert worker.run_once() == "succeeded"
    options = client.get(base+f"/books/{bid}/distillation-options", headers=headers).json()["data"]
    return client, headers, base, bid, worker, options


def enable(pg, client, enabled=True):
    admin, _ = login(client, "fixture_admin")
    return client.put(f"/api/v1/admin/workspaces/{pg.first['workspace_id']}/model-policy",
                      headers=admin, json={"cloud_enabled": enabled})


def body(options):
    return {"payload": {}, "model_backend": "authorized-cloud", "cloud_consent": True,
            "document_sha256": options["document_sha256"]}


def test_large_book_options_keep_tenant_isolation(pg, tmp_path, monkeypatch):
    c, h, base, bid, _, _ = prepared(pg, tmp_path, monkeypatch)
    wid = pg.first["workspace_id"]
    with psycopg.connect(pg.admin_dsn) as conn:
        conn.execute("""INSERT INTO brainhub.parsed_chunks
            (id,workspace_id,document_id,ordinal,content)
            SELECT gen_random_uuid(),workspace_id,id,n,'Fictional assembly step'
            FROM brainhub.parsed_documents CROSS JOIN generate_series(1,4000) n
            WHERE workspace_id=%s AND book_id=%s""", (wid, bid))
    session = token_hash(h["Authorization"].split()[1])
    with transaction(pg.settings.business_dsn, "app", session) as conn:
        conn.execute("SET LOCAL statement_timeout='2s'")
        assert conn.execute("SELECT count(*) AS n FROM brainhub.parsed_chunks WHERE workspace_id=%s", (wid,)).fetchone()["n"] == 4001
    result = c.get(base+f"/books/{bid}/distillation-options", headers=h)
    assert result.status_code == 200
    assert result.json()["data"]["chunks_total"] == 4001
    beta, _ = login(c, "fixture_beta")
    with transaction(pg.settings.business_dsn, "app", token_hash(beta["Authorization"].split()[1])) as conn:
        assert conn.execute("SELECT count(*) AS n FROM brainhub.parsed_chunks").fetchone()["n"] == 0
    with psycopg.connect(pg.admin_dsn) as conn:
        conn.execute("UPDATE brainhub.memberships SET status='removed' WHERE workspace_id=%s", (wid,))
    with transaction(pg.settings.business_dsn, "app", session) as conn:
        assert conn.execute("SELECT count(*) AS n FROM brainhub.parsed_chunks").fetchone()["n"] == 0


def test_cloud_two_layer_consent_and_document_version(pg, tmp_path, monkeypatch):
    c, h, base, bid, worker, options = prepared(pg, tmp_path, monkeypatch)
    assert not options["cloud_enabled"]
    assert options["chunks_total"] == 1 and options["batches_total"] == 1
    assert options["reservation_tokens_total"] == 9728 and options["daily_token_limit"] == 100000
    url = base+f"/books/{bid}/distill"
    assert c.post(url, headers=h, json=body(options)).status_code == 403
    assert c.put(f"/api/v1/admin/workspaces/{pg.first['workspace_id']}/model-policy", headers=h,
                 json={"cloud_enabled": True}).status_code == 403
    assert enable(pg, c).status_code == 200
    assert c.post(url, headers=h, json={**body(options), "cloud_consent": False}).status_code == 422
    assert c.post(url, headers=h, json={**body(options), "document_sha256": "a"*64}).status_code == 409
    assert c.post(url, headers=h, json={**body(options), "cloud_consent": "true"}).status_code == 422
    result = c.post(url, headers=h, json=body(options))
    assert result.status_code == 200, result.text
    assert pg.execute("SELECT provider,model,notice_version FROM brainhub.task_cloud_consents") == [("dashscope", "qwen-plus", "cloud-book-v1")]
    assert c.post(url, headers=h, json=body(options)).json()["data"]["id"] == result.json()["data"]["id"]
    tid = result.json()["data"]["id"]
    assert c.get(f"/api/v1/tasks/{tid}/workspace", headers=h).json()["data"]["workspace_id"] == str(pg.first["workspace_id"])
    beta, _ = login(c, "fixture_beta")
    assert c.get(f"/api/v1/tasks/{tid}/workspace", headers=beta).status_code == 404


def test_all_short_batch_checkpoint_needs_no_model_budget(pg, tmp_path, monkeypatch):
    c, h, base, bid, worker, options = prepared(pg, tmp_path, monkeypatch)
    assert enable(pg, c).status_code == 200
    # Use a new fictional parsed document: chunks are immutable after insertion.
    with psycopg.connect(pg.admin_dsn) as conn:
        conn.execute("""INSERT INTO brainhub.parsed_chunks
            (id,workspace_id,document_id,ordinal,content)
            SELECT gen_random_uuid(),workspace_id,id,n,'短句。'
            FROM brainhub.parsed_documents CROSS JOIN generate_series(1,6) n
            WHERE book_id=%s""", (bid,))
    tid = c.post(base+f"/books/{bid}/distill", headers=h, json=body(options)).json()["data"]["id"]
    monkeypatch.setattr(AuthorizedCloudModel, "_post", lambda *_: {
        "model": MODEL, "choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"cards": [
            {"title": "装配", "body": "应在纸盒干燥后装配。", "source_index": 0, "evidence_index": 0}]})}}],
        "usage": {"prompt_tokens": 300, "completion_tokens": 100}})
    assert worker.run_once() == "batch_committed"
    monkeypatch.setattr(AuthorizedCloudModel, "_post", lambda *_: pytest.fail("empty batch must not call provider"))
    assert worker.run_once() == "succeeded"
    assert pg.execute("SELECT count(*) FROM brainhub.model_reservations WHERE task_id=%s", (tid,)) == [(1,)]
    assert pg.execute("SELECT result->>'count',result->>'skip_reason' FROM brainhub.distillation_runs WHERE task_id=%s ORDER BY batch_index", (tid,)) == [('1', 'NO_BOUNDED_EVIDENCE'), ('0', 'NO_BOUNDED_EVIDENCE')]


def test_consented_cloud_pipeline_is_review_only_with_fake_provider(pg, tmp_path, monkeypatch):
    c, h, base, bid, worker, options = prepared(pg, tmp_path, monkeypatch)
    assert enable(pg, c).status_code == 200
    tid = c.post(base+f"/books/{bid}/distill", headers=h, json=body(options)).json()["data"]["id"]
    calls = []
    def fake(self, payload):
        calls.append(payload)
        return {"model": MODEL, "choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"cards": [
            {"title": "装配条件", "body": "装配的必要条件是纸盒干燥。", "source_index": 0, "evidence_index": 0}]})}}],
            "usage": {"prompt_tokens": 300, "completion_tokens": 100}}
    monkeypatch.setattr(AuthorizedCloudModel, "_post", fake)
    assert worker.run_once() == "succeeded"
    assert len(calls) == 1
    assert c.get(base+f"/tasks/{tid}", headers=h).json()["data"]["status"] == "succeeded"
    detail = c.get(base+f"/tasks/{tid}", headers=h).json()["data"]
    assert detail["coverage"]["candidates_total"] == 1
    assert detail["coverage"]["recent_batches"][0]["count"] == 1
    filtered = c.get(base+f"/candidates?task_id={tid}", headers=h)
    assert filtered.status_code == 200
    assert len(filtered.json()["data"]["items"]) == 1
    assert filtered.json()["data"]["items"][0]["task_id"] == tid
    assert filtered.json()["data"]["items"][0]["evidence"]
    assert c.get(base+f"/candidates?task_id={tid}&offset=100", headers=h).json()["data"]["items"] == []
    assert c.get(base+f"/candidates?task_id={tid}&offset=-1", headers=h).status_code == 422
    beta, _ = login(c, "fixture_beta")
    assert c.get(base+f"/candidates?task_id={tid}", headers=beta).status_code in (403, 404)
    assert pg.execute("SELECT status FROM brainhub.knowledge_revisions") == [("review",)]
    assert pg.execute("SELECT count(*) FROM brainhub.cards") == [(0,)]
    candidate = c.get(base+"/candidates", headers=h).json()["data"]["items"][0]
    created = c.post(base+"/cards", headers={**h, "Idempotency-Key": "fictional-cloud-card"}, json={"revision_id": candidate["id"]})
    assert created.status_code == 200, created.text
    cid = created.json()["data"]["id"]
    assert c.post(base+f"/cards/{cid}/verify", headers={**h, "Idempotency-Key": "fictional-cloud-verify", "If-Match": '"1"'}).status_code == 200
    assert c.post(base+f"/cards/{cid}/publish", headers={**h, "Idempotency-Key": "fictional-cloud-publish", "If-Match": '"1"'}).status_code == 200
    assert pg.execute("SELECT count(*) FROM brainhub.cards WHERE published_revision_id IS NOT NULL") == [(1,)]


def test_platform_worker_never_replays_legacy_default_model_tasks(pg, tmp_path, monkeypatch):
    c, h, base, bid, worker, options = prepared(pg, tmp_path, monkeypatch)
    legacy = c.post(base+f"/books/{bid}/distill", headers=h, json={"payload": {}})
    assert legacy.status_code == 200
    monkeypatch.setattr(AuthorizedCloudModel, "_post", lambda *_: pytest.fail("no implicit cloud call"))
    assert worker.run_once() is None
    assert c.get(base+f"/tasks/{legacy.json()['data']['id']}", headers=h).json()["data"]["status"] == "queued"


@pytest.mark.parametrize("revoke", ["task", "policy"])
def test_revocation_blocks_provider_before_next_batch(pg, tmp_path, monkeypatch, revoke):
    c, h, base, bid, worker, options = prepared(pg, tmp_path, monkeypatch)
    enable(pg, c)
    tid = c.post(base+f"/books/{bid}/distill", headers=h, json=body(options)).json()["data"]["id"]
    monkeypatch.setattr(AuthorizedCloudModel, "_post", lambda *_: pytest.fail("provider must not be called"))
    if revoke == "task":
        assert c.post(base+f"/tasks/{tid}/revoke-cloud", headers=h).status_code == 204
        assert worker.run_once() is None
        assert c.get(base+f"/tasks/{tid}", headers=h).json()["data"]["status"] == "cancelled"
    else:
        enable(pg, c, False)
        assert worker.run_once() == "failed"
        assert c.get(base+f"/tasks/{tid}", headers=h).json()["data"]["error_code"] == "CLOUD_CONSENT_REVOKED"


def test_cookie_refresh_csrf_protection_and_logout(pg):
    c = pg.client()
    result = c.post("/api/v1/auth/login", headers={"X-BrainHub-Client": "web"},
        json={"login_name": "fixture_alpha", "password": "Fixture-password-123"})
    assert result.status_code == 200
    assert "HttpOnly" in result.headers.get_list("set-cookie")[0]
    assert result.headers["cache-control"] == "no-store"
    assert c.get("/api/v1/auth/me", headers={"X-BrainHub-Client": "web"}).status_code == 200
    assert c.get("/api/v1/auth/me").status_code == 401
    assert c.get("/api/v1/auth/me", headers={"X-BrainHub-Client": "web", "Sec-Fetch-Site": "cross-site"}).status_code == 401
    assert c.post("/api/v1/auth/logout", headers={"X-BrainHub-Client": "web"}).status_code == 204
    assert c.get("/api/v1/auth/me", headers={"X-BrainHub-Client": "web"}).status_code == 401
