"""Strict summary output validation, without network transport."""

import json
from types import SimpleNamespace
import pytest
from brainhub.platform.summary_model import SummaryModel, raw_source
from brainhub.worker.processing import ProcessingError


def model(result):
    m = SummaryModel.__new__(SummaryModel)
    m.backend = "authorized-cloud"
    m.model = "fixture"
    m.identity = {"model": "fixture"}
    m.transport = SimpleNamespace(
        _post=lambda _: {
            "model": "fixture",
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(result)}}],
            "usage": {"prompt_tokens": 200, "completion_tokens": 50},
        }
    )
    return m


def test_summary_preserves_exact_source_and_requires_all_inputs():
    source = raw_source(
        {
            "id": "fictional",
            "content": "Fictional evidence with conditions.",
            "locator": {"page_start": 1},
        }
    )
    result = {
        "title": "Fixture",
        "body": "Fictional summary.",
        "citations": [{"source_index": 0, "evidence_index": 0}],
    }
    assert model(result).summarize([source], "chapter-summary")["evidence"] == [
        source["evidence"][0]
    ]
    with pytest.raises(ProcessingError, match="SUMMARY_EVIDENCE_INVALID"):
        model(result).summarize([source, source], "chapter-summary")
    for index in (-1, True, 999):
        with pytest.raises(ProcessingError):
            model(
                {**result, "citations": [{"source_index": index, "evidence_index": 0}]}
            ).summarize([source], "chapter-summary")


def test_summary_rejects_oversized_input_before_transport():
    m = model({})
    m.transport._post = lambda _: pytest.fail("must not send oversized input")
    with pytest.raises(ProcessingError, match="SUMMARY_INPUT_LIMIT"):
        m.summarize([{"text": "x" * 12001}], "chapter-summary")
