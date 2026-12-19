"""Dual assessment never overwrites legacy scores or makes a publication decision."""

import copy
import json
import urllib.request

import pytest

from scripts import check_fact_sidecar as sidecar


@pytest.fixture(autouse=True)
def no_network_or_credentials(monkeypatch):
    monkeypatch.setattr(urllib.request.OpenerDirector, "open",
                        lambda *args, **kw: pytest.fail("No network"))
    monkeypatch.setattr(sidecar.legacy.cloud, "load_key", lambda: pytest.fail("No key access"))


def test_dual_assessment_preserves_exact_legacy_failure():
    candidate = sidecar.response(sidecar.BODIES)
    _, old = sidecar.legacy.validate_cards(candidate, sidecar.CASE)
    result = sidecar.assess(candidate, sidecar.CASE)
    assert not old["passed"] and result["legacy"] == old
    assert result["sidecar"]["status"] == "supported_constraints_match"
    assert result["acceptance"] == "not-established" and result["review_required"]


def test_legacy_pass_cannot_mask_changed_object():
    candidate = sidecar.response(sidecar.LEGACY_PASS_BODIES)
    _, old = sidecar.legacy.validate_cards(candidate, sidecar.CASE)
    result = sidecar.assess(candidate, sidecar.CASE)
    assert old["passed"] and result["legacy"] == old
    assert result["sidecar"]["status"] == "rejected"
    assert "object" in result["sidecar"]["facts"][0]["changed_roles"]


@pytest.mark.parametrize("mutation", [
    lambda rows: rows[0].update(quote="伪造的完整来源引用不应被放行。"),
    lambda rows: rows[0].update(source_index=True),
    lambda rows: rows[0].update(source_index=1),
    lambda rows: rows[0].update(sentence_id=1),
    lambda rows: rows.pop(),
    lambda rows: rows[0].update(extra="forbidden"),
])
def test_invalid_cards_block_diagnostics(monkeypatch, mutation):
    candidate = sidecar.response(sidecar.BODIES)
    data = json.loads(candidate["choices"][0]["message"]["content"])
    mutation(data["cards"])
    candidate["choices"][0]["message"]["content"] = json.dumps(data)
    monkeypatch.setattr(sidecar.constraints, "compare_constraints",
                        lambda *a: pytest.fail("Input gate must run first"))
    result = sidecar.assess(candidate, sidecar.CASE)
    assert not result["legacy"]["passed"]
    assert result["sidecar"] == {"status": "blocked-by-input", "facts": []}


def test_copy_is_rejected_by_both():
    result = sidecar.assess(sidecar.response(sidecar.CASE["sentences"]), sidecar.CASE)
    assert not result["legacy"]["passed"]
    assert result["sidecar"]["status"] == "rejected"
    assert all(row["codes"] == ["NONVERBATIM_REQUIRED"] for row in result["sidecar"]["facts"])


def test_unknown_appendix_cannot_be_accepted_as_equivalent():
    bodies = (sidecar.LEGACY_PASS_BODIES[0] + "建议增加蓝色盒子。",
              *sidecar.LEGACY_PASS_BODIES[1:])
    result = sidecar.assess(sidecar.response(bodies), sidecar.CASE)
    assert result["sidecar"]["status"] == "needs_review"  # whole unsupported body is not parsed
    assert result["review_required"]


def test_reports_do_not_contain_candidate_text_or_slot_values():
    result = sidecar.assess(sidecar.response(sidecar.BODIES), sidecar.CASE)
    text = json.dumps(result, ensure_ascii=False)
    for body in sidecar.BODIES:
        assert body not in text
    assert "纸板" not in text and "surface" not in text
    for row, source in zip(result["sidecar"]["facts"], sidecar.CASE["sentences"]):
        assert row["source_spans"] is not None
        for slot in row["source_spans"]["slots"]:
            assert 0 <= slot["start"] < slot["end"] <= len(source)


def test_unexpected_failure_is_sanitized_without_altering_legacy(monkeypatch):
    def fail(*args):
        raise RuntimeError("fictional-private-error-and-key")
    monkeypatch.setattr(sidecar.constraints, "compare_constraints", fail)
    result = sidecar.assess(sidecar.response(sidecar.LEGACY_PASS_BODIES), sidecar.CASE)
    assert result["legacy"]["passed"]
    assert result["sidecar"]["status"] == "needs_review"
    assert "fictional-private" not in json.dumps(result)


def test_bad_input_does_not_expose_exception(monkeypatch):
    def fail(*args):
        raise RuntimeError("fictional-private-source")
    monkeypatch.setattr(sidecar.legacy, "validate_cards", fail)
    result = sidecar.assess({}, sidecar.CASE)
    assert result["legacy"]["code"] == "SIDECAR_INPUT_INVALID"
    assert "fictional-private" not in json.dumps(result)


def test_input_objects_not_mutated():
    case = copy.deepcopy(sidecar.CASE)
    candidate = sidecar.response(sidecar.BODIES)
    before = copy.deepcopy((candidate, case))
    sidecar.assess(candidate, case)
    assert (candidate, case) == before


def test_offline_integration_report_not_a_model_evaluation():
    report = sidecar.run()
    assert report["passed"] and len(report["cases"]) == 5
    assert not report["cloud_calls"]
    assert report["model_quality"] == "not-evaluated"
    assert report["acceptance"] == "not-established"


class FakePipeline:
    def __init__(self, invalid_plan=False, fail_rewrite=False):
        self.calls = []
        self.invalid_plan = invalid_plan
        self.fail_rewrite = fail_rewrite

    def post(self, route, payload):
        self.calls.append(copy.deepcopy(payload))
        if len(self.calls) == 1:
            facts = [{"sentence_id": i, "quote": s}
                     for i, s in enumerate(sidecar.CASE["sentences"])]
            return {"choices": [{"finish_reason": "stop", "message": {
                "content": json.dumps({"facts": [] if self.invalid_plan else facts})}}]}
        if self.fail_rewrite:
            raise RuntimeError("fictional-private-provider-response")
        return sidecar.response(sidecar.BODIES)


def test_two_stage_seam_passes_only_validated_source_plan_to_rewrite():
    client = FakePipeline()
    result = sidecar.evaluate_case(client, sidecar.CASE)
    assert len(client.calls) == 2
    assert result["plan"] == {"passed": True, "facts": 3}
    assert not result["assessment"]["legacy"]["passed"]
    assert result["assessment"]["sidecar"]["status"] == "supported_constraints_match"
    facts = json.loads(client.calls[1]["messages"][1]["content"])
    assert [f["quote"] for f in facts] == list(sidecar.CASE["sentences"])
    assert "protected" not in json.dumps(client.calls)


def test_invalid_plan_prevents_rewrite_and_diagnostics(monkeypatch):
    client = FakePipeline(invalid_plan=True)
    monkeypatch.setattr(sidecar, "assess", lambda *a: pytest.fail("No invalid source assessment"))
    result = sidecar.evaluate_case(client, sidecar.CASE)
    assert len(client.calls) == 1 and not result["plan"]["passed"]
    assert result["assessment"] is None


def test_rewrite_failure_not_retried_and_does_not_leak_error():
    client = FakePipeline(fail_rewrite=True)
    result = sidecar.evaluate_case(client, sidecar.CASE)
    assert len(client.calls) == 2 and result["plan"]["passed"]
    assert result["code"] == "SIDECAR_REWRITE_FAILED"
    assert result["assessment"] is None
    assert "fictional-private" not in json.dumps(result)


def test_plan_error_does_not_leak_body():
    class Fail:
        def post(self, *args):
            raise RuntimeError("fictional-private-source")
    result = sidecar.evaluate_case(Fail(), sidecar.CASE)
    assert result["plan"]["code"] == "SIDECAR_PLAN_FAILED"
    assert "fictional-private" not in json.dumps(result)
