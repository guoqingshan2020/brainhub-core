"""Deterministic structural chunks with source-versioned identifiers."""

from bisect import bisect_left

from brainhub.vault.store import digest

STRUCTURED = {"code", "code_candidate", "table", "table_row"}


def _windows(text, size, overlap, structured):
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        hard_split = False
        if structured and end < len(text) and text[end - 1] != "\n":
            boundary = text.rfind("\n", start, end)
            if boundary >= start:
                end = boundary + 1
            else:
                hard_split = True
        yield start, end, hard_split
        if end == len(text):
            break
        start = end if structured else end - overlap


def chunk_document(parsed: dict, source_id: str, source_hash: str, size=1200, overlap=160):
    if type(size) is not int or type(overlap) is not int or not 0 <= overlap < size:
        raise ValueError("Chunk overlap must be smaller than size")
    chunks = []
    for part in parsed["paragraphs"]:
        if part.get("excluded_from_distillation") is True:
            continue
        text = part["text"]
        structured = part.get("block_type") in STRUCTURED
        line_breaks = [i for i, char in enumerate(text) if char == "\n"] if structured else []
        windows = list(_windows(text, size, overlap, structured))
        for index, (start, end, hard_split) in enumerate(windows):
            chunk_text = text[start:end]
            # Cell arrays describe the entire source row, not an arbitrary slice.
            locator = {k: v for k, v in part.items() if k not in {"text", "table_cells"}}
            locator.update(paragraph_character_start=start, paragraph_character_end=end)
            locator["chunker_version"] = "structure-lines-v1"
            if structured:
                locator["structure_fragment"] = dict(
                    index=index,
                    count=len(windows),
                    complete=len(windows) == 1,
                    line_start=bisect_left(line_breaks, start) + 1,
                    line_end=bisect_left(line_breaks, end - 1) + 1,
                    starts_mid_line=start > 0 and text[start - 1] != "\n",
                    ends_mid_line=hard_split,
                    boundary_policy="lines-no-overlap",
                )
                cells = part.get("table_cells")
                if len(windows) == 1 and isinstance(cells, list) and " | ".join(cells) == text:
                    locator["table_cells"] = cells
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
    return chunks
