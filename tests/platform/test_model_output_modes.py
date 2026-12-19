"""Explicit compatibility mode must retain validation, identity and lease boundaries."""

import hashlib
import json
from uuid import uuid4

import pytest
from brainhub.platform.local_model import LocalModel, PROMPT_VERSION, SCHEMA, SYSTEM_PROMPT
from brainhub.worker.processing import ProcessingError
from brainhub.worker.batching import verify_generation_identity

INFO = {
    "model_info": {"general.architecture": "fixture"},
    "modelfile": "FROM /fictional/model",
    "details": {"format": "gguf"},
}
SOURCE = "Fictional learners recall ideas and then check feedback."


def response(output=None, **overrides):
    card = {
        "title": "Recall",
        "body": "Use recall followed by corrective feedback.",
        "source_index": 0,
        "quote": "learners recall ideas",
    }
    return {
        "done": True,
        "done_reason": "stop",
        "response": json.dumps(output if output is not None else {"cards": [card]}),
        "prompt_eval_count": 300,
        "eval_count": 70,
        **overrides,
    }


def run(monkeypatch, mode, result=None):
    monkeypatch.setenv("BRAINHUB_LOCAL_MODEL_OUTPUT_MODE", mode)
    model = LocalModel(model="fictional-model")
    calls = []

    def request(path, payload):
        calls.append((path, payload))
        return INFO if path == "/api/show" else (result if result is not None else response())

    monkeypatch.setattr(model, "request", request)
    cards = model.distill([{"id": uuid4(), "content": SOURCE}])
    return model, cards, calls


def test_default_remains_server_schema(monkeypatch):
    monkeypatch.delenv("BRAINHUB_LOCAL_MODEL_OUTPUT_MODE", raising=False)
    assert LocalModel(model="fixture").output_mode == "schema"
    model, cards, calls = run(monkeypatch, "schema")
    assert calls[-1][1]["format"] == SCHEMA
    assert calls[-1][1]["system"] == SYSTEM_PROMPT
    assert cards[0]["prompt_version"] == PROMPT_VERSION


def test_prompt_mode_explicitly_omits_format_and_versions_actual_prompt(monkeypatch):
    model, cards, calls = run(monkeypatch, "prompt-json")
    payload = calls[-1][1]
    assert "format" not in payload
    assert json.dumps(SCHEMA, sort_keys=True) in payload["system"]
    assert SYSTEM_PROMPT in payload["system"]
    assert cards[0]["output_mode"] == "prompt-json"
    assert cards[0]["prompt_version"] == PROMPT_VERSION + "-prompt-json-v1"
    assert cards[0]["prompt_sha256"] == hashlib.sha256(payload["system"].encode()).hexdigest()
    assert payload["options"] == {"temperature": 0, "num_predict": 1536, "num_ctx": 8192}
    assert [path for path, _ in calls] == ["/api/show", "/api/generate"]


def test_unknown_mode_rejected_before_any_network(monkeypatch):
    monkeypatch.setenv("BRAINHUB_LOCAL_MODEL_OUTPUT_MODE", "auto-fallback")
    with pytest.raises(ValueError):
        LocalModel(model="fixture")


@pytest.mark.parametrize(
    "output",
    [
        {"cards": []},
        {"cards": [{"title": "x", "body": "y", "source_index": 0, "quote": "invented evidence"}]},
        {
            "cards": [
                {"title": "x", "body": "y", "source_index": -1, "quote": "learners recall ideas"}
            ]
        },
        {
            "cards": [
                {"title": "x", "body": "y", "source_index": 7, "quote": "learners recall ideas"}
            ]
        },
        {
            "cards": [
                {
                    "title": "x",
                    "body": "y",
                    "source_index": 0,
                    "quote": "learners recall ideas",
                    "publish": True,
                }
            ]
        },
        {"title": "wrong root"},
    ],
)
def test_prompt_mode_still_rejects_bad_schema_or_evidence(monkeypatch, output):
    with pytest.raises(ProcessingError, match="^MODEL_EVIDENCE_OR_SCHEMA_INVALID$"):
        run(monkeypatch, "prompt-json", response(output))


@pytest.mark.parametrize(
    "overrides",
    [
        {"done": False},
        {"done_reason": "length"},
        {"eval_count": 1537},
        {"prompt_eval_count": 8193},
        {"response": "```json\n{}\n```"},
        {"response": "not JSON"},
    ],
)
def test_prompt_mode_never_repairs_truncated_or_non_json_output(monkeypatch, overrides):
    with pytest.raises(ProcessingError, match="^MODEL_EVIDENCE_OR_SCHEMA_INVALID$"):
        run(monkeypatch, "prompt-json", response(**overrides))


def test_server_501_does_not_trigger_automatic_fallback(monkeypatch):
    monkeypatch.setenv("BRAINHUB_LOCAL_MODEL_OUTPUT_MODE", "schema")
    model, calls = LocalModel(model="fixture"), []

    def request(path, payload):
        calls.append(path)
        if path == "/api/show":
            return INFO
        raise ProcessingError("LOCAL_MODEL_API_NOT_IMPLEMENTED")

    monkeypatch.setattr(model, "request", request)
    with pytest.raises(ProcessingError, match="^LOCAL_MODEL_API_NOT_IMPLEMENTED$"):
        model.distill([{"id": uuid4(), "content": SOURCE}])
    assert calls == ["/api/show", "/api/generate"]


def test_switching_output_mode_cannot_resume_existing_batch(monkeypatch):
    _, schema, _ = run(monkeypatch, "schema")
    _, prompt, _ = run(monkeypatch, "prompt-json")
    with pytest.raises(ProcessingError, match="^DISTILLATION_MODEL_CHANGED$"):
        verify_generation_identity(schema[0], prompt[0])


@pytest.mark.parametrize("same_mode", [True, False])
def test_worker_checks_configured_prompt_version_before_resuming(monkeypatch, same_mode):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from brainhub.worker.runtime import TaskWorker

    monkeypatch.setenv("BRAINHUB_DISTILLATION_BACKEND", "local-ollama")
    version = PROMPT_VERSION + "-prompt-json-v1"
    calls = []
    fake = SimpleNamespace(
        model="fixture",
        prompt_version=version,
        ensure_local=lambda: "f" * 64,
        distill=lambda source: calls.append(source) or ["fictional-result"],
    )
    monkeypatch.setattr("brainhub.platform.local_model.LocalModel", lambda **kwargs: fake)
    conn = SimpleNamespace(execute=lambda *args: SimpleNamespace(fetchone=lambda: {"ok": True}))
    worker = object.__new__(TaskWorker)
    worker.lease_seconds = 90
    worker._conn = lambda: nullcontext(conn)
    worker._locked = lambda *args: None
    row = {
        "id": uuid4(),
        "lease_token": uuid4(),
        "_previous_generation": {
            "method": "local-ollama-v1",
            "model": "fixture",
            "model_fingerprint": "f" * 64,
            "prompt_version": version if same_mode else PROMPT_VERSION,
        },
    }
    if same_mode:
        assert worker._distill(row, [{"content": "fictional"}]) == ["fictional-result"]
        assert len(calls) == 1
    else:
        with pytest.raises(ProcessingError, match="^DISTILLATION_MODEL_CHANGED$"):
            worker._distill(row, [{"content": "fictional"}])
        assert calls == []
