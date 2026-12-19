"""No network, credentials or real knowledge data in runner tests."""

import json

import pytest

from scripts import run_cloud_template_plan as runner


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    for name, value in (("FREEZE", tmp_path / "freeze.json"),
                        ("REPORT", tmp_path / "report.json"), ("ARTIFACTS", tmp_path)):
        monkeypatch.setattr(runner, name, value)
    return tmp_path


def response(case):
    options = runner.constrained_cards.source_options(case["sentences"])
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
        "facts": [{"sentence_id": i, "template": next(iter(allowed))}
                  for i, allowed in enumerate(options)]})}}]}


def test_preflight_no_key_no_network(isolated, monkeypatch):
    runner.freeze()
    monkeypatch.setattr(runner.cloud, "load_key", lambda: pytest.fail("credential access"))
    assert runner.run()["status"] == "preflight-only"
    assert not (isolated / "consumed.json").exists()


def test_freeze_drift_blocks_before_key(isolated, monkeypatch):
    runner.freeze()
    monkeypatch.setattr(runner, "CASES", runner.CASES[:1])
    monkeypatch.setattr(runner.cloud, "load_key", lambda: pytest.fail("credential access"))
    assert runner.run(True)["status"] == "not-executed"


@pytest.mark.parametrize("marker", ["consumed.json", "report.json"])
def test_replay_blocks_before_key(isolated, monkeypatch, marker):
    runner.freeze()
    (isolated / marker).write_text("{}")
    monkeypatch.setattr(runner.cloud, "load_key", lambda: pytest.fail("credential access"))
    assert runner.run(True)["status"] == "not-executed"


@pytest.mark.parametrize("case", runner.CASES)
def test_fixed_cases_render_locally(isolated, case):
    class Fake:
        def post(self, route, data):
            assert route == "chat/completions" and data == runner.payload(case)
            return response(case)
    result = runner.evaluate_case(Fake(), case)
    assert result["passed"] and result["cards"] == 3
    assert result["acceptance"] == "not-established"
    saved = json.loads((isolated / (case["id"] + ".json")).read_text(encoding="utf-8"))
    assert all(c["model_role"] == "template-selection-only" for c in saved["cards"])


def test_bad_response_is_sanitized(isolated):
    class Fake:
        def post(self, *_):
            raise RuntimeError("DO_NOT_LOG_PRIVATE_ERROR")
    result = runner.evaluate_case(Fake(), runner.CASES[0])
    assert not result["passed"] and "PRIVATE" not in json.dumps(result)


def test_budget_allowlist_no_retry(monkeypatch):
    calls = []
    def fake_post(self, route, data):
        self.attempted += 1
        calls.append(data)
        raise runner.cloud.CloudError("CLOUD_NETWORK_FAILED")
    monkeypatch.setattr(runner.cloud.Client, "post", fake_post)
    client = runner.BoundedClient("beijing", "fictional-key")
    for case in runner.CASES:
        data = runner.payload(case)
        with pytest.raises(runner.cloud.CloudError, match="CLOUD_REQUEST_LIMIT"):
            client.post("embeddings", data)
        with pytest.raises(runner.cloud.CloudError, match="CLOUD_NETWORK_FAILED"):
            client.post("chat/completions", data)
        with pytest.raises(runner.cloud.CloudError, match="CLOUD_REQUEST_LIMIT"):
            client.post("chat/completions", data)
    assert len(calls) == 3
    with pytest.raises(runner.cloud.CloudError, match="CLOUD_REQUEST_LIMIT"):
        client.post("chat/completions", {"arbitrary": "not-allowed"})


def test_freeze_exclusive(isolated):
    runner.freeze()
    with pytest.raises(FileExistsError):
        runner.freeze()
