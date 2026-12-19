"""Bounded local document parsing. Heading/paragraph locators, never guessed PDF labels."""

from __future__ import annotations

import importlib.metadata
import hashlib
import re
import zipfile
from pathlib import Path

from brainhub.parsers.structure import build_structure, pdf_outline
from brainhub.parsers.layout import markdown_kind, pdf_layout

MAX_FILE = 32 * 1024 * 1024
MAX_TEXT = 2_000_000
MAX_PAGES = 1000


def parse_document(file: Path) -> dict:
    if not file.is_file() or file.stat().st_size > MAX_FILE:
        raise ValueError("File missing or exceeds 32 MiB limit")
    suffix = file.suffix.lower()
    parts = []
    heading = []
    pdf_entries, structure_warnings, page_count = None, [], None
    layout = None
    if suffix in {".md", ".txt"}:
        text = file.read_text(encoding="utf-8-sig")
        offset = 0
        in_fence = False
        block = []
        block_start = 0
        for line in text.splitlines(keepends=True):
            match = re.match(r"^(#{1,6})[ \t]+(.+?)\s*$", line) if not in_fence else None
            boundary = (not line.strip() and not in_fence) or match
            if boundary and block:
                parts.append(
                    dict(
                        text="".join(block).strip(),
                        heading_path=list(heading),
                        character_start=block_start
                        + len("".join(block))
                        - len("".join(block).lstrip()),
                        character_end=block_start + len("".join(block).rstrip()),
                    )
                )
                block = []
            if match:
                depth = len(match[1])
                heading = heading[: depth - 1] + [match[2]]
            elif line.strip() or (in_fence and block):
                if not block:
                    block_start = offset
                block.append(line)
            if line.lstrip().startswith(("~~~", "```")):
                in_fence = not in_fence
            offset += len(line)
        if block:
            parts.append(
                dict(
                    text="".join(block).strip(),
                    heading_path=list(heading),
                    character_start=block_start
                    + len("".join(block))
                    - len("".join(block).lstrip()),
                    character_end=block_start + len("".join(block).rstrip()),
                )
            )
        version = "markdown-stdlib-v2"
    elif suffix == ".docx":
        with zipfile.ZipFile(file) as archive:
            infos = archive.infolist()
            if len(infos) > 2000 or sum(i.file_size for i in infos) > 64 * 1024 * 1024:
                raise ValueError("Expanded Office archive exceeds limit")
            if "word/document.xml" not in archive.namelist():
                raise ValueError("Not an Office document")
            for info in infos:
                if info.filename.endswith(".xml") and b"<!DOCTYPE" in archive.read(info).upper():
                    raise ValueError("DTD is not allowed")
        from docx import Document
        from docx.oxml.ns import qn

        document = Document(file)
        # Iterate direct body blocks in document order, including table cells.
        for block in document.element.body:
            if block.tag == qn("w:p"):
                text = "".join(t.text or "" for t in block.iter(qn("w:t")))
                style = block.find(".//" + qn("w:pStyle"))
                style_name = style.get(qn("w:val"), "") if style is not None else ""
                match = re.search(r"Heading([1-6])$", style_name, re.I)
                if match:
                    depth = int(match[1])
                    heading = heading[: depth - 1] + [text]
                elif text.strip():
                    parts.append(dict(text=text.strip(), heading_path=list(heading)))
            elif block.tag == qn("w:tbl"):
                for row_index, row in enumerate(block.findall(qn("w:tr"))):
                    cells = [
                        "".join(t.text or "" for t in cell.iter(qn("w:t")))
                        for cell in row.findall(qn("w:tc"))
                    ]
                    if any(cells):
                        parts.append(
                            dict(
                                text=" | ".join(cells),
                                heading_path=list(heading),
                                block_type="table_row",
                                table_row_index=row_index,
                                table_cells=cells,
                            )
                        )
        version = "python-docx-" + importlib.metadata.version("python-docx") + "+cells-v1"
    elif suffix == ".pdf":
        import pymupdf

        with pymupdf.open(file) as document:
            if document.needs_pass or len(document) > MAX_PAGES:
                raise ValueError("Encrypted PDF or page limit exceeded")
            pdf_entries, structure_warnings = pdf_outline(document)
            page_count = len(document)
            parts, layout = pdf_layout(document, MAX_TEXT)
        version = "pymupdf-" + importlib.metadata.version("PyMuPDF")
    else:
        raise ValueError("Supported formats: Markdown, TXT, DOCX and PDF")
    if not parts or sum(len(p["text"]) for p in parts) > MAX_TEXT:
        raise ValueError("No extractable text or text limit exceeded; OCR is not enabled")
    for i, part in enumerate(parts, 1):
        part["paragraph_start"] = i
        part["paragraph_end"] = i
        if suffix == ".md":
            part["block_type"] = markdown_kind(part["text"])
    structure = build_structure(parts, pdf_entries=pdf_entries, warnings=structure_warnings,
                                page_count=page_count)
    if layout is not None:
        version += "+layout-v2"
        structure["layout"] = layout
        structure["noise_filtering"] = layout["noise_policy"]
    if len(parts) > 50000:
        raise ValueError("Source block limit exceeded")
    # Immutable snapshot, including excluded noise. Never reconstruct missing
    # source blocks from chunks or silently truncate the source inventory.
    structure["source_blocks_version"] = "source-blocks-v1"
    version += "+blocks-v1"
    structure["source_blocks"] = [
        {"id": f"block-{i}", "sha256": hashlib.sha256(p["text"].encode()).hexdigest(),
         "text": p["text"], "locator": {k: v for k, v in p.items() if k != "text"}}
        for i, p in enumerate(parts, 1)
    ]
    return dict(parser_version=version, paragraphs=parts, structure=structure)
