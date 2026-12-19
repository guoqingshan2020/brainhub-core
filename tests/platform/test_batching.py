"""Pure deterministic batch planning, no services or real documents."""

from uuid import uuid4

import pytest

from brainhub.worker.batching import plan_batch, validate_batch_input, verify_generation_identity
from brainhub.worker.processing import ProcessingError
from brainhub.platform.local_model import LocalModel


def fixture(total=37):
    return (
        {"id": uuid4(), "content_sha256": "a" * 64},
        {
            "total": total,
            "first": 0,
            "last": total - 1,
            "max_characters": 1200,
            "min_characters": 1,
        },
    )


def test_every_chunk_is_planned_exactly_once_beyond_old_twenty_chunk_limit():
    document, stats = fixture()
    seen, previous = [], None
    while True:
        plan = plan_batch(document, stats, previous)
        seen.extend(range(plan["chunk_start"], plan["chunk_end"]))
        assert plan["quality_status"] == "not-evaluated"
        validate_batch_input(
            plan, [{"ordinal": i} for i in range(plan["chunk_start"], plan["chunk_end"])]
        )
        if plan["chunk_end"] == stats["total"]:
            assert plan["coverage"] == "all-chunks-processed"
            assert plan["batches_total"] == 7
            break
        assert plan["coverage"] == "partial-chunks-processed"
        previous = {"batch_index": plan["batch_index"], "result": plan}
    assert seen == list(range(37))


@pytest.mark.parametrize(
    "change",
    [
        {"first": 1},
        {"last": 38},
        {"max_characters": 1801},
        {"min_characters": 0},
    ],
)
def test_malformed_or_oversized_chunks_fail_without_silent_truncation(change):
    document, stats = fixture()
    with pytest.raises(ProcessingError, match="REPARSE"):
        plan_batch(document, {**stats, **change})


@pytest.mark.parametrize(
    "change",
    [
        {"chunk_end": 5},
        {"chunk_end": 100},
        {"document_sha256": "b" * 64},
        {"document_id": str(uuid4())},
        {"chunks_total": 900},
        {"batch_size": 20},
        {"scheduler": "legacy"},
    ],
)
def test_checkpoint_cannot_jump_or_change_source(change):
    document, stats = fixture()
    first = plan_batch(document, stats)
    with pytest.raises(ProcessingError, match="CHECKPOINT_INVALID"):
        plan_batch(document, stats, {"batch_index": 0, "result": {**first, **change}})


def test_batch_rejects_missing_or_reordered_chunks_and_identity_drift():
    document, stats = fixture()
    plan = plan_batch(document, stats)
    with pytest.raises(ProcessingError, match="INPUT_CHANGED"):
        validate_batch_input(plan, [{"ordinal": 1}])
    original = {
        "method": "local-ollama-v1",
        "model": "fixture",
        "model_fingerprint": "a",
        "prompt_version": "v1",
    }
    verify_generation_identity(original, original)
    for key in original:
        with pytest.raises(ProcessingError, match="MODEL_CHANGED"):
            verify_generation_identity(original, {**original, key: "different"})


def test_model_client_rejects_oversize_before_metadata_or_source_transport(monkeypatch):
    model = LocalModel(model="fictional-model")

    def forbidden(*args):
        pytest.fail("Transport must not be used for oversized batches")

    monkeypatch.setattr(model, "request", forbidden)
    for chunks in [[{"content": "x" * 1801}], [{"content": "synthetic content"}] * 7]:
        with pytest.raises(ProcessingError, match="BATCH_INPUT_LIMIT"):
            model.distill(chunks)


@pytest.mark.parametrize("format_name", ["gguf", "safetensors"])
def test_local_model_accepts_known_local_formats_but_still_rejects_remote(monkeypatch, format_name):
    model = LocalModel(model="fictional-model")
    info = {
        "model_info": {"general.architecture": "fictional"},
        "details": {"format": format_name},
        "modelfile": "FROM fictional-local-weights",
    }
    monkeypatch.setattr(model, "request", lambda *args: info)
    assert len(model.ensure_local()) == 64
    monkeypatch.setattr(
        model, "request", lambda *args: {**info, "remote_model": "fictional-remote"}
    )
    with pytest.raises(ProcessingError, match="REMOTE_OR_UNVERIFIED"):
        model.ensure_local()
