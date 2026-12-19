"""Fictional inputs and stub transports only; no provider or database access."""

import json

import pytest

from brainhub.platform import cloud_model as cloud
from brainhub.platform.local_model import LocalModel
from brainhub.platform.source_context import card_input, structure_hint
from brainhub.platform.summary_model import raw_source
from brainhub.worker.processing import ProcessingError
from brainhub.worker.batching import verify_generation_identity


def chunk(text="fictional cell one | fictional cell two", kind="table_row"):
    return {
        "id": "fictional-chunk",
        "content": text,
        "locator": {
            "block_type": kind,
            "structure_fragment": {"complete": False, "count": 2, "index": 0},
            "table_cells": text.split(" | "),
            "arbitrary_metadata": "NEVER SEND",
        },
    }


def test_shared_hint_used_by_summary_and_cloud():
    source = chunk()
    hint = structure_hint(source)
    assert hint == raw_source(source)["structure"]
    prepared = cloud.prepare_sources([source])[0]
    assert prepared["structure"] == hint
    assert hint["status"] == "unverified"
    assert hint["fragment"]["complete"] is False
    assert "NEVER SEND" not in json.dumps(prepared)
    assert all(q in source["content"] for q in prepared["evidence"])


def test_cells_cannot_become_additional_evidence():
    source = chunk()
    source["locator"]["table_cells"] = ["fabricated header"]
    assert "cells" not in structure_hint(source)
    assert "fabricated header" not in json.dumps(cloud.prepare_sources([source]))


def test_oversized_hint_dropped_whole_and_plain_legacy_unchanged():
    source = chunk()
    source["locator"]["structure_fragment"]["boundary_policy"] = "x" * 1700
    assert structure_hint(source) is None
    assert "structure" not in cloud.prepare_sources([source])[0]
    legacy = {"id": "legacy", "content": "fictional exact source evidence"}
    assert structure_hint(legacy) is None
    assert cloud.prepare_sources([legacy]) == [
        {"source_index": 0, "evidence": [legacy["content"]]}
    ]


@pytest.mark.parametrize("text", ["x" * 1800, "fictional row\n" * 120])
def test_long_structured_evidence_exact_and_bounded(text):
    source = chunk(text, "code")
    quotes = cloud.prepare_sources([source])[0]["evidence"]
    assert "".join(quotes) == text
    assert all(8 <= len(q) <= 1200 and q in text for q in quotes)


def test_serialized_budget_includes_escaping():
    with pytest.raises(ProcessingError, match="MODEL_BATCH_INPUT_LIMIT"):
        card_input([{"text": "\x00" * 1800}] * 6)


def test_local_receives_hint_but_rejects_quote_from_metadata(monkeypatch):
    model = LocalModel(model="fictional-model")
    monkeypatch.setattr(model, "ensure_local", lambda: "fixture-fingerprint")
    calls = []
    output = {"cards": [{"title": "Fictional", "body": "Fictional row explanation",
                         "source_index": 0, "quote": "unverified"}]}

    def request(path, payload):
        calls.append(payload)
        return {"done": True, "response": json.dumps(output),
                "prompt_eval_count": 200, "eval_count": 50}

    monkeypatch.setattr(model, "request", request)
    with pytest.raises(ProcessingError, match="MODEL_EVIDENCE_OR_SCHEMA_INVALID"):
        model.distill([chunk()])
    prepared = json.loads(calls[0]["prompt"])["sources"][0]
    assert prepared["structure"] == structure_hint(chunk())
    assert prepared["text"] == chunk()["content"]
    output["cards"][0]["quote"] = "fictional cell one"
    result = model.distill([chunk()])
    assert result[0]["chunk_id"] == "fictional-chunk"


def test_local_input_budget_checked_before_model_probe(monkeypatch):
    model = LocalModel(model="fictional-model")
    monkeypatch.setattr(model, "ensure_local", lambda: pytest.fail("network probe"))
    with pytest.raises(ProcessingError, match="MODEL_BATCH_INPUT_LIMIT"):
        model.distill([{"id": "fake", "content": "\x00" * 1800}] * 6)


def test_cloud_input_budget_before_provider(monkeypatch):
    model = cloud.AuthorizedCloudModel("a" * 64, task_consent_verified=True)
    monkeypatch.setattr(model, "_post", lambda _: pytest.fail("network"))
    with pytest.raises(ProcessingError, match="MODEL_BATCH_INPUT_LIMIT"):
        model.distill([chunk("\x00" * 1800, "code")] * 6)


def test_cloud_roundtrip_reconstructs_only_original_code(monkeypatch):
    model = cloud.AuthorizedCloudModel("a" * 64, task_consent_verified=True)
    source = chunk("x" * 1800, "code")
    calls = []

    def post(payload):
        calls.append(payload)
        return {"model": cloud.MODEL, "choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps({"cards": [{"title": "Fictional fragment",
                "body": "Incomplete fictional code; do not infer missing statements.",
                "source_index": 0, "evidence_index": 1}]})}}],
            "usage": {"prompt_tokens": 300, "completion_tokens": 100}}

    monkeypatch.setattr(model, "_post", post)
    result = model.distill([source])
    assert result[0]["quote"] == source["content"][1200:]
    assert result[0]["review_required"] is True
    assert result[0]["semantic_acceptance"] == "not-established"
    data = json.loads(calls[0]["messages"][1]["content"])
    assert data["sources"][0]["structure"]["fragment"]["complete"] is False


@pytest.mark.parametrize("old,new", [
    ("evidence-distill-v1", "evidence-distill-structure-v2"),
    ("authorized-cloud-evidence-selection-v2", "authorized-cloud-evidence-structure-v3"),
])
def test_old_prompt_checkpoint_not_silently_resumed(old, new):
    previous = {"method": "fixture", "model": "fixture", "model_fingerprint": "fixture",
                "prompt_version": old}
    with pytest.raises(ProcessingError, match="DISTILLATION_MODEL_CHANGED"):
        verify_generation_identity(previous, {**previous, "prompt_version": new})
