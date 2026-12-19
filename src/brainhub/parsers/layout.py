"""Conservative local layout annotations; never delete original evidence."""

from __future__ import annotations

import math
import re
from collections import Counter


def markdown_kind(text):
    if re.match(r"^\s*(`{3,}|~{3,})", text):
        return "code"
    lines = text.splitlines()
    if len(lines) > 1 and re.fullmatch(
        r"\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*", lines[1]
    ):
        return "table"
    if re.search(r"!\[[^\]]*\]\([^\n]*\)", text):
        return "image_reference"
    return "text"


def pdf_layout(document, max_text):
    """Physical-page blocks and image geometry, not OCR or semantic reconstruction."""
    pages, regions = [], []
    repeats = Counter()
    total = 0
    table_text_total = 0
    table_failures = 0
    regions_truncated = False
    for number, page in enumerate(document, 1):
        records, keys = [], set()
        for block in page.get_text("blocks", sort=True):
            if len(block) > 6 and block[6] != 0:
                continue
            text = block[4].strip()
            if not text:
                continue
            total += len(text)
            if total > max_text:
                raise ValueError("Extracted text exceeds limit")
            bbox = [round(float(v), 3) for v in block[:4]]
            margin = (
                "header"
                if bbox[3] <= page.rect.height * 0.08
                else ("footer" if bbox[1] >= page.rect.height * 0.92 else None)
            )
            key = (margin, re.sub(r"\s+", " ", text))
            if margin and len(text) <= 120:
                keys.add(key)
            records.append(
                dict(
                    text=text,
                    heading_path=[],
                    page_start=number,
                    page_end=number,
                    printed_page="unknown",
                    bbox=bbox,
                    block_type="text",
                    _margin=margin,
                    _key=key,
                )
            )
        repeats.update(keys)
        pages.append(records)
        # Ruled tables only; whitespace alignment is not enough to invent cells.
        try:
            tables = page.find_tables(strategy="lines_strict").tables
        except Exception:
            tables = []
            table_failures += 1
        if len(tables) > 50:
            regions_truncated = True
        for table in tables[:50]:
            if len(regions) >= 2000:
                regions_truncated = True
                break
            if table.row_count * table.col_count > 2000:
                regions_truncated = True
                continue
            try:
                rows = table.extract()
            except Exception:
                table_failures += 1
                continue
            table_text_total += sum(len(cell or "") for row in rows for cell in row)
            if table_text_total > max_text:
                raise ValueError("Extracted table text exceeds limit")
            region_id = f"p{number}-table-{len(regions) + 1}"
            regions.append(
                dict(
                    kind="table",
                    id=region_id,
                    page=number,
                    bbox=list(table.bbox),
                    rows=rows,
                    status="unverified",
                    method="ruled-lines",
                )
            )
            x0, y0, x1, y1 = table.bbox
            for part in records:
                a, b, c, d = part["bbox"]
                if a >= x0 - 2 and b >= y0 - 2 and c <= x1 + 2 and d <= y1 + 2:
                    part.update(block_type="table", table_region_id=region_id)
        images = page.get_image_info()
        if len(images) > 100:
            regions_truncated = True
        for image in images[:100]:
            if len(regions) >= 2000:
                regions_truncated = True
                break
            regions.append(
                dict(
                    kind="image",
                    page=number,
                    bbox=[round(float(v), 3) for v in image["bbox"]],
                    interpretation="not-performed",
                )
            )
    parts, counts = [], Counter()
    threshold = max(3, math.ceil(len(document) * 0.6))
    for records in pages:
        lines = [s.strip() for p in records for s in p["text"].splitlines() if s.strip()]
        toc = (
            any(re.fullmatch(r"目\s*录|contents|table of contents", s, re.I) for s in lines[:5])
            and 3 <= len(lines) <= 60
            and sum(bool(re.search(r"[.．·…]{2,}\s*\d+\s*$", s)) for s in lines)
            >= max(2, math.ceil((len(lines) - 1) * 0.6))
        )
        for part in records:
            margin, key = part.pop("_margin"), part.pop("_key")
            reason = None
            if part["block_type"] == "table":
                pass
            elif margin and re.fullmatch(r"(?:[-–—]\s*)?\d{1,5}(?:\s*[-–—])?", part["text"]):
                reason = "margin-page-number"
            elif margin and repeats[key] >= threshold:
                reason = "repeated-" + margin
            elif toc:
                reason = "printed-toc-candidate"
            if reason:
                part.update(
                    block_type="noise", noise_reason=reason, excluded_from_distillation=True
                )
                counts[reason] += 1
            elif part["block_type"] == "text" and re.search(
                r'(?m)^\s*(?:#include\s*[<"]|(?:int|void)\s+\w+\s*\(|def\s+\w+\s*\(|class\s+\w+)',
                part["text"],
            ):
                part["block_type"] = "code_candidate"
            parts.append(part)
    return parts, dict(
        version="source-layout-v1",
        noise_policy="conservative-margin-toc-v1",
        noise_counts=dict(counts),
        regions=regions,
        table_extraction="ruled-lines-candidates",
        table_detection_failures=table_failures,
        regions_truncated=regions_truncated,
        code_detection="heuristic-candidates",
        human_confirmed=False,
    )
