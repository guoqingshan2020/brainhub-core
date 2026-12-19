"""Explicit public, pinned data download. Never sends project text or credentials."""

import argparse
import hashlib
import json
from pathlib import Path
import time
import urllib.request

from brainhub.platform.onnx_embedding import FILES, _digest

REVISION = "46fbe35fd4374a00fee7de77dfddaeb6dd6a2c59"
SIZES = {"model_optimized.onnx": 94781076, "tokenizer.json": 439125}
SOURCES = {
    "official": {
        name: f"https://huggingface.co/Qdrant/bge-small-zh-v1.5/resolve/{REVISION}/{name}"
        for name in FILES
    },
    "public-mirrors": {
        "model_optimized.onnx": "https://hf-mirror.com/Qdrant/bge-small-zh-v1.5/resolve/main/model_optimized.onnx?download=true",
        "tokenizer.json": "https://modelscope.cn/models/BAAI/bge-small-zh-v1.5/resolve/master/tokenizer.json",
    },
}


def prepare(root, source="official", opener=None):
    root = Path(root)
    if source not in SOURCES or root.is_symlink() or any(p.is_symlink() for p in root.parents):
        raise ValueError("PUBLIC_MODEL_PREPARATION_REJECTED")
    root.mkdir(parents=True, exist_ok=True)
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for name, expected in FILES.items():
        target = root / name
        partial = root / (name + ".partial")
        if target.is_symlink() or partial.is_symlink():
            raise ValueError("PUBLIC_MODEL_PREPARATION_REJECTED")
        if target.is_file() and _digest(target) == expected:
            continue
        started = time.monotonic()
        try:
            digest, length = hashlib.sha256(), 0
            with (
                opener.open(SOURCES[source][name], timeout=40) as response,
                partial.open("wb") as out,
            ):
                while block := response.read(1024 * 1024):
                    length += len(block)
                    if length > SIZES[name] or time.monotonic() - started > 300:
                        raise ValueError("PUBLIC_MODEL_DOWNLOAD_LIMIT")
                    digest.update(block)
                    out.write(block)
            if length != SIZES[name] or digest.hexdigest() != expected:
                raise ValueError("PUBLIC_MODEL_INTEGRITY_FAILED")
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
    return {"prepared": True, "files_verified": len(FILES), "business_data_used": False}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm-public-download", action="store_true")
    parser.add_argument("--source", choices=tuple(SOURCES), default="official")
    args = parser.parse_args()
    if not args.confirm_public_download:
        parser.error("Explicit public model data download confirmation required")
    root = Path(__file__).resolve().parents[1] / ".local/models/bge-small-zh-v1.5"
    try:
        result = prepare(root, args.source)
    except Exception:
        result = {"prepared": False, "code": "LOCAL_EMBEDDING_PREPARATION_FAILED"}
    print(json.dumps(result))
    return 0 if result["prepared"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
