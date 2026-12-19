"""No network or real credentials; explicit document authorization tests."""

import json

import pytest

from brainhub.platform import cloud_model as cloud
from brainhub.worker.processing import ProcessingError

HASH = "a" * 64
CHUNKS = [{"id": "fictional-1", "content": "固定虚构材料：只有纸盒干燥时才开始装配。"}]


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setenv("BRAINHUB_CLOUD_ENABLED", "explicit-authorized-document")
    monkeypatch.setenv("BRAINHUB_CLOUD_AUTHORIZED_DOCUMENT_SHA256", HASH)
    return cloud.AuthorizedCloudModel(HASH)


def response():
    return {"model": cloud.MODEL, "choices": [{"finish_reason": "stop", "message": {
        "content": json.dumps({"cards": [{"title": "装配条件", "body": "装配的必要条件是纸盒干燥。",
        "source_index": 0, "evidence_index": 0}]})}}],
        "usage": {"prompt_tokens": 300, "completion_tokens": 100}}


@pytest.mark.parametrize("enabled,authorized,actual", [
    ("", HASH, HASH), ("1", HASH, HASH), ("explicit-authorized-document", "", HASH),
    ("explicit-authorized-document", HASH, "b" * 64),
    ("explicit-authorized-document", "x" * 64, "x" * 64),
])
def test_no_implicit_authorization(monkeypatch, enabled, authorized, actual):
    monkeypatch.setenv("BRAINHUB_CLOUD_ENABLED", enabled)
    monkeypatch.setenv("BRAINHUB_CLOUD_AUTHORIZED_DOCUMENT_SHA256", authorized)
    monkeypatch.setattr(cloud, "load_key", lambda _: pytest.fail("must not read credentials"))
    with pytest.raises(ProcessingError, match="CLOUD_DOCUMENT_NOT_AUTHORIZED"):
        cloud.AuthorizedCloudModel(actual)


def test_valid_response_remains_draft(model, monkeypatch):
    calls = []
    monkeypatch.setattr(model, "_post", lambda payload: calls.append(payload) or response())
    cards = model.distill(CHUNKS)
    assert len(calls) == 1 and cards[0]["chunk_id"] == "fictional-1"
    assert cards[0]["method"] == "authorized-cloud-v1" and cards[0]["review_required"]
    assert cards[0]["semantic_acceptance"] == "not-established"
    assert cards[0]["model_fingerprint_kind"] == "configuration-not-weights"
    assert calls[0]["max_tokens"] == 1536
    assert cards[0]["quote"] in CHUNKS[0]["content"]
    assert "quote" not in cloud.CLOUD_SCHEMA["properties"]["cards"]["items"]["properties"]


@pytest.mark.parametrize("mutation", [
    lambda r: r["choices"][0].update(finish_reason="length"),
    lambda r: r.update(model="unapproved-model"),
    lambda r: r["usage"].update(prompt_tokens=True),
    lambda r: r["usage"].update(completion_tokens=1537),
    lambda r: r["choices"][0]["message"].update(content="not json"),
    lambda r: r["choices"][0]["message"].update(content=json.dumps({"cards": []})),
])
def test_bad_provider_output_sanitized(model, monkeypatch, mutation):
    result = response()
    mutation(result)
    monkeypatch.setattr(model, "_post", lambda _: result)
    with pytest.raises(ProcessingError, match="CLOUD_EVIDENCE_OR_SCHEMA_INVALID"):
        model.distill(CHUNKS)


@pytest.mark.parametrize("field,value", [("source_index", True), ("source_index", 9),
    ("evidence_index", True), ("evidence_index", 9),
    ("quote", "虚构但不在来源中的内容。"), ("title", " "), ("body", " "),
    ("body", "固定虚构材料：只有纸盒干燥时才开始装配。")])
def test_evidence_and_schema_rejected(model, monkeypatch, field, value):
    result = response()
    output = json.loads(result["choices"][0]["message"]["content"])
    output["cards"][0][field] = value
    result["choices"][0]["message"]["content"] = json.dumps(output)
    monkeypatch.setattr(model, "_post", lambda _: result)
    with pytest.raises(ProcessingError, match="CLOUD_EVIDENCE_OR_SCHEMA_INVALID"):
        model.distill(CHUNKS)


@pytest.mark.parametrize("chunks", [[], CHUNKS * 7, [{"id": "x", "content": "x" * 1801}]])
def test_input_budget_before_network(model, monkeypatch, chunks):
    monkeypatch.setattr(model, "_post", lambda _: pytest.fail("network"))
    with pytest.raises(ProcessingError, match="MODEL_BATCH_INPUT_LIMIT"):
        model.distill(chunks)


def test_key_loader_ignores_workspace_metadata(tmp_path):
    path = tmp_path / "key.txt"
    path.write_text('BAILIAN_WORKSPACE_ID=fake-workspace\nDASHSCOPE_API_KEY="fake-key"')
    assert cloud.load_key(path) == "fake-key"


@pytest.mark.parametrize("text", ["", "DASHSCOPE_API_KEY=bad key", "OTHER=secret",
    "DASHSCOPE_API_KEY=a\nDASHSCOPE_API_KEY=b", "DASHSCOPE_API_KEY='bad"])
def test_bad_key_file_sanitized(tmp_path, text):
    path = tmp_path / "key.txt"
    path.write_text(text)
    with pytest.raises(ProcessingError, match="CLOUD_CREDENTIAL_CONFIGURATION_INVALID"):
        cloud.load_key(path)


def test_evidence_options_are_exact_and_bounded():
    text = "短句。 来源中 保留空格的完整技术证据。" + "长" * 1201 + "。"
    options = cloud.evidence_options(text)
    assert options == ["来源中 保留空格的完整技术证据。"]
    assert all(quote in text for quote in options)


def test_no_eligible_evidence_before_network(model, monkeypatch):
    monkeypatch.setattr(model, "_post", lambda _: pytest.fail("network"))
    result = model.distill([{"id": "tiny", "content": "短句。"}])
    assert isinstance(result, cloud.EvidenceSkippedBatch) and not result
    assert result.metadata["skipped_source_indices"] == [0]
    assert result.metadata["prompt_tokens"] == 0


def test_mixed_short_chunks_preserve_original_source_indices(model, monkeypatch):
    chunks = [{"id": "tiny", "content": "短句。"}, *CHUNKS]
    payloads = []
    output = response()
    data = json.loads(output["choices"][0]["message"]["content"])
    data["cards"][0]["source_index"] = 1
    output["choices"][0]["message"]["content"] = json.dumps(data)
    monkeypatch.setattr(model, "_post", lambda payload: payloads.append(payload) or output)
    cards = model.distill(chunks)
    assert cards[0]["chunk_id"] == "fictional-1"
    assert cards[0]["quote"] in chunks[1]["content"]
    assert cards[0]["skipped_source_indices"] == [0]
    sources = json.loads(payloads[0]["messages"][1]["content"])["sources"]
    assert [s["source_index"] for s in sources] == [1]
    data["cards"][0]["source_index"] = 0
    output["choices"][0]["message"]["content"] = json.dumps(data)
    with pytest.raises(ProcessingError, match="CLOUD_EVIDENCE_OR_SCHEMA_INVALID"):
        model.distill(chunks)


def test_credential_file_missing_or_oversized(tmp_path):
    with pytest.raises(ProcessingError, match="CLOUD_CREDENTIAL_CONFIGURATION_INVALID"):
        cloud.load_key(tmp_path / "missing")
    file = tmp_path / "oversized"
    file.write_text("a" * 4097)
    with pytest.raises(ProcessingError, match="CLOUD_CREDENTIAL_CONFIGURATION_INVALID"):
        cloud.load_key(file)


def test_timeout_boundaries(monkeypatch):
    monkeypatch.setenv("BRAINHUB_CLOUD_ENABLED", "explicit-authorized-document")
    monkeypatch.setenv("BRAINHUB_CLOUD_AUTHORIZED_DOCUMENT_SHA256", HASH)
    for timeout in (0, 56):
        with pytest.raises(ProcessingError, match="CLOUD_TIMEOUT_INVALID"):
            cloud.AuthorizedCloudModel(HASH, timeout_seconds=timeout)
