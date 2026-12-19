"""Explicit embedding backend selection; no cloud fallback or runtime downloads."""

import os


def configured_embedding():
    backend = os.environ.get("BRAINHUB_EMBEDDING_BACKEND", "local-ollama")
    if backend == "local-ollama":
        from brainhub.platform.local_model import LocalModel

        return LocalModel(model=os.environ.get("BRAINHUB_EMBEDDING_MODEL", ""))
    if backend == "local-onnx":
        from brainhub.platform.onnx_embedding import LocalOnnxEmbedding

        return LocalOnnxEmbedding()
    raise ValueError("Unsupported local embedding backend")
