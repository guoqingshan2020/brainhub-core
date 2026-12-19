"""Stable V3.0 API contract primitives.

These types are deliberately independent from persistence and authentication.  They
are safe to share with the future Web/API implementation without making the current
0.2.0 local workflow pretend to be multi-user ready.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class UserRole(StrEnum):
    USER = "user"
    REVIEWER = "reviewer"
    ADMIN = "admin"
    OPS = "ops"
    AUDITOR = "auditor"


class AccountStatus(StrEnum):
    INVITED = "invited"
    ACTIVE = "active"
    LOCKED = "locked"
    DISABLED = "disabled"


class WorkspaceStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    ARCHIVED = "archived"


@dataclass(frozen=True, slots=True)
class ActorContext:
    """Authenticated actor context passed to future service methods.

    It intentionally contains IDs and roles only.  A caller must not construct it
    from an untrusted ``workspace_id`` request field; the authentication adapter
    will populate it after membership and account checks.
    """

    user_id: str
    roles: frozenset[UserRole]
    workspace_ids: frozenset[str]
    account_status: AccountStatus = AccountStatus.ACTIVE

    def can_access_workspace(self, workspace_id: str) -> bool:
        return self.account_status is AccountStatus.ACTIVE and workspace_id in self.workspace_ids


@dataclass(frozen=True, slots=True)
class ApiError:
    code: str
    message: str
    details: dict[str, Any]
    request_id: str

    def as_dict(self) -> dict[str, dict[str, Any]]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
                "request_id": self.request_id,
            }
        }


def page_params(limit: int = 20, cursor: str | None = None) -> dict[str, Any]:
    """Normalize the common cursor pagination contract without touching storage."""

    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    return {"limit": limit, "cursor": cursor}
