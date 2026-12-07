"""Deterministic structural chunks with source-versioned identifiers."""

from brainhub.vault.store import digest


def chunk_document(parsed: dict, source_id: str, source_hash: str, size=1200, overlap=160):
    if not 0 <= overlap < size:
        raise ValueError("Chunk overlap must be smaller than size")
    chunks = []
    for part in parsed["paragraphs"]:
        text = part["text"]
        start = 0
        while start < len(text):
            end = min(start + size, len(text))
            chunk_text = text[start:end]
            locator = {k: v for k, v in part.items() if k != "text"}
            locator.update(paragraph_character_start=start, paragraph_character_end=end)
            chunks.append(
                dict(
                    id=f"CHK-{source_id}-{source_hash[:12]}-{len(chunks) + 1:06}",
                    source_id=source_id,
                    source_version=source_hash,
                    parser_version=parsed["parser_version"],
                    locator=locator,
                    text=chunk_text,
                    content_hash=digest(chunk_text.encode()),
                )
            )
            if end == len(text):
                break
            start = end - overlap
    return chunks
