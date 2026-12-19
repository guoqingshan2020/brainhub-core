"""Local CPU selection, full token coverage, pinned integrity and fail-closed tests."""

from types import SimpleNamespace
import pytest

from brainhub.platform.embedding import configured_embedding
from brainhub.platform import onnx_embedding as local
from brainhub.worker.processing import ProcessingError


def test_default_backend_remains_ollama(monkeypatch):
    monkeypatch.delenv("BRAINHUB_EMBEDDING_BACKEND", raising=False)
    monkeypatch.setenv("BRAINHUB_EMBEDDING_MODEL", "fictional-embed")
    monkeypatch.setattr("brainhub.platform.local_model.LocalModel", lambda **kw: kw)
    assert configured_embedding() == {"model": "fictional-embed"}


def test_no_cloud_or_automatic_backend_fallback(monkeypatch):
    monkeypatch.setenv("BRAINHUB_EMBEDDING_BACKEND", "cloud")
    with pytest.raises(ValueError):
        configured_embedding()


def test_explicit_cpu_selection(monkeypatch):
    monkeypatch.setenv("BRAINHUB_EMBEDDING_BACKEND", "local-onnx")
    assert isinstance(configured_embedding(), local.LocalOnnxEmbedding)


def test_missing_files_fail_closed_without_download(monkeypatch, tmp_path):
    monkeypatch.setenv("BRAINHUB_EMBEDDING_MODEL_DIR", str(tmp_path))
    monkeypatch.setattr("urllib.request.build_opener", lambda *a, **k: pytest.fail("No download"))
    with pytest.raises(ProcessingError, match="^LOCAL_EMBEDDING_NOT_READY$"):
        local.LocalOnnxEmbedding().ensure_local()


def test_modified_model_rejected_before_native_import(tmp_path):
    (tmp_path / "model_optimized.onnx").write_bytes(b"fictional invalid model")
    with pytest.raises(ProcessingError, match="^LOCAL_EMBEDDING_NOT_READY$"):
        local._load(str(tmp_path))


@pytest.fixture
def engine(monkeypatch):
    np = pytest.importorskip("numpy")
    batches, encoded = [], []

    class Tokenizer:
        def token_to_id(self, token):
            return {"[CLS]": 101, "[SEP]": 102, "[PAD]": 0}[token]

        def encode(self, text, add_special_tokens):
            assert not add_special_tokens
            encoded.append(text)
            return SimpleNamespace(ids=[1000 + i for i in range(len(text))])

    class Session:
        def get_inputs(self):
            return [
                SimpleNamespace(name=n) for n in ("input_ids", "attention_mask", "token_type_ids")
            ]

        def run(self, outputs, inputs):
            batches.append(inputs)
            count, width = inputs["input_ids"].shape
            return [np.ones((count, width, 512), dtype=np.float32)]

    monkeypatch.setattr(local, "_load", lambda directory: (Tokenizer(), Session(), np, "f" * 64))
    return local.LocalOnnxEmbedding(), batches, encoded, np


def test_long_inputs_encode_every_token_not_only_first_context(engine):
    model, batches, _, np = engine
    vector = model.embed(["x" * 2300])[0]
    assert len(vector) == 512 and np.linalg.norm(vector) == pytest.approx(1)
    tokens = []
    for batch in batches:
        assert batch["input_ids"].shape[0] <= 4
        assert batch["input_ids"].shape[1] <= 512
        for row, mask in zip(batch["input_ids"], batch["attention_mask"]):
            tokens.extend(row[: int(mask.sum())][1:-1].tolist())
    assert tokens == list(range(1000, 3300))
    assert model.fingerprint == "f" * 64


def test_query_prefix_is_used_only_for_queries(engine):
    model, _, encoded, _ = engine
    model.embed(["fictional source"])
    model.embed_queries(["fictional query"])
    assert encoded == ["fictional source", local.QUERY_PREFIX + "fictional query"]


@pytest.mark.parametrize("texts", [[], [""], [" "], [None], "text", ["x"] * 21, ["x" * 12001]])
def test_input_limits_before_loading(texts, monkeypatch):
    monkeypatch.setattr(local, "_load", lambda directory: pytest.fail("Do not load"))
    with pytest.raises(ValueError):
        local.LocalOnnxEmbedding().embed(texts)


def test_zero_output_is_rejected(engine):
    model, _, _, np = engine
    model.ensure_local()
    session = model._engine[1]
    session.run = lambda outputs, inputs: [np.zeros((*inputs["input_ids"].shape, 512))]
    with pytest.raises(ProcessingError, match="^INVALID_EMBEDDING$"):
        model.embed(["fictional input"])


def test_native_runtime_errors_are_sanitized(engine):
    model, _, _, _ = engine
    model.ensure_local()

    def fail(*args):
        raise RuntimeError("fictional private path and input")

    model._engine[1].run = fail
    with pytest.raises(ProcessingError, match="^INVALID_EMBEDDING$"):
        model.embed(["fictional input"])
