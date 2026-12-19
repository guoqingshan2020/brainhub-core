"""Explicit configuration; secrets are excluded from repr and errors."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass(frozen=True, repr=False)
class PlatformSettings:
    business_dsn: str = field(repr=False)
    auth_dsn: str = field(repr=False)
    session_seconds: int = 8 * 60 * 60

    def __post_init__(self):
        if not self.business_dsn or not self.auth_dsn:
            raise ValueError("two restricted PostgreSQL connections are required")
        if not 60 <= self.session_seconds <= 86400:
            raise ValueError("session lifetime must be between 60 and 86400 seconds")

    @classmethod
    def from_environment(cls) -> PlatformSettings:
        return cls(
            business_dsn=os.environ.get("BRAINHUB_PLATFORM_DSN", ""),
            auth_dsn=os.environ.get("BRAINHUB_AUTH_DSN", ""),
        )
