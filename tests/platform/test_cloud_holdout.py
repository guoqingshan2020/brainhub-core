"""Offline holdout protocol safety; never uses actual credentials or the network."""

import json
import urllib.request

import pytest

from scripts import check_cloud_holdout as holdout


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(holdout, "FREEZE", tmp_path / "freeze.json")
    monkeypatch.setattr(holdout, "REPORT", tmp_path / "report.json")
    monkeypatch.setattr(holdout, "ARTIFACTS", tmp_path / "artifacts")
    monkeypatch.setattr(holdout.cloud, "load_key", lambda: "fictional-test-key")
    monkeypatch.setattr(urllib.request.OpenerDirector, "open",
                        lambda *args, **kw: pytest.fail("Unexpected network"))


def fake_client(monkeypatch):
    calls = []

    def post(self, route, payload):
        case = holdout.CASES[len(calls)]
        calls.append(payload)
        self.attempted += 1
        self.successful += 1
        card = {"title": "fictional", "body": "；".join(g[0] for g in case["groups"]),
                "quote": case["text"][:15], "source_index": 0}
        return {"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps({"cards": [card]})}}]}

    monkeypatch.setattr(holdout.HoldoutClient, "post", post)
    return calls


def test_freeze_and_preflight_are_network_free():
    holdout.freeze()
    report = holdout.run()
    assert report["status"] == "preflight-only"
    assert not report["cloud_calls"] and not report["passed"]
    assert not (holdout.ARTIFACTS / "consumed.json").exists()
    assert "fictional-test-key" not in json.dumps(report)


def test_freeze_cannot_overwrite():
    holdout.freeze()
    with pytest.raises(FileExistsError):
        holdout.freeze()


def test_modified_manifest_blocks_before_key_read(monkeypatch):
    holdout.freeze()
    data = json.loads(holdout.FREEZE.read_text())
    data["max_requests"] = 99
    holdout.FREEZE.write_text(json.dumps(data))
    monkeypatch.setattr(holdout.cloud, "load_key", lambda: pytest.fail("Before key access"))
    result = holdout.run(True)
    assert result["code"] == "HOLDOUT_PROTOCOL_OR_LOCAL_STATE_INVALID"
    assert result["requests_attempted"] == 0


def test_changed_prompt_blocks_before_network(monkeypatch):
    holdout.freeze()
    monkeypatch.setattr(holdout.cloud, "SYSTEM_PROMPT", "changed")
    assert holdout.run(True)["status"] == "not-executed"


def test_confirmed_run_uses_exactly_fixed_sources_and_cannot_rerun(monkeypatch):
    holdout.freeze()
    calls = fake_client(monkeypatch)
    report = holdout.run(True)
    assert report["passed"] and report["requests_attempted"] == 4
    assert report["acceptance"] == "not-established"
    assert report["human_semantic_review"] == "pending"
    assert [p["messages"][1]["content"] for p in calls] == [c["text"] for c in holdout.CASES]
    assert len(list(holdout.ARTIFACTS.glob("*.json"))) == 5
    assert all(set(p) == {"model", "max_tokens", "temperature", "enable_thinking",
                          "response_format", "messages"} for p in calls)
    second = holdout.run(True)
    assert second["status"] == "not-executed" and len(calls) == 4


def test_failed_calls_are_not_retried_and_errors_are_sanitized(monkeypatch):
    holdout.freeze()
    def fail(self, *args):
        self.attempted += 1
        raise RuntimeError("fictional-private-secret-response")
    monkeypatch.setattr(holdout.HoldoutClient, "post", fail)
    result = holdout.run(True)
    assert not result["passed"] and result["requests_attempted"] == 4
    assert len(result["cases"]) == 4
    assert "fictional-private" not in json.dumps(result)
    assert holdout.run(True)["status"] == "not-executed"


def test_missing_key_does_not_consume_protocol(monkeypatch):
    holdout.freeze()
    def missing():
        raise holdout.cloud.CloudError("CLOUD_KEY_MISSING")
    monkeypatch.setattr(holdout.cloud, "load_key", missing)
    assert holdout.run(True)["code"] == "CLOUD_KEY_MISSING"
    assert not holdout.ARTIFACTS.exists()


def test_transport_rejects_non_generation_route_and_fifth_request():
    client = holdout.HoldoutClient("beijing", "fictional-test-key")
    with pytest.raises(holdout.cloud.CloudError, match="CLOUD_REQUEST_LIMIT"):
        client.post("embeddings", {})
    client.attempted = 4
    with pytest.raises(holdout.cloud.CloudError, match="CLOUD_REQUEST_LIMIT"):
        client.post("chat/completions", {})


def test_holdout_does_not_reuse_tuning_cases_or_put_rubric_in_payload():
    assert not {c["id"] for c in holdout.CASES} & {c["id"] for c in holdout.cloud.CASES}
    for case in holdout.CASES:
        payload = holdout.cloud.generation_payload(case)
        assert case["text"] not in payload["messages"][0]["content"]
        assert "groups" not in payload and "forbidden" not in payload
