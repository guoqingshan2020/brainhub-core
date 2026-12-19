"""Offline cloud-runner safety; real keys and model requests are forbidden."""

import copy
import json
import urllib.request

import pytest

from scripts import run_cloud_fact_sidecar as runner


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "FREEZE", tmp_path / "freeze.json")
    monkeypatch.setattr(runner, "REPORT", tmp_path / "report.json")
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path / "artifacts")
    monkeypatch.setattr(runner.cloud, "load_key", lambda: "fictional-test-key")
    monkeypatch.setattr(urllib.request.OpenerDirector, "open",
                        lambda *args, **kw: pytest.fail("Unexpected network"))


def fake_base_post(self, route, payload):
    self.attempted += 1
    self.successful += 1
    self.usage.append({"route": route, "prompt_tokens": 1, "completion_tokens": 1,
                       "total_tokens": 2})
    data = json.loads(payload["messages"][1]["content"])
    if "text" in data[0]:
        content = {"facts": [{"sentence_id": row["sentence_id"], "quote": row["text"]}
                             for row in data]}
    else:
        content = {"cards": [{"sentence_id": row["sentence_id"], "quote": row["quote"],
                              "title": "fictional", "body": row["quote"], "source_index": 0}
                             for row in data]}
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content)}}]}


def test_preflight_no_transport_or_consumption(monkeypatch):
    runner.freeze()
    monkeypatch.setattr(runner, "BoundedClient", lambda *a: pytest.fail("No transport"))
    report = runner.run()
    assert report["status"] == "preflight-only" and not report["cloud_calls"]
    assert not runner.ARTIFACTS.exists()


def test_freeze_exclusive_creation():
    runner.freeze()
    with pytest.raises(FileExistsError):
        runner.freeze()


def test_changed_manifest_stops_before_key(monkeypatch):
    runner.freeze()
    frozen = json.loads(runner.FREEZE.read_text())
    frozen["max_requests"] = 100
    runner.FREEZE.write_text(json.dumps(frozen))
    monkeypatch.setattr(runner.cloud, "load_key", lambda: pytest.fail("No key read"))
    assert runner.run(True)["status"] == "not-executed"


def test_changed_payload_blocks_before_network(monkeypatch):
    runner.freeze()
    changed = copy.deepcopy(runner.CASES)
    changed[0]["sentences"] = ("different fictional sentence", *changed[0]["sentences"][1:])
    monkeypatch.setattr(runner, "CASES", changed)
    assert runner.run(True)["requests_attempted"] == 0


def test_six_calls_preserve_both_failures_and_block_rerun(monkeypatch):
    runner.freeze()
    monkeypatch.setattr(runner.cloud.Client, "post", fake_base_post)
    report = runner.run(True)
    assert report["status"] == "live-evaluation" and report["requests_attempted"] == 6
    assert not report["legacy_all_passed"] and not report["sidecar_all_matched"]
    assert not report["automatic_checks_passed"]
    assert report["acceptance"] == "not-established"
    assert len(list(runner.ARTIFACTS.glob("response-*.json"))) == 6
    assert "fictional-test-key" not in json.dumps(report)
    assert all(source not in json.dumps(report, ensure_ascii=False)
               for case in runner.CASES for source in case["sentences"])
    assert runner.run(True)["status"] == "not-executed"


def test_existing_report_blocks_calls(monkeypatch):
    runner.freeze()
    runner.REPORT.write_text("{}")
    monkeypatch.setattr(runner.cloud, "load_key", lambda: pytest.fail("No credentials needed"))
    assert runner.run(True)["requests_attempted"] == 0


def test_missing_key_does_not_consume_protocol(monkeypatch):
    runner.freeze()
    def missing():
        raise runner.cloud.CloudError("CLOUD_KEY_MISSING")
    monkeypatch.setattr(runner.cloud, "load_key", missing)
    assert runner.run(True)["code"] == "CLOUD_KEY_MISSING"
    assert not runner.ARTIFACTS.exists()


def test_allowlist_no_duplicate_no_embedding_and_request_limit(monkeypatch):
    runner.ARTIFACTS.mkdir()
    monkeypatch.setattr(runner.cloud.Client, "post", fake_base_post)
    client = runner.BoundedClient("beijing", "fictional-test-key")
    payloads = runner.allowed_payloads()
    for payload in payloads:
        client.post("chat/completions", payload)
    assert client.attempted == 6
    with pytest.raises(runner.cloud.CloudError, match="CLOUD_REQUEST_LIMIT"):
        client.post("chat/completions", payloads[0])
    other = runner.BoundedClient("beijing", "fictional-test-key")
    for route, payload in (("embeddings", payloads[0]), ("chat/completions", {})):
        with pytest.raises(runner.cloud.CloudError, match="CLOUD_REQUEST_LIMIT"):
            other.post(route, payload)
    assert other.attempted == 0


def test_failed_request_not_retried(monkeypatch):
    def fail(self, *args):
        self.attempted += 1
        raise runner.cloud.CloudError("CLOUD_NETWORK_FAILED")
    monkeypatch.setattr(runner.cloud.Client, "post", fail)
    client = runner.BoundedClient("beijing", "fictional-test-key")
    payload = runner.allowed_payloads()[0]
    with pytest.raises(runner.cloud.CloudError, match="CLOUD_NETWORK_FAILED"):
        client.post("chat/completions", payload)
    with pytest.raises(runner.cloud.CloudError, match="CLOUD_REQUEST_LIMIT"):
        client.post("chat/completions", payload)
    assert client.attempted == 1


def test_plan_failure_skips_rewrites_no_error_leak(monkeypatch):
    runner.freeze()
    def fail(self, *args):
        self.attempted += 1
        raise RuntimeError("fictional-private-provider-error")
    monkeypatch.setattr(runner.cloud.Client, "post", fail)
    report = runner.run(True)
    assert report["requests_attempted"] == 3
    assert all(row["assessment"] is None for row in report["cases"])
    assert "fictional-private" not in json.dumps(report)
    assert not report["automatic_checks_passed"]


def test_no_reuse_of_previous_holdout_sources():
    from scripts.check_cloud_holdout import CASES as used
    assert not {s for c in runner.CASES for s in c["sentences"]} & {c["text"] for c in used}
    assert len(runner.allowed_payloads()) == 6
    assert all(p["max_tokens"] == 1536 for p in runner.allowed_payloads())
