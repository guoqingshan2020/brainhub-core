"""Offline development pipeline gates and their explicit limitations."""

import copy
import json
import urllib.request

import pytest

from scripts import check_fact_distillation as fact


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(fact, "ARTIFACTS", tmp_path / "artifacts")
    monkeypatch.setattr(fact, "REPORT", tmp_path / "report.json")
    monkeypatch.setattr(fact.cloud, "load_key", lambda: "fictional-key")
    monkeypatch.setattr(urllib.request.OpenerDirector, "open",
                        lambda *args, **kw: pytest.fail("Unexpected network"))


def response(data):
    return {"choices": [{"finish_reason": "stop", "message": {
        "content": json.dumps(data, ensure_ascii=False)}}]}


def plan(case):
    return [{"sentence_id": i, "quote": source}
            for i, source in enumerate(case["sentences"])]


def candidates(case):
    # Deliberately mechanical fake candidates test guards, not cloud quality.
    return [{"sentence_id": i, "quote": source, "source_index": 0, "title": "虚构",
             "body": "；".join(case["protected"][i])}
            for i, source in enumerate(case["sentences"])]


def test_exact_source_plans_and_reordering():
    for case in fact.CASES:
        assert fact.validate_plan(response({"facts": list(reversed(plan(case)))}), case) == plan(case)


@pytest.mark.parametrize("mutation", [
    lambda rows: rows.pop(),
    lambda rows: rows[0].update(sentence_id=1),
    lambda rows: rows[0].update(sentence_id=True),
    lambda rows: rows[0].update(quote="没有出现在来源中的虚构句子。"),
    lambda rows: rows[0].update(extra="forbidden"),
])
def test_invalid_source_plan_rejected(mutation):
    case = fact.CASES[0]
    rows = plan(case)
    mutation(rows)
    with pytest.raises(fact.FactError):
        fact.validate_plan(response({"facts": rows}), case)


def test_valid_development_guards_on_mechanical_candidates():
    for case in fact.CASES:
        _, result = fact.validate_cards(response({"cards": candidates(case)}), case)
        assert result["passed"]


@pytest.mark.parametrize("append,code", [
    ("；必须立即执行", "FACT_DEGREE_ADDED"),
    ("；确保安全", "FACT_DEGREE_ADDED"),
    ("；还需等待5秒", "FACT_NUMBER_ADDED"),
    ("；共需折叠四次", "FACT_NUMBER_ADDED"),
])
def test_added_degree_and_numbers_are_rejected(append, code):
    case = fact.CASES[0]
    rows = candidates(case)
    rows[0]["body"] += append
    _, result = fact.validate_cards(response({"cards": rows}), case)
    assert not result["passed"]
    assert code in result["facts"][0]["codes"]


@pytest.mark.parametrize("changed", ["测量", "不测量", "测量完成", "没有要求测量"])
def test_past_unmeasured_cannot_be_replaced_by_rule(changed):
    case = fact.CASES[0]
    rows = candidates(case)
    rows[1]["body"] = changed + "承重"
    _, result = fact.validate_cards(response({"cards": rows}), case)
    assert not result["passed"]
    assert "FACT_CONDITION_OR_NEGATION_MISSING" in result["facts"][1]["codes"]


def test_punctuation_only_copy_is_not_rewrite():
    case = fact.CASES[0]
    rows = candidates(case)
    rows[0]["body"] = rows[0]["quote"].replace("，", " ").replace("。", "！")
    _, result = fact.validate_cards(response({"cards": rows}), case)
    assert "FACT_NONVERBATIM_INVALID" in result["facts"][0]["codes"]


def test_swapped_operation_roles_are_rejected():
    case = fact.CASES[2]
    rows = candidates(case)
    rows[0]["body"] = "先厚度再直径"
    _, result = fact.validate_cards(response({"cards": rows}), case)
    assert "FACT_ORDER_INVALID" in result["facts"][0]["codes"]


def test_source_index_boolean_is_rejected():
    case = fact.CASES[0]
    rows = candidates(case)
    rows[0]["source_index"] = True
    with pytest.raises(fact.FactError):
        fact.validate_cards(response({"cards": rows}), case)


def test_generic_addition_is_still_not_proven_safe():
    # This example intentionally demonstrates the finite guards are not a semantic proof.
    case = fact.CASES[0]
    rows = candidates(case)
    rows[0]["body"] += "；建议旁边摆放红色纸盒"
    _, result = fact.validate_cards(response({"cards": rows}), case)
    assert result["passed"]


def test_preflight_never_creates_transport_or_consumes_budget(monkeypatch):
    monkeypatch.setattr(fact, "DevelopmentClient", lambda *a: pytest.fail("No transport"))
    report = fact.run()
    assert report["status"] == "preflight-only" and not report["cloud_calls"]
    assert not fact.ARTIFACTS.exists()


def test_two_stage_calls_fixed_sources_and_one_shot_state(monkeypatch):
    calls = []
    def post(self, route, data):
        case = fact.CASES[len(calls) // 2]
        stage = len(calls) % 2
        calls.append(copy.deepcopy(data))
        self.attempted += 1
        self.successful += 1
        return response({"facts": plan(case)} if stage == 0 else {"cards": candidates(case)})
    monkeypatch.setattr(fact.DevelopmentClient, "post", post)
    report = fact.run(True)
    assert report["passed"] and report["requests_attempted"] == 6
    assert report["scope"] == "development-not-holdout"
    assert report["acceptance"] == "not-established"
    for i, case in enumerate(fact.CASES):
        assert json.loads(calls[2 * i + 1]["messages"][1]["content"]) == plan(case)
        assert "protected" not in calls[2 * i]["messages"][1]["content"]
    assert fact.run(True)["status"] == "not-executed"
    assert len(calls) == 6


def test_invalid_plan_never_reaches_rewrite_and_no_retry(monkeypatch):
    calls = []
    def post(self, route, data):
        self.attempted += 1
        calls.append(data)
        return response({"facts": []})
    monkeypatch.setattr(fact.DevelopmentClient, "post", post)
    report = fact.run(True)
    assert not report["passed"] and len(calls) == 3
    assert all(row["code"] == "FACT_SCHEMA_INVALID" for row in report["cases"])


def test_transport_bounds():
    client = fact.DevelopmentClient("beijing", "fictional-key")
    with pytest.raises(fact.cloud.CloudError, match="CLOUD_REQUEST_LIMIT"):
        client.post("embeddings", {})
    client.attempted = 6
    with pytest.raises(fact.cloud.CloudError, match="CLOUD_REQUEST_LIMIT"):
        client.post("chat/completions", {})


def test_error_text_is_sanitized(monkeypatch):
    def fail(self, *args):
        self.attempted += 1
        raise fact.FactError("fictional-private-error-body")
    monkeypatch.setattr(fact.DevelopmentClient, "post", fail)
    report = fact.run(True)
    assert "fictional-private" not in json.dumps(report)
    assert all(row["code"] == "CLOUD_CHECK_FAILED" for row in report["cases"])
