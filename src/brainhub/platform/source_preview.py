"""Authorized original-file reading, pinned to the parsed snapshot's source file."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from threading import BoundedSemaphore

from brainhub.platform.db import transaction
from brainhub.platform.errors import PlatformError, not_found
from brainhub.platform.resource_service import ResourceService


_PDF_SLOTS = BoundedSemaphore(2)


def markdown_window(text, anchors, paragraph=1, line=None):
    if len(text) > 2_000_000:
        raise PlatformError(413, "SOURCE_TEXT_LIMIT", "原文超过预览限制")
    lines = text.splitlines(keepends=True) or [""]
    if line is None:
        if paragraph not in anchors:
            raise PlatformError(422, "PARAGRAPH_OUT_OF_RANGE", "该段落没有可用的原文位置")
        offset = anchors[paragraph]
        if not 0 <= offset < len(text):
            raise PlatformError(422, "SOURCE_ANCHOR_INVALID", "原文定位无效，无法预览")
        count = 0
        target = 0
        for i, value in enumerate(lines):
            if count + len(value) > offset:
                target = i
                break
            count += len(value)
        start = max(0, target - 8)
        focus = target
        for i in range(start, target + 1):
            if lines[i].lstrip().startswith("#"):
                focus = i
    else:
        if not 1 <= line <= len(lines):
            raise PlatformError(422, "LINE_OUT_OF_RANGE", "原文行号超出范围")
        start = line - 1
        focus = start
    end = start
    size = 0
    while end < len(lines) and end < start + 150:
        if size + len(lines[end]) > 32000:
            break
        size += len(lines[end])
        end += 1
    if end == start:
        raise PlatformError(413, "SOURCE_LINE_LIMIT", "单行内容过长，无法预览；不会静默截断原文")
    return {
        "format": "markdown",
        "text": "".join(lines[start:end]),
        "line_start": start + 1,
        "line_end": end,
        "line_count": len(lines),
        "focus_line": focus + 1,
        "previous_line": max(1, start - 149) if start else None,
        "next_line": end + 1 if end < len(lines) else None,
        "starts_in_code": sum(
            1 for value in lines[:start] if value.lstrip().startswith(("```", "~~~"))
        )
        % 2
        == 1,
    }


class SourcePreviewService(ResourceService):
    def read(self, session, wid, bid, document_id, page=1, paragraph=1, line=None, block_id=None):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            file = c.execute(
                """SELECT f.object_key,f.sha256,f.size_bytes,f.content_type,u.filename,d.structure
                FROM brainhub.parsed_documents d JOIN brainhub.book_files f
                ON f.id=d.source_file_id AND f.workspace_id=d.workspace_id AND f.book_id=d.book_id
                JOIN brainhub.upload_sessions u ON u.id=f.upload_session_id AND u.workspace_id=f.workspace_id
                WHERE d.id=%s AND d.workspace_id=%s AND d.book_id=%s AND f.quarantine_status='passed' """,
                (document_id, wid, bid),
            ).fetchone()
            if not file:
                raise not_found()
            block = None
            if block_id:
                block = next(
                    (
                        b
                        for b in (file["structure"] or {}).get("source_blocks", [])
                        if b["id"] == block_id
                    ),
                    None,
                )
                if not block:
                    raise not_found()
                page = block["locator"].get("page_start", page)
                paragraph = block["locator"].get("paragraph_start", paragraph)
                line = None
            positions = c.execute(
                "SELECT locator FROM brainhub.parsed_chunks WHERE document_id=%s AND workspace_id=%s ORDER BY ordinal",
                (document_id, wid),
            ).fetchall()
        try:
            data = self.storage.read_bytes(file["object_key"])
        except Exception:
            raise PlatformError(503, "SOURCE_STORAGE_UNAVAILABLE", "书籍原文件暂不可读") from None
        if len(data) != file["size_bytes"] or hashlib.sha256(data).hexdigest() != file["sha256"]:
            raise PlatformError(409, "SOURCE_HASH_MISMATCH", "原文件校验不一致，已拒绝预览")
        suffix = Path(file["filename"]).suffix.lower()
        if suffix == ".pdf":
            if not _PDF_SLOTS.acquire(blocking=False):
                raise PlatformError(503, "PDF_PREVIEW_BUSY", "PDF 渲染繁忙，请稍后重试")
            try:
                result = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "brainhub.platform.source_render",
                        str(page),
                        json.dumps(block["locator"].get("bbox") if block else None),
                    ],
                    input=data,
                    capture_output=True,
                    timeout=20,
                    check=False,
                )
                if result.returncode:
                    raise ValueError
                preview = json.loads(result.stdout)
            except subprocess.TimeoutExpired:
                raise PlatformError(
                    503, "PDF_PREVIEW_TIMEOUT", "PDF 页面渲染超时，请稍后重试"
                ) from None
            except Exception:
                raise PlatformError(
                    422,
                    "PDF_PREVIEW_UNAVAILABLE",
                    "PDF 页面无法预览，请检查页码、加密状态或渲染依赖",
                ) from None
            finally:
                _PDF_SLOTS.release()
            return {"document_id": document_id, "block_id": block_id, **preview}
        if suffix in (".md", ".txt"):
            anchors = {}
            if block and type(block["locator"].get("character_start")) is int:
                anchors[paragraph] = block["locator"]["character_start"]
            for position in positions:
                loc = position["locator"]
                if (
                    type(loc.get("paragraph_start")) is int
                    and type(loc.get("character_start")) is int
                ):
                    p = loc["paragraph_start"]
                    anchors[p] = min(anchors.get(p, loc["character_start"]), loc["character_start"])
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise PlatformError(
                    422, "SOURCE_ENCODING_UNSUPPORTED", "原文不是 UTF-8，无法定位预览"
                ) from None
            result = markdown_window(text, anchors, paragraph, line)
            if block:
                loc = block["locator"]
                start, end = loc.get("character_start"), loc.get("character_end")
                if type(start) is int and type(end) is int and 0 <= start < end <= len(text):
                    first = text.count("\n", 0, start) + 1
                    last = text.count("\n", 0, end - 1) + 1
                    result.update(highlight_lines=[first, last], focus_line=first)
            return {"document_id": document_id, "block_id": block_id, **result}
        raise PlatformError(
            422,
            "SOURCE_PREVIEW_UNSUPPORTED",
            "当前原文预览支持 PDF、Markdown 和 TXT；不会用解析片段冒充原文件",
        )
