"""Deterministic, bounded whole-document batch planning without source truncation."""

from brainhub.worker.processing import ProcessingError

BATCH_SIZE = 6
MAX_CHUNK_CHARACTERS = 1800
SCHEDULER = "document-chunk-batches-v1"


def plan_batch(document, stats, previous=None):
    total = stats["total"]
    if not total:
        raise ProcessingError("PARSE_REQUIRED")
    if (
        stats["first"] != 0
        or stats["last"] != total - 1
        or stats["max_characters"] > MAX_CHUNK_CHARACTERS
        or stats["min_characters"] < 1
    ):
        raise ProcessingError("DOCUMENT_CHUNKS_REQUIRE_REPARSE")
    start, index = 0, 0
    if previous:
        saved = previous["result"]
        if (
            saved.get("scheduler") != SCHEDULER
            or saved.get("document_sha256") != document["content_sha256"]
            or saved.get("document_id") != str(document["id"])
            or saved.get("chunks_total") != total
            or saved.get("batch_size") != BATCH_SIZE
            or type(saved.get("chunk_end")) is not int
            or not 0 < saved["chunk_end"] < total
            or saved["chunk_end"] != (previous["batch_index"] + 1) * BATCH_SIZE
        ):
            raise ProcessingError("DISTILLATION_CHECKPOINT_INVALID")
        start, index = saved["chunk_end"], previous["batch_index"] + 1
    end = min(start + BATCH_SIZE, total)
    return {
        "scheduler": SCHEDULER,
        "batch_index": index,
        "batch_size": BATCH_SIZE,
        "chunk_start": start,
        "chunk_end": end,
        "chunks_total": total,
        "chunks_processed": end,
        "batches_total": (total + BATCH_SIZE - 1) // BATCH_SIZE,
        "document_id": str(document["id"]),
        "document_sha256": document["content_sha256"],
        "coverage": "all-chunks-processed" if end == total else "partial-chunks-processed",
        "quality_status": "not-evaluated",
    }


def validate_batch_input(plan, chunks):
    if [chunk["ordinal"] for chunk in chunks] != list(
        range(plan["chunk_start"], plan["chunk_end"])
    ):
        raise ProcessingError("DISTILLATION_BATCH_INPUT_CHANGED")


def verify_generation_identity(previous, generated):
    if not previous:
        return
    for key in ("method", "model", "model_fingerprint", "prompt_version"):
        if previous.get(key) != generated.get(key):
            raise ProcessingError("DISTILLATION_MODEL_CHANGED")
