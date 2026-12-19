"""Pinned local CPU BGE encoder. No HTTP, hub client, remote code or runtime downloads."""

from functools import lru_cache
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path

from brainhub.worker.processing import ProcessingError

MODEL = "BAAI/bge-small-zh-v1.5@onnx-cls-chunk-v1"
QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："
FILES = {
    "model_optimized.onnx": "1294ea4b6331115a353d81f96b85e8c8d7fdcc284453d5b2fab5b016230aad38",
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
}
ALGORITHM = "cls-l2-510-token-blocks-length-weighted-l2-v1"


def _digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


@lru_cache(maxsize=1)
def _load(directory):
    # Verify before parsing either data file. ONNX external data/custom code is not accepted.
    root = Path(directory)
    if root.is_symlink() or any(parent.is_symlink() for parent in root.parents):
        raise ProcessingError("LOCAL_EMBEDDING_NOT_READY")
    for name, expected in FILES.items():
        path = root / name
        if not path.is_file() or path.is_symlink() or _digest(path) != expected:
            raise ProcessingError("LOCAL_EMBEDDING_NOT_READY")
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.log_severity_level = 3
    session = ort.InferenceSession(
        str(root / "model_optimized.onnx"),
        sess_options=options,
        providers=["CPUExecutionProvider"],
    )
    versions = {
        name: importlib.metadata.version(name) for name in ("onnxruntime", "tokenizers", "numpy")
    }
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "files": FILES,
                "algorithm": ALGORITHM,
                "query_prefix": QUERY_PREFIX,
                "versions": versions,
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return tokenizer, session, np, fingerprint


class LocalOnnxEmbedding:
    model = MODEL

    def __init__(self):
        default = Path(__file__).resolve().parents[3] / ".local/models/bge-small-zh-v1.5"
        self.directory = str(
            Path(os.environ.get("BRAINHUB_EMBEDDING_MODEL_DIR", str(default))).resolve()
        )
        self.fingerprint = ""
        self._engine = None

    def ensure_local(self):
        if self._engine is None:
            try:
                self._engine = _load(self.directory)
            except Exception:
                raise ProcessingError("LOCAL_EMBEDDING_NOT_READY") from None
        self.fingerprint = self._engine[3]
        return self.fingerprint

    def embed(self, texts):
        return self._embed(texts, prefix="")

    def embed_queries(self, texts):
        return self._embed(texts, prefix=QUERY_PREFIX)

    def _embed(self, texts, *, prefix):
        if (
            not isinstance(texts, list)
            or not 1 <= len(texts) <= 20
            or any(
                not isinstance(text, str) or not text.strip() or len(text) > 12000 for text in texts
            )
        ):
            raise ValueError("embedding input limit")
        self.ensure_local()
        try:
            return self._encode(texts, prefix=prefix)
        except ProcessingError:
            raise
        except Exception:
            raise ProcessingError("INVALID_EMBEDDING") from None

    def _encode(self, texts, *, prefix):
        tokenizer, session, np, _ = self._engine
        cls, sep, pad = (tokenizer.token_to_id(token) for token in ("[CLS]", "[SEP]", "[PAD]"))
        if any(token is None for token in (cls, sep, pad)):
            raise ProcessingError("INVALID_EMBEDDING")
        result = []
        for text in texts:
            ids = tokenizer.encode(prefix + text, add_special_tokens=False).ids
            if not ids or len(ids) > 24000:
                raise ValueError("embedding token limit")
            # Every token is encoded; no silent 512-token truncation. Aggregate is versioned.
            blocks = [ids[i : i + 510] for i in range(0, len(ids), 510)]
            total = np.zeros(512, dtype=np.float64)
            for start in range(0, len(blocks), 4):
                batch = blocks[start : start + 4]
                width = max(len(block) for block in batch) + 2
                input_ids = np.full((len(batch), width), pad, dtype=np.int64)
                mask = np.zeros_like(input_ids)
                for i, block in enumerate(batch):
                    row = [cls, *block, sep]
                    input_ids[i, : len(row)] = row
                    mask[i, : len(row)] = 1
                values = {
                    "input_ids": input_ids,
                    "attention_mask": mask,
                    "token_type_ids": np.zeros_like(input_ids),
                }
                names = {item.name for item in session.get_inputs()}
                output = session.run(None, {k: v for k, v in values.items() if k in names})[0]
                if output.shape != (len(batch), width, 512):
                    raise ProcessingError("INVALID_EMBEDDING")
                for block, vector in zip(batch, output[:, 0, :]):
                    norm = float(np.linalg.norm(vector))
                    if not math.isfinite(norm) or norm <= 0 or not np.isfinite(vector).all():
                        raise ProcessingError("INVALID_EMBEDDING")
                    total += vector / norm * len(block)
            norm = float(np.linalg.norm(total))
            if not math.isfinite(norm) or norm <= 0:
                raise ProcessingError("INVALID_EMBEDDING")
            result.append((total / norm).tolist())
        return result
