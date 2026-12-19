"""Isolated, bounded PDF rasterizer. No scripts, links or attachments executed."""

import base64
import json
import math
import sys


def render_pdf(data, page, highlight=None):
    import pymupdf as fitz

    if not data.startswith(b"%PDF-") or len(data) > 32 * 1024 * 1024:
        raise ValueError("INVALID_PDF")
    with fitz.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass:
            raise ValueError("PDF_PASSWORD_REQUIRED")
        if not 1 <= len(doc) <= 1000 or not 1 <= page <= len(doc):
            raise ValueError("PDF_PAGE_OUT_OF_RANGE")
        sheet = doc[page - 1]
        applied = None
        if highlight is not None:
            if (
                not isinstance(highlight, list)
                or len(highlight) != 4
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in highlight)
            ):
                raise ValueError("INVALID_HIGHLIGHT")
            region = fitz.Rect(highlight)
            bounds = sheet.rect * sheet.derotation_matrix
            region = region & bounds
            if region.is_empty or region.is_infinite:
                raise ValueError("INVALID_HIGHLIGHT")
            # In-memory overlay only; original bytes and stored source never change.
            sheet.draw_rect(
                region,
                color=(1, 0.45, 0),
                fill=(1, 0.85, 0),
                fill_opacity=0.22,
                width=1.5,
                overlay=True,
            )
            applied = list(region)
        if sheet.rect.width <= 0 or sheet.rect.height <= 0:
            raise ValueError("INVALID_PDF_PAGE")
        scale = min(1400 / sheet.rect.width, 2000 / sheet.rect.height, 3)
        pix = sheet.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False, colorspace=fitz.csRGB)
        png = pix.tobytes("png")
        if len(png) > 8 * 1024 * 1024:
            raise ValueError("PDF_PAGE_IMAGE_LIMIT")
        return {
            "format": "pdf",
            "page": page,
            "page_count": len(doc),
            "width": pix.width,
            "height": pix.height,
            "png_base64": base64.b64encode(png).decode("ascii"),
            "highlight_bbox": applied,
        }


if __name__ == "__main__":
    try:
        result = render_pdf(
            sys.stdin.buffer.read(32 * 1024 * 1024 + 1),
            int(sys.argv[1]),
            json.loads(sys.argv[2]) if len(sys.argv) > 2 else None,
        )
        sys.stdout.buffer.write(json.dumps(result).encode())
    except Exception:
        sys.exit(2)
