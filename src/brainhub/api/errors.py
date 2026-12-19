"""V3 API errors and stable, bounded request IDs."""

from __future__ import annotations

import re
from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse

from brainhub.api.contracts import ApiError

REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def request_id(request: Request) -> str:
    existing = getattr(request.state, "request_id", None)
    if existing:
        return existing
    supplied = request.headers.get("X-Request-ID", "")
    value = supplied if REQUEST_ID.fullmatch(supplied) else f"req_{uuid4().hex}"
    request.state.request_id = value
    return value


def error_response(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    details: dict | None = None,
) -> JSONResponse:
    rid = request_id(request)
    headers = {
        "X-Request-ID": rid,
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if status_code == 401:
        headers["WWW-Authenticate"] = "Bearer"
    if status_code == 429:
        headers["Retry-After"] = "60"
    return JSONResponse(
        status_code=status_code,
        content=ApiError(code, message, details or {}, rid).as_dict(),
        headers=headers,
    )
