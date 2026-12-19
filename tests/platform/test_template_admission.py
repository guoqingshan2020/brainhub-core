"""Offline source-boundary regressions, no production data or cloud transport."""

import json
import sys

import pytest

from brainhub.platform import constrained_cards as templates
from brainhub.platform import template_admission as admission
from scripts import check_template_boundary as audit


@pytest.mark.parametrize("name,source,expected", audit.SOURCES, ids=[c[0] for c in audit.SOURCES])
def test_source_decisions(name, source, expected):
    result = admission.assess_source(source)
    assert result["eligible"] == expected
    assert result["review_required"]
    assert result["semantic_acceptance"] == "not-established"
    assert source not in json.dumps(result, ensure_ascii=False)


@pytest.mark.parametrize("name,source,body,expected", audit.MUTATIONS,
                         ids=[c[0] for c in audit.MUTATIONS])
def test_new_mutations_never_gain_acceptance(name, source, body, expected):
    result = audit.rules.compare_constraints(source, body)
    assert (result["status"] == "supported_constraints_match") == expected
    assert result["review_required"] and result["semantic_acceptance"] == "not-established"


@pytest.mark.parametrize("source", [None, True, 123, "", "a" * 2001])
def test_invalid_source_never_eligible(source):
    assert not admission.assess_source(source)["eligible"]


@pytest.mark.parametrize("sources", [None, True, "sentence", [], ["x"] * 7])
def test_collection_contract(sources):
    with pytest.raises(admission.AdmissionError, match="TEMPLATE_ADMISSION_INVALID_INPUT"):
        admission.assess_sources(sources)


def test_flagged_spans_are_original_offsets():
    source = "  只有纸筒未受潮且两端平整时，才开始拼接。  "
    result = admission.assess_source(source)
    assert result["codes"] == ["SOURCE_OPAQUE_SLOT_REVIEW_REQUIRED"]
    assert result["flagged_slots"]
    for flag in result["flagged_slots"]:
        assert flag["role"] == "condition_a"
        assert source[flag["start"]:flag["end"]] == "纸筒未受潮"


def test_mixed_batch_quarantines_before_plan_or_render(monkeypatch):
    def forbidden(*_):
        pytest.fail("renderer must not receive rejected sources")
    monkeypatch.setattr(templates, "render_plan", forbidden)
    with pytest.raises(admission.AdmissionError, match="TEMPLATE_ADMISSION_REVIEW_REQUIRED"):
        admission.render_admitted_plan([audit.PAST, audit.SOURCES[4][1]], None)


def test_guarded_output_honest_metadata():
    sources = [audit.PAST, audit.CONDITION, audit.ORDER, audit.COMPARE]
    plan = {"facts": [{"sentence_id": i, "template": next(iter(option))}
                      for i, option in enumerate(templates.source_options(sources))]}
    cards = admission.render_admitted_plan(sources, plan)
    assert len(cards) == 4
    assert all(c["admission_version"] == admission.VERSION for c in cards)
    assert all(c["model_role"] == "template-selection-only" and c["review_required"]
               and c["acceptance"] == "not-established" for c in cards)
    assert "admission_version" not in templates.render_plan(sources, plan)[0]


def test_renderer_failures_not_hidden():
    with pytest.raises(templates.TemplateError, match="TEMPLATE_PLAN_INVALID"):
        admission.render_admitted_plan([audit.PAST], {"facts": []})


def test_audit_report_no_source_text_and_stable_counts():
    report = audit.run()
    assert report["passed"] and report["source_cases_count"] == 18
    assert report["mutation_cases_count"] == 16
    assert report["newly_quarantined"] > 0
    text = json.dumps(report, ensure_ascii=False)
    assert all(source not in text for _, source, _ in audit.SOURCES)
    assert report["cloud_calls"] is False
    assert report["human_semantic_review"] == "pending"


def test_report_exclusive_write(tmp_path, monkeypatch, capsys):
    target = tmp_path / "audit.json"
    monkeypatch.setattr(sys, "argv", ["audit", "--report", str(target)])
    assert audit.main() == 0
    original = target.read_bytes()
    with pytest.raises(FileExistsError):
        audit.main()
    assert target.read_bytes() == original
    capsys.readouterr()
