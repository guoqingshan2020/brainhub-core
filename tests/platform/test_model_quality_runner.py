"""Runner reports only sanitized metrics and never silently claims partial success."""

import json
import pytest
from scripts import check_model_quality as runner
from brainhub.worker.processing import ProcessingError


def test_suites_are_independent_and_partial_success_is_not_overall_pass(monkeypatch):
    def fail(factory):
        raise ProcessingError("LOCAL_MODEL_TIMEOUT")

    monkeypatch.setattr(runner, "evaluate_distillation", fail)
    monkeypatch.setattr(
        runner, "evaluate_embeddings", lambda model: {"passed": True, "queries": 12}
    )
    result = runner.run(embedding_factory=lambda: object())
    assert not result["passed"]
    assert result["results"]["distillation"]["code"] == "LOCAL_MODEL_TIMEOUT"
    assert result["results"]["embedding"]["passed"]
    assert not result["business_data_used"] and not result["cloud_calls"]


@pytest.mark.parametrize(
    "error", [ProcessingError("fictional secret input"), RuntimeError("fictional key")]
)
def test_unrecognized_errors_never_escape_in_report(monkeypatch, error):
    def fail(factory):
        raise error

    monkeypatch.setattr(runner, "evaluate_distillation", fail)
    report = json.dumps(runner.run("distillation"))
    assert "fictional" not in report
    assert "MODEL_QUALITY_CHECK_FAILED" in report


def test_cli_requires_explicit_confirmation_before_any_call(monkeypatch):
    monkeypatch.setattr("sys.argv", ["check_model_quality.py"])
    monkeypatch.setattr(runner, "run", lambda *a: pytest.fail("No implicit calls"))
    with pytest.raises(SystemExit) as error:
        runner.main()
    assert error.value.code == 2


def test_missing_model_is_distinct_from_bad_quality(monkeypatch):
    def fail(model):
        raise ProcessingError("LOCAL_EMBEDDING_NOT_READY")

    monkeypatch.setattr(runner, "evaluate_embeddings", fail)
    report = runner.run("embedding", embedding_factory=lambda: object())
    assert report["results"]["embedding"]["code"] == "LOCAL_EMBEDDING_NOT_READY"
