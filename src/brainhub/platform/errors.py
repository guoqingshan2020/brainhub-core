"""Domain failures contain public codes only, never database errors or SQL."""

from __future__ import annotations


class PlatformError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message


def unauthorized() -> PlatformError:
    return PlatformError(401, "UNAUTHENTICATED", "请登录或重新登录")


def not_found() -> PlatformError:
    return PlatformError(404, "RESOURCE_NOT_FOUND", "资源不存在或无权访问")
