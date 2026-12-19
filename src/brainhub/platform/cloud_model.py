"""Explicit document-bound cloud generation. No fallback or automatic retry."""

import hashlib
import json
import os
from pathlib import Path
import re
import ssl
import urllib.error
import urllib.request

from jsonschema import validate

from brainhub.platform.local_model import NoRedirect, SCHEMA, SYSTEM_PROMPT
from brainhub.platform.source_context import card_input, structure_hint
from brainhub.worker.processing import ProcessingError

ENDPOINT = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
MODEL = "qwen-plus"
PROMPT_VERSION = "authorized-cloud-evidence-table-v4"
CLOUD_SCHEMA = json.loads(json.dumps(SCHEMA))
_item = CLOUD_SCHEMA["properties"]["cards"]["items"]
_item["required"].remove("quote")
_item["required"].append("evidence_index")
del _item["properties"]["quote"]
_item["properties"]["evidence_index"] = {"type": "integer", "minimum": 0}
PROMPT = (SYSTEM_PROMPT + "\nFor this endpoint do NOT output quote text. Instead choose an "
          "evidence_index from the supplied source's evidence list. Local code restores the "
          "EXACT evidence text. Summarize only what the selected evidence supports. "
          "Each evidence option may cover only part of the source block, even when the "
          "block's structural hint says complete. Never treat a partial quote as a full program or table. "
          "Select evidence_index only from the top-level source.evidence list, never from table_context. "
          "Use title, body, source_index, evidence_index only. Required schema: "
          + json.dumps(CLOUD_SCHEMA, sort_keys=True))


def evidence_options(text):
    return [match.group().strip() for match in re.finditer(r"[^。！？]+[。！？]?", text)
            if 8 <= len(match.group().strip()) <= 1200]


def card_evidence(chunk):
    # Code and rows are not sentences. Keep newlines and exact source order;
    # a long single line is explicitly a fragment, never a repaired program.
    kind = (chunk.get("locator") or {}).get("block_type")
    if kind not in {"code", "code_candidate", "table", "table_row"}:
        return evidence_options(chunk["content"])
    text = chunk["content"]
    result = []
    start = 0
    while start < len(text):
        end = min(start + 1200, len(text))
        if end < len(text):
            boundary = text.rfind("\n", start, end)
            if boundary >= start + 7:
                end = boundary + 1
        quote = text[start:end]
        if len(quote) >= 8:
            result.append(quote)
        start = end
    return result


def prepare_sources(chunks):
    if (not chunks or len(chunks) > 6 or any(
            not isinstance(c.get("content"), str) or not 1 <= len(c["content"]) <= 1800
            for c in chunks)):
        raise ProcessingError("MODEL_BATCH_INPUT_LIMIT")
    sources = []
    for i, chunk in enumerate(chunks):
        evidence = card_evidence(chunk)
        if not evidence:
            continue
        source = {"source_index": i, "evidence": evidence}
        hint = structure_hint(chunk)
        if hint is not None:
            source["structure"] = hint
        if "table_context" in chunk:
            source["table_context"] = chunk["table_context"]
        sources.append(source)
    return sources


class EvidenceSkippedBatch(list):
    """Explicit local checkpoint; no candidates and no provider request."""
    def __init__(self, metadata):
        super().__init__()
        self.metadata = metadata


def load_key(path):
    try:
        file = Path(path)
        if not file.is_file() or file.stat().st_size > 4096:
            raise ValueError
        settings = {}
        for line in file.read_text(encoding="utf-8-sig").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            name, sep, value = line.strip().removeprefix("export ").partition("=")
            name, value = name.strip(), value.strip()
            if not sep or name not in {"DASHSCOPE_API_KEY", "BAILIAN_WORKSPACE_ID"} or name in settings:
                raise ValueError
            if value[:1] in {"'", '"'}:
                if len(value) < 2 or value[-1] != value[0]:
                    raise ValueError
                value = value[1:-1]
            settings[name] = value
        key = settings.get("DASHSCOPE_API_KEY", "")
        if not key or not key.isascii() or any(c.isspace() for c in key):
            raise ValueError
        return key
    except Exception:
        raise ProcessingError("CLOUD_CREDENTIAL_CONFIGURATION_INVALID") from None


class AuthorizedCloudModel:
    def __init__(self, document_sha256, *, timeout_seconds=55, task_consent_verified=False):
        authorized = os.environ.get("BRAINHUB_CLOUD_AUTHORIZED_DOCUMENT_SHA256", "")
        if not task_consent_verified and (os.environ.get("BRAINHUB_CLOUD_ENABLED") != "explicit-authorized-document"
                or len(authorized) != 64 or any(c not in "0123456789abcdef" for c in authorized)
                or document_sha256 != authorized):
            raise ProcessingError("CLOUD_DOCUMENT_NOT_AUTHORIZED")
        if not 1 <= timeout_seconds <= 55:
            raise ProcessingError("CLOUD_TIMEOUT_INVALID")
        self.timeout_seconds = timeout_seconds
        self.document_sha256 = document_sha256
        self.model = MODEL
        self.prompt_version = PROMPT_VERSION

    def identity(self):
        return {"method": "authorized-cloud-v1", "model": MODEL,
                "model_fingerprint": hashlib.sha256((ENDPOINT + MODEL + PROMPT).encode()).hexdigest(),
                "prompt_version": PROMPT_VERSION}

    def _post(self, payload):
        key = load_key(os.environ.get("BRAINHUB_CLOUD_KEY_FILE", ""))
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect(),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()))
        request = urllib.request.Request(ENDPOINT, method="POST",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        try:
            with opener.open(request, timeout=self.timeout_seconds) as response:
                raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError
            return json.loads(raw)
        except urllib.error.HTTPError as error:
            error.close()  # Never read error bodies or log credentials/provider diagnostics.
            raise ProcessingError("CLOUD_HTTP_REJECTED") from None
        except Exception:
            raise ProcessingError("CLOUD_RESPONSE_OR_TRANSPORT_INVALID") from None

    def distill(self, chunks):
        sources = prepare_sources(chunks)
        skipped = [i for i in range(len(chunks)) if i not in {s["source_index"] for s in sources}]
        skip_metadata = {"skipped_source_indices": skipped,
                         "skip_reason": "NO_BOUNDED_EVIDENCE" if skipped else None}
        if not sources:
            return EvidenceSkippedBatch({**self.identity(), **skip_metadata,
                "prompt_tokens": 0, "completion_tokens": 0, "review_required": True,
                "semantic_acceptance": "not-established"})
        source_by_index = {s["source_index"]: s for s in sources}
        source_json = card_input(sources)
        payload = {"model": MODEL, "temperature": 0, "max_tokens": 1536,
                   "enable_thinking": False, "response_format": {"type": "json_object"},
                   "messages": [{"role": "system", "content": PROMPT},
                                {"role": "user", "content": source_json}]}
        response = self._post(payload)
        try:
            choice = response["choices"][0]
            if choice["finish_reason"] != "stop" or response.get("model", MODEL) != MODEL:
                raise ValueError
            output = json.loads(choice["message"]["content"])
            validate(output, CLOUD_SCHEMA)
            usage = response["usage"]
            prompt, completion = usage["prompt_tokens"], usage["completion_tokens"]
            if (type(prompt) is not int or type(completion) is not int
                    or not 0 < prompt <= 8192 or not 0 < completion <= 1536):
                raise ValueError
            metadata = {**self.identity(), **skip_metadata, "model_fingerprint_kind": "configuration-not-weights",
                        "prompt_sha256": hashlib.sha256(PROMPT.encode()).hexdigest(),
                        "input_sha256": hashlib.sha256(source_json.encode()).hexdigest(),
                        "authorized_document_sha256": self.document_sha256,
                        "prompt_tokens": prompt, "completion_tokens": completion,
                        "source_chunks_supplied": len(chunks),
                        "source_chunks_total": chunks[0].get("document_chunks", len(chunks)),
                        "source_text_truncated": False, "coverage": "bounded-context-candidates",
                        "review_required": True, "semantic_acceptance": "not-established"}
            result = []
            for card in output["cards"]:
                index = card["source_index"]
                evidence_index = card["evidence_index"]
                if (type(index) is not int or index >= len(chunks)
                        or index not in source_by_index
                        or type(evidence_index) is not int
                        or evidence_index >= len(source_by_index[index]["evidence"])
                        or not card["title"].strip() or not card["body"].strip()
                        or card["body"].strip() == source_by_index[index]["evidence"][evidence_index]):
                    raise ValueError
                quote = source_by_index[index]["evidence"][evidence_index]
                if quote not in chunks[index]["content"]:
                    raise ValueError
                result.append({"title": card["title"], "body": card["body"],
                               "quote": quote, "chunk_id": chunks[index]["id"], **metadata})
            return result
        except Exception:
            raise ProcessingError("CLOUD_EVIDENCE_OR_SCHEMA_INVALID") from None
