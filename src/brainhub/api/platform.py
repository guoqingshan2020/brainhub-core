"""Explicitly enabled identity and Workspace HTTP endpoints."""

import re
import json
import threading
import time
from collections import OrderedDict, deque
from datetime import datetime
from hashlib import sha256
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import FastAPI, Header, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi import Security
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from brainhub.api.errors import request_id
from brainhub.platform.errors import PlatformError, unauthorized
from brainhub.platform.resource_service import ResourceService
from brainhub.platform.security import token_hash


class ErrorData(BaseModel):
    code: str
    message: str
    details: dict
    request_id: str


class ErrorResponse(BaseModel):
    error: ErrorData


class LoginBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    login_name: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{2,63}$")
    password: SecretStr = Field(min_length=1, max_length=128)


class RenameBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        if not value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("invalid workspace name")
        return value.strip()


class LoginData(BaseModel):
    access_token: str
    token_type: str
    expires_at: datetime


class LoginResponse(BaseModel):
    data: LoginData


class MeData(BaseModel):
    must_change_password: bool = False
    display_name: str = ""
    login_name: str = ""
    user_id: UUID
    roles: list[str]
    workspace_ids: list[UUID]


class MeResponse(BaseModel):
    data: MeData


class WorkspaceData(BaseModel):
    id: UUID
    name: str
    type: str
    status: str
    version: int


class WorkspaceResponse(BaseModel):
    data: WorkspaceData


class WorkspacePage(BaseModel):
    items: list[WorkspaceData]
    next_cursor: str | None


class WorkspaceListResponse(BaseModel):
    data: WorkspacePage


class LoginLimiter:
    """Bounded per-process guard; proxy must also enforce site-wide admission limits."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.entries = OrderedDict()
        self.global_attempts = deque()
        self.lock = threading.Lock()

    def check(self, peer: str, login_name: str):
        key = sha256(f"{peer}\0{login_name}".encode()).hexdigest()
        with self.lock:
            now = self.clock()
            while self.global_attempts and self.global_attempts[0] <= now - 60:
                self.global_attempts.popleft()
            if len(self.global_attempts) >= 120:
                raise PlatformError(429, "RATE_LIMITED", "Login rate limit exceeded")
            attempts = self.entries.setdefault(key, deque())
            self.entries.move_to_end(key)
            while attempts and attempts[0] <= now - 60:
                attempts.popleft()
            if len(attempts) >= 5:
                raise PlatformError(429, "RATE_LIMITED", "璇锋眰杩囦簬棰戠箒锛岃绋嶅悗閲嶈瘯")
            attempts.append(now)
            self.global_attempts.append(now)
            while len(self.entries) > 2048:
                self.entries.popitem(last=False)


def attach_routes(app: FastAPI, service) -> None:
    bearer = HTTPBearer(auto_error=False)
    limiter = LoginLimiter()
    login_slots = threading.BoundedSemaphore(2)

    def session_hash(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)],
    ) -> str:
        if credentials is None:
            if request.headers.get("X-BrainHub-Client") != "web" or request.headers.get("Sec-Fetch-Site") == "cross-site":
                raise unauthorized()
            credential = request.cookies.get("brainhub_session", "")
        elif credentials.scheme.lower() == "bearer":
            credential = credentials.credentials
        else:
            raise unauthorized()
        try:
            hashed = token_hash(credential)
        except ValueError:
            raise unauthorized() from None

        if hasattr(type(service), "password_state"):
            state = service.password_state(hashed)
            if state["must_change_password"] and request.url.path not in {
                "/api/v1/auth/me", "/api/v1/auth/logout", "/api/v1/auth/password",
            }:
                raise PlatformError(403, "PASSWORD_CHANGE_REQUIRED", "Change temporary password first")
        return hashed

    session_dependency = Annotated[str, Security(session_hash)]

    @app.post("/api/v1/auth/login", response_model=LoginResponse, operation_id="login")
    def login(body: LoginBody, request: Request, response: Response):
        peer = request.client.host if request.client else "unknown"
        limiter.check(peer, body.login_name)  # Does not trust X-Forwarded-For.
        if not login_slots.acquire(blocking=False):
            raise PlatformError(429, "RATE_LIMITED", "Login concurrency limit exceeded")
        try:
            data = service.login(body.login_name, body.password.get_secret_value(), request_id(request))
            if request.headers.get("X-BrainHub-Client") == "web":
                secure = request.url.scheme == "https"
                seconds = getattr(getattr(service, "settings", None), "session_seconds", 28800)
                response.set_cookie("brainhub_session", data["access_token"], httponly=True,
                    secure=secure, samesite="strict", path="/api/v1", max_age=seconds)
                response.set_cookie("brainhub_session_present", "1", secure=secure,
                    samesite="strict", path="/", max_age=seconds)
            response.headers["Cache-Control"] = "no-store"
            return {"data": data}
        finally:
            login_slots.release()

    @app.get("/api/v1/auth/me", response_model=MeResponse, operation_id="currentUser")
    def me(session: session_dependency):
        data = service.me(session)
        if hasattr(type(service), "password_state"):
            state = service.password_state(session)
            data.update(must_change_password=state["must_change_password"],
                        display_name=state["display_name"], login_name=state["login_name"])
        return {"data": data}

    @app.post("/api/v1/auth/logout", status_code=204, operation_id="logout")
    def logout(request: Request, session: session_dependency):
        service.logout(session, request_id(request))
        response = Response(status_code=204)
        response.delete_cookie("brainhub_session", path="/api/v1")
        response.delete_cookie("brainhub_session_present", path="/")
        return response

    @app.post("/api/v1/auth/password", status_code=204, operation_id="changeOwnPassword")
    def change_password(body: PasswordChangeBody, request: Request, session: session_dependency):
        peer = request.client.host if request.client else "unknown"
        limiter.check(peer, "password-change")
        service.change_password(session, body.current_password.get_secret_value(), body.new_password.get_secret_value())
        response = Response(status_code=204)
        response.delete_cookie("brainhub_session", path="/api/v1")
        response.delete_cookie("brainhub_session_present", path="/")
        return response

    @app.get(
        "/api/v1/workspaces", response_model=WorkspaceListResponse, operation_id="listWorkspaces"
    )
    def workspaces(
        session: session_dependency,
        limit: int = Query(default=20, ge=1, le=100),
        cursor: UUID | None = None,
    ):
        return {"data": service.workspaces(session, limit, cursor)}

    @app.get(
        "/api/v1/workspaces/{workspace_id}",
        response_model=WorkspaceResponse,
        operation_id="getWorkspace",
    )
    def workspace(workspace_id: UUID, response: Response, session: session_dependency):
        data = service.workspace(session, workspace_id)
        response.headers["ETag"] = f'"{data["version"]}"'
        return {"data": data}

    @app.patch(
        "/api/v1/workspaces/{workspace_id}",
        response_model=WorkspaceResponse,
        operation_id="renameWorkspace",
    )
    def rename(
        workspace_id: UUID,
        body: RenameBody,
        request: Request,
        response: Response,
        session: session_dependency,
        if_match: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None),
    ):
        if if_match is None:
            raise PlatformError(428, "PRECONDITION_REQUIRED", "闇€瑕?If-Match 鐗堟湰鏉′欢")
        if not re.fullmatch(r'"[1-9][0-9]{0,9}"', if_match):
            raise PlatformError(400, "INVALID_VERSION", "If-Match 鏍煎紡閿欒")
        if not idempotency_key or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", idempotency_key):
            raise PlatformError(400, "INVALID_IDEMPOTENCY_KEY", "闇€瑕佹湁鏁堝箓绛夐敭")
        data = service.rename_workspace(
            session,
            workspace_id,
            body.name,
            int(if_match[1:-1]),
            idempotency_key,
            request_id(request),
        )
        response.headers["ETag"] = f'"{data["version"]}"'
        return {"data": data}

    resources = ResourceService(service.settings) if hasattr(service, "settings") else service
    from brainhub.platform.knowledge_service import KnowledgeService

    knowledge = KnowledgeService(service.settings) if hasattr(service, "settings") else service

    from brainhub.platform.sharing_service import SharingService

    sharing = SharingService(service.settings) if hasattr(service, "settings") else service

    @app.post("/api/v1/workspaces/{workspace_id}/cards/{card_id}/share", operation_id="submitShare")
    def submit_share(
        workspace_id: UUID,
        card_id: UUID,
        session: session_dependency,
        if_match: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None),
    ):
        return {
            "data": sharing.submit(
                session, workspace_id, card_id, version_header(if_match), idempotency_key
            )
        }

    @app.get("/api/v1/workspaces/{workspace_id}/submissions", operation_id="listSubmissions")
    def list_submissions(
        workspace_id: UUID,
        session: session_dependency,
        cursor: UUID | None = None,
        limit: int = Query(50, ge=1, le=100),
    ):
        return {"data": sharing.submissions(session, workspace_id, cursor, limit)}

    @app.get(
        "/api/v1/workspaces/{workspace_id}/submissions/{submission_id}",
        operation_id="submissionDetail",
    )
    def submission_detail(workspace_id: UUID, submission_id: UUID, session: session_dependency):
        return {"data": sharing.submission_detail(session, workspace_id, submission_id)}

    @app.post(
        "/api/v1/workspaces/{workspace_id}/submissions/{submission_id}/withdraw",
        operation_id="withdrawSubmission",
    )
    def withdraw_submission(
        workspace_id: UUID,
        submission_id: UUID,
        session: session_dependency,
        if_match: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None),
    ):
        return {
            "data": sharing.withdraw(
                session, workspace_id, submission_id, version_header(if_match), idempotency_key
            )
        }

    @app.get("/api/v1/reviews", operation_id="reviewQueue")
    def review_queue(
        session: session_dependency,
        cursor: UUID | None = None,
        limit: int = Query(50, ge=1, le=100),
    ):
        return {"data": sharing.review_queue(session, cursor, limit)}

    @app.post("/api/v1/reviews/{submission_id}/{decision}", operation_id="reviewDecision")
    def review_decision(
        submission_id: UUID,
        decision: str,
        session: session_dependency,
        body: ReviewBody | None = None,
        if_match: str | None = Header(default=None),
    ):
        return {
            "data": sharing.decide(
                session,
                submission_id,
                decision,
                version_header(if_match),
                body.note if body else "",
            )
        }

    @app.get("/api/v1/shared", operation_id="sharedLibrary")
    def shared_library(
        session: session_dependency,
        cursor: UUID | None = None,
        limit: int = Query(50, ge=1, le=100),
    ):
        return {"data": sharing.library(session, cursor, limit)}

    @app.get("/api/v1/shared/{shared_id}", operation_id="sharedDetail")
    def shared_detail(shared_id: UUID, session: session_dependency):
        return {"data": sharing.shared_detail(session, shared_id)}

    from brainhub.platform.governance_service import GovernanceService

    governance = GovernanceService(service.settings) if hasattr(service, "settings") else service

    @app.get("/api/v1/operations/overview", operation_id="operationsOverview")
    def operations_overview(session: session_dependency):
        return {"data": governance.overview(session)}

    @app.get("/api/v1/operations/tasks", operation_id="operationalTasks")
    def operational_tasks(session: session_dependency):
        return {"data": governance.tasks(session)}

    @app.get("/api/v1/audit/events", operation_id="auditEvents")
    def audit_events(session: session_dependency):
        return {"data": governance.audit(session)}

    @app.post(
        "/api/v1/workspaces/{workspace_id}/imports/preview", operation_id="previewMarkdownImport"
    )
    def preview_import(workspace_id: UUID, body: MarkdownImportBody, session: session_dependency):
        return {
            "data": knowledge.import_preview(session, workspace_id, body.book_id, body.markdown)
        }

    @app.post("/api/v1/workspaces/{workspace_id}/imports", operation_id="applyMarkdownImport")
    def apply_import(
        workspace_id: UUID,
        body: MarkdownImportBody,
        session: session_dependency,
        idempotency_key: str | None = Header(default=None),
    ):
        return {
            "data": knowledge.import_markdown(
                session,
                workspace_id,
                body.book_id,
                body.title,
                body.markdown,
                body.preview_sha256,
                idempotency_key,
            )
        }

    @app.post(
        "/api/v1/workspaces/{workspace_id}/cards/{card_id}/evidence",
        operation_id="attachCardEvidence",
    )
    def attach_evidence(
        workspace_id: UUID,
        card_id: UUID,
        body: EvidenceBody,
        session: session_dependency,
        if_match: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None),
    ):
        return {
            "data": knowledge.attach_evidence(
                session,
                workspace_id,
                card_id,
                body.chunk_id,
                body.quote,
                version_header(if_match),
                idempotency_key,
            )
        }

    @app.get(
        "/api/v1/workspaces/{workspace_id}/cards/{card_id}/download",
        operation_id="downloadPublishedBundle",
    )
    def download_bundle(workspace_id: UUID, card_id: UUID, session: session_dependency):
        from brainhub.platform.exporting import render_bundle

        data = knowledge.export_revision(session, workspace_id, card_id)
        return Response(
            content=render_bundle(data),
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="brainhub-card.zip"'},
        )

    @app.get(
        "/api/v1/workspaces/{workspace_id}/cards/{card_id}/history", operation_id="cardHistory"
    )
    def card_history(workspace_id: UUID, card_id: UUID, session: session_dependency):
        return {"data": knowledge.card_history(session, workspace_id, card_id)}

    @app.post(
        "/api/v1/workspaces/{workspace_id}/cards/{card_id}/restore",
        operation_id="restoreCardRevision",
    )
    def restore_card(
        workspace_id: UUID,
        card_id: UUID,
        body: CreateCardBody,
        session: session_dependency,
        if_match: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None),
    ):
        return {
            "data": knowledge.restore_card(
                session,
                workspace_id,
                card_id,
                body.revision_id,
                version_header(if_match),
                idempotency_key,
            )
        }

    @app.get(
        "/api/v1/workspaces/{workspace_id}/books/{book_id}/chunks", operation_id="listSourceChunks"
    )
    def source_chunks(workspace_id: UUID, book_id: UUID, session: session_dependency):
        return {"data": knowledge.source_chunks(session, workspace_id, book_id)}

    def version_header(value):
        if value is None:
            raise PlatformError(428, "PRECONDITION_REQUIRED", "If-Match required")
        if not re.fullmatch(r'"[1-9][0-9]{0,9}"', value):
            raise PlatformError(400, "INVALID_VERSION", "Invalid If-Match")
        return int(value[1:-1])

    @app.get("/api/v1/workspaces/{workspace_id}/cards", operation_id="listCards")
    def list_cards(workspace_id: UUID, session: session_dependency):
        return {"data": knowledge.cards(session, workspace_id)}

    @app.get("/api/v1/workspaces/{workspace_id}/cards/{card_id}", operation_id="getCard")
    def get_card(workspace_id: UUID, card_id: UUID, session: session_dependency):
        return {"data": knowledge.get_card(session, workspace_id, card_id)}

    @app.post("/api/v1/workspaces/{workspace_id}/cards", operation_id="createCard")
    def create_card(
        workspace_id: UUID,
        body: CreateCardBody,
        session: session_dependency,
        idempotency_key: str | None = Header(default=None),
    ):
        return {
            "data": knowledge.create_card(session, workspace_id, body.revision_id, idempotency_key)
        }

    @app.patch("/api/v1/workspaces/{workspace_id}/cards/{card_id}", operation_id="editCard")
    def edit_card(
        workspace_id: UUID,
        card_id: UUID,
        body: EditCardBody,
        session: session_dependency,
        if_match: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None),
    ):
        return {
            "data": knowledge.edit_card(
                session,
                workspace_id,
                card_id,
                body.title,
                body.body,
                version_header(if_match),
                idempotency_key,
            )
        }

    @app.get(
        "/api/v1/workspaces/{workspace_id}/cards/{card_id}/relations", operation_id="cardRelations"
    )
    def card_relations(workspace_id: UUID, card_id: UUID, session: session_dependency):
        return {"data": knowledge.relations(session, workspace_id, card_id)}

    @app.post(
        "/api/v1/workspaces/{workspace_id}/cards/{card_id}/relations", operation_id="attachRelation"
    )
    def attach_relation(
        workspace_id: UUID,
        card_id: UUID,
        body: RelationBody,
        session: session_dependency,
        if_match: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None),
    ):
        return {
            "data": knowledge.attach_relation(
                session,
                workspace_id,
                card_id,
                body.target_card_id,
                body.kind,
                version_header(if_match),
                idempotency_key,
            )
        }

    @app.post(
        "/api/v1/workspaces/{workspace_id}/search-index", operation_id="indexPublishedEmbeddings"
    )
    def index_embeddings(workspace_id: UUID, session: session_dependency):
        return {"data": knowledge.index_embeddings(session, workspace_id)}

    @app.get(
        "/api/v1/workspaces/{workspace_id}/vector-search", operation_id="vectorSearchPublished"
    )
    def vector_search(
        workspace_id: UUID,
        session: session_dependency,
        q: str = Query(min_length=1, max_length=200),
    ):
        return {"data": knowledge.vector_search(session, workspace_id, q)}

    @app.get("/api/v1/reviews/{submission_id}/history", operation_id="reviewHistory")
    def review_history(submission_id: UUID, session: session_dependency):
        return {"data": sharing.review_history(session, submission_id)}

    @app.post(
        "/api/v1/workspaces/{workspace_id}/cards/{card_id}/share-successor",
        operation_id="submitShareSuccessor",
    )
    def share_successor(
        workspace_id: UUID,
        card_id: UUID,
        body: SuccessorBody,
        session: session_dependency,
        if_match: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None),
    ):
        return {
            "data": sharing.submit(
                session,
                workspace_id,
                card_id,
                version_header(if_match),
                idempotency_key,
                body.previous_submission_id,
            )
        }

    @app.get("/api/v1/admin/users", operation_id="governanceUsers")
    def governance_users(session: session_dependency):
        return {"data": governance.users(session)}

    @app.get("/api/v1/admin/users/{user_id}", operation_id="managedUserDetail")
    def managed_user(user_id: UUID, session: session_dependency):
        return {"data": governance.managed(session, "users", user_id)}

    @app.post("/api/v1/admin/users", operation_id="requestUserCreation")
    def request_user(body: ManagedUserCreateBody, session: session_dependency):
        return {"data": governance.manage(session, uuid4(), "user.create",
            {"login_name": body.login_name, "display_name": body.display_name, "roles": body.roles},
            body.temporary_password.get_secret_value())}

    @app.post("/api/v1/admin/users/{user_id}/password-reset", operation_id="requestPasswordReset")
    def reset_user_password(user_id: UUID, body: PasswordResetBody, session: session_dependency):
        if body.expected_version is None:
            raise PlatformError(428, "PRECONDITION_REQUIRED", "User metadata version required")
        return {"data": governance.manage(session, user_id, "user.password", {},
            body.temporary_password.get_secret_value(), body.expected_version)}

    @app.get("/api/v1/admin/workspaces", operation_id="managedWorkspaces")
    def managed_workspaces(session: session_dependency):
        return {"data": governance.managed(session, "workspaces")}

    @app.get("/api/v1/admin/workspaces/{workspace_id}", operation_id="managedWorkspaceDetail")
    def managed_workspace(workspace_id: UUID, session: session_dependency):
        return {"data": governance.managed(session, "workspaces", workspace_id)}

    @app.post("/api/v1/admin/management", operation_id="manageIdentityOrWorkspace")
    def manage_identity(body: DirectManagementBody, session: session_dependency):
        return {"data": governance.manage(session, body.target_id, body.action, body.payload,
                                         expected_version=body.expected_version)}

    @app.get("/api/v1/admin/approvals", operation_id="governanceApprovals")
    def governance_approvals(session: session_dependency):
        return {"data": governance.approvals(session)}

    @app.post("/api/v1/admin/approvals", operation_id="proposeGovernanceChange")
    def propose_governance(body: GovernanceBody, session: session_dependency):
        if body.action in {"user.profile", "workspace.create", "workspace.profile", "workspace.status"} and body.expected_version is None:
            raise PlatformError(428, "PRECONDITION_REQUIRED", "Target metadata version required")
        return {"data": governance.propose(session, body.target_id, body.action, body.payload, body.expected_version)}

    @app.post(
        "/api/v1/admin/approvals/{approval_id}/{decision}", operation_id="decideGovernanceChange"
    )
    def decide_governance(
        approval_id: UUID,
        decision: str,
        session: session_dependency,
        if_match: str | None = Header(default=None),
    ):
        return {"data": governance.decide(session, approval_id, version_header(if_match), decision)}

    @app.get("/api/v1/operations/health", operation_id="runtimeHealth")
    def runtime_health(session: session_dependency):
        return {"data": governance.health(session)}

    @app.get("/api/v1/operations/archive-gaps", operation_id="archiveGaps")
    def archive_gaps(session: session_dependency):
        return {"data": governance.archive_gaps(session)}

    @app.get("/api/v1/audit/governance", operation_id="governanceAudit")
    def governance_audit(session: session_dependency):
        return {"data": governance.governance_events(session)}

    from brainhub.platform.bundle_import import BundleImportService

    bundles = BundleImportService(service.settings) if hasattr(service, "settings") else service

    @app.post(
        "/api/v1/workspaces/{workspace_id}/imports/zip/preview", operation_id="previewZipImport"
    )
    async def preview_zip(
        workspace_id: UUID,
        book_id: UUID,
        request: Request,
        session: session_dependency,
        card_id: UUID | None = None,
    ):
        from anyio import to_thread
        from functools import partial

        data = await request.body()
        return {
            "data": await to_thread.run_sync(
                partial(bundles.preview_bundle, session, workspace_id, book_id, data, card_id)
            )
        }

    @app.post("/api/v1/workspaces/{workspace_id}/imports/zip/apply", operation_id="applyZipImport")
    async def apply_zip(
        workspace_id: UUID,
        book_id: UUID,
        preview_sha256: str,
        preview_id: UUID,
        request: Request,
        session: session_dependency,
        card_id: UUID | None = None,
        if_match: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None),
    ):
        from anyio import to_thread
        from functools import partial

        data = await request.body()
        version = version_header(if_match) if card_id else None
        return {
            "data": await to_thread.run_sync(
                partial(
                    bundles.apply_bundle,
                    session,
                    workspace_id,
                    book_id,
                    data,
                    preview_sha256,
                    idempotency_key,
                    card_id,
                    version,
                    preview_id,
                )
            )
        }

    @app.get("/api/v1/workspaces/{workspace_id}/archives", operation_id="listArchives")
    def list_archives(workspace_id: UUID, session: session_dependency):
        return {"data": knowledge.archive_jobs(session, workspace_id)}

    @app.post(
        "/api/v1/workspaces/{workspace_id}/cards/{card_id}/{action}", operation_id="cardAction"
    )
    def card_action(
        workspace_id: UUID,
        card_id: UUID,
        action: str,
        session: session_dependency,
        if_match: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None),
    ):
        return {
            "data": knowledge.card_action(
                session, workspace_id, card_id, action, version_header(if_match), idempotency_key
            )
        }

    @app.get("/api/v1/workspaces/{workspace_id}/search", operation_id="searchPublished")
    def search_published(
        workspace_id: UUID,
        session: session_dependency,
        q: str = Query(min_length=1, max_length=200),
    ):
        return {"data": knowledge.search(session, workspace_id, q)}

    @app.get(
        "/api/v1/workspaces/{workspace_id}/cards/{card_id}/export",
        operation_id="exportPublishedRevision",
    )
    def export_published(workspace_id: UUID, card_id: UUID, session: session_dependency):
        return {"data": knowledge.export_revision(session, workspace_id, card_id)}

    @app.post("/api/v1/workspaces/{workspace_id}/books", operation_id="createBook")
    def create_book(workspace_id: UUID, body: BookBody, session: session_dependency):
        return {"data": resources.create_book(session, workspace_id, body.title)}

    @app.get("/api/v1/workspaces/{workspace_id}/books", operation_id="listBooks")
    def list_books(
        workspace_id: UUID, session: session_dependency, limit: int = Query(20, ge=1, le=100)
    ):
        return {"data": resources.list_books(session, workspace_id, limit)}

    @app.get("/api/v1/workspaces/{workspace_id}/books/{book_id}", operation_id="getBook")
    def get_book(workspace_id: UUID, book_id: UUID, session: session_dependency):
        return {"data": resources.get_book(session, workspace_id, book_id)}

    @app.post("/api/v1/workspaces/{workspace_id}/uploads", operation_id="createUpload")
    def create_upload(workspace_id: UUID, body: UploadBody, session: session_dependency):
        if body.book_id is None:
            raise PlatformError(422, "BOOK_REQUIRED", "book_id is required")
        return {
            "data": resources.create_upload(
                session,
                workspace_id,
                body.book_id,
                body.filename,
                body.content_type,
                body.expected_size,
                body.expected_sha256,
            )
        }

    @app.post(
        "/api/v1/workspaces/{workspace_id}/books/{book_id}/uploads", operation_id="createBookUpload"
    )
    def create_book_upload(
        workspace_id: UUID, book_id: UUID, body: UploadBody, session: session_dependency
    ):
        return {
            "data": resources.create_upload(
                session,
                workspace_id,
                book_id,
                body.filename,
                body.content_type,
                body.expected_size,
                body.expected_sha256,
            )
        }

    @app.get("/api/v1/workspaces/{workspace_id}/uploads/{upload_id}", operation_id="getUpload")
    def get_upload(workspace_id: UUID, upload_id: UUID, session: session_dependency):
        return {"data": resources.get_upload(session, workspace_id, upload_id)}

    @app.post(
        "/api/v1/workspaces/{workspace_id}/uploads/{upload_id}/cancel", operation_id="cancelUpload"
    )
    def cancel_upload(workspace_id: UUID, upload_id: UUID, session: session_dependency):
        return {"data": resources.cancel_upload(session, workspace_id, upload_id)}

    @app.put(
        "/api/v1/workspaces/{workspace_id}/uploads/{upload_id}/content",
        operation_id="putUploadContent",
    )
    async def put_upload_content(
        workspace_id: UUID, upload_id: UUID, request: Request, session: session_dependency
    ):
        content = await request.body()
        if not content:
            raise PlatformError(422, "EMPTY_UPLOAD", "Upload body is empty")
        from anyio import to_thread
        from functools import partial

        result = await to_thread.run_sync(
            partial(resources.put_upload_content, session, workspace_id, upload_id, content)
        )
        return {"data": result}

    @app.post(
        "/api/v1/workspaces/{workspace_id}/uploads/{upload_id}/complete",
        operation_id="completeUpload",
    )
    def complete_upload(
        workspace_id: UUID, upload_id: UUID, body: CompleteUploadBody, session: session_dependency
    ):
        return {"data": resources.complete_upload(session, workspace_id, upload_id)}

    from brainhub.platform.model_access import ModelAccessService
    model_access = ModelAccessService(service.settings) if hasattr(service, "settings") else service

    @app.get("/api/v1/tasks/{task_id}/workspace", operation_id="resolveOwnTaskWorkspace")
    def resolve_task_workspace(task_id: UUID, session: session_dependency):
        from brainhub.platform.db import transaction
        with transaction(service.settings.business_dsn, "app", session) as c:
            actor, _ = resources._identity(c, session)
            row = c.execute("SELECT workspace_id FROM brainhub.tasks WHERE id=%s AND created_by=%s", (task_id, actor)).fetchone()
            if not row:
                from brainhub.platform.errors import not_found
                raise not_found()
            return {"data": {"workspace_id": row["workspace_id"]}}

    @app.get("/api/v1/admin/workspaces/{workspace_id}/model-policy", operation_id="workspaceModelPolicy")
    def model_policy(workspace_id: UUID, session: session_dependency):
        return {"data": model_access.policy(session, workspace_id)}

    @app.put("/api/v1/admin/workspaces/{workspace_id}/model-policy", operation_id="setWorkspaceModelPolicy")
    def set_model_policy(workspace_id: UUID, body: ModelPolicyBody, session: session_dependency):
        return {"data": model_access.policy(session, workspace_id, body.cloud_enabled)}

    @app.get("/api/v1/workspaces/{workspace_id}/books/{book_id}/distillation-options", operation_id="distillationOptions")
    def distillation_options(workspace_id: UUID, book_id: UUID, session: session_dependency):
        return {"data": model_access.options(session, workspace_id, book_id)}

    @app.post("/api/v1/workspaces/{workspace_id}/tasks/{task_id}/revoke-cloud", status_code=204, operation_id="revokeTaskCloudConsent")
    def revoke_cloud(workspace_id: UUID, task_id: UUID, session: session_dependency):
        model_access.revoke(session, workspace_id, task_id)
        return Response(status_code=204)

    @app.post(
        "/api/v1/workspaces/{workspace_id}/books/{book_id}/parse", operation_id="createParseTask"
    )
    def parse_book(workspace_id: UUID, book_id: UUID, body: TaskBody, session: session_dependency):
        return {
            "data": public_task(
                resources.create_task(session, workspace_id, book_id, "parse", body.payload)
            )
        }

    @app.post(
        "/api/v1/workspaces/{workspace_id}/books/{book_id}/distill",
        operation_id="createDistillTask",
    )
    def distill_book(
        workspace_id: UUID, book_id: UUID, body: DistillTaskBody, session: session_dependency
    ):
        return {
            "data": public_task(
                resources.create_task(session, workspace_id, book_id, "distill", body.payload,
                    body.model_backend, body.document_sha256, body.cloud_consent)
            )
        }

    @app.get("/api/v1/workspaces/{workspace_id}/books/{book_id}/structure", operation_id="getBookStructure")
    def book_structure(workspace_id: UUID, book_id: UUID, session: session_dependency,
                       document_id: UUID | None = None,
                       section_id: str | None = Query(None, pattern=r"^section-[1-9][0-9]{0,3}$"),
                       offset: int = Query(0, ge=0, le=1000000)):
        from brainhub.platform.structure_service import StructureService
        return {"data": StructureService(resources.settings).preview(
            session, workspace_id, book_id, document_id, section_id, offset)}

    @app.get('/api/v1/workspaces/{workspace_id}/books/{book_id}/source-preview',operation_id='previewOriginalBookSource')
    def original_source(workspace_id:UUID,book_id:UUID,document_id:UUID,session:session_dependency,
                        page:int=Query(1,ge=1,le=1000),paragraph:int=Query(1,ge=1,le=2000000),
                        line:int|None=Query(None,ge=1,le=2000000),
                        block_id:str|None=Query(None,pattern=r'^block-[1-9][0-9]{0,4}$')):
        from brainhub.platform.source_preview import SourcePreviewService
        return {'data':SourcePreviewService(resources.settings).read(session,workspace_id,book_id,document_id,page,paragraph,line,block_id)}

    def workbench():
        from brainhub.platform.book_workbench import BookWorkbenchService
        return BookWorkbenchService(resources.settings)

    @app.get('/api/v1/workspaces/{workspace_id}/books/{book_id}/source-blocks', operation_id='listBookSourceBlocks')
    def source_blocks(workspace_id:UUID, book_id:UUID, document_id:UUID, session:session_dependency,
                      offset:int=Query(0,ge=0,le=50000), page:int|None=Query(None,ge=1,le=1000),
                      noise_only:bool=False):
        from brainhub.platform.source_blocks import SourceBlocksService
        return {'data':SourceBlocksService(resources.settings).list(session,workspace_id,book_id,document_id,offset,page,noise_only)}

    @app.put('/api/v1/workspaces/{workspace_id}/books/{book_id}/structure',operation_id='correctBookStructure')
    def correct_structure(workspace_id:UUID,book_id:UUID,body:StructureCorrectionBody,session:session_dependency):
        return {'data':workbench().correct(session,workspace_id,book_id,body.document_id,body.expected_version,body.sections)}

    @app.post('/api/v1/workspaces/{workspace_id}/books/{book_id}/source-block-corrections',operation_id='correctBookSourceBlocks')
    def correct_source_blocks(workspace_id:UUID,book_id:UUID,body:SourceBlockCorrectionBody,session:session_dependency):
        from brainhub.platform.source_blocks import SourceBlocksService
        return {'data':SourceBlocksService(resources.settings).correct(session,workspace_id,book_id,body.document_id,body.structure_version,[c.model_dump() for c in body.changes],body.reason)}

    @app.get('/api/v1/workspaces/{workspace_id}/books/{book_id}/source-block-corrections',operation_id='listBookSourceBlockCorrections')
    def source_block_history(workspace_id:UUID,book_id:UUID,session:session_dependency,offset:int=Query(0,ge=0,le=100000)):
        from brainhub.platform.source_blocks import SourceBlocksService
        return {'data':SourceBlocksService(resources.settings).history(session,workspace_id,book_id,offset)}

    @app.post('/api/v1/workspaces/{workspace_id}/books/{book_id}/analyses',operation_id='createBookAnalysis')
    def launch_analysis(workspace_id:UUID,book_id:UUID,body:BookAnalysisBody,session:session_dependency):
        return {'data':workbench().launch(session,workspace_id,book_id,body.document_id,body.structure_version,body.operation,body.section_id,body.model_backend,body.cloud_consent)}

    @app.get('/api/v1/workspaces/{workspace_id}/books/{book_id}/analyses',operation_id='listBookAnalyses')
    def book_analyses(workspace_id:UUID,book_id:UUID,document_id:UUID,structure_version:int,session:session_dependency,offset:int=Query(default=0,ge=0,le=100000),section_id:str|None=None):
        return {'data':workbench().analyses(session,workspace_id,book_id,document_id,structure_version,offset,section_id)}

    @app.put('/api/v1/workspaces/{workspace_id}/books/{book_id}/analyses/{task_id}/review',operation_id='reviewBookSummary')
    def review_summary(workspace_id:UUID,book_id:UUID,task_id:UUID,body:SummaryReviewBody,session:session_dependency):
        return {'data':workbench().review(session,workspace_id,book_id,task_id,body.status,body.expected_version)}

    def book_knowledge_service():
        from brainhub.platform.book_knowledge import BookKnowledgeService
        return BookKnowledgeService(resources.settings)

    @app.get('/api/v1/workspaces/{workspace_id}/books/{book_id}/knowledge-units',operation_id='listBookKnowledgeUnits')
    def book_units(workspace_id:UUID,book_id:UUID,document_id:UUID,structure_version:int,session:session_dependency,offset:int=Query(0,ge=0,le=100000)):
        return {'data':book_knowledge_service().units(session,workspace_id,book_id,document_id,structure_version,offset)}

    @app.put('/api/v1/workspaces/{workspace_id}/books/{book_id}/knowledge-units/review',operation_id='reviewBookKnowledgeUnit')
    def unit_review(workspace_id:UUID,book_id:UUID,body:KnowledgeUnitReviewBody,session:session_dependency):
        return {'data':book_knowledge_service().review_unit(session,workspace_id,book_id,body.document_id,body.structure_version,body.unit_id,body.status,body.expected_version,body.reason)}

    @app.post('/api/v1/workspaces/{workspace_id}/books/{book_id}/knowledge-merges',operation_id='mergeBookKnowledgeUnits')
    def unit_merge(workspace_id:UUID,book_id:UUID,body:KnowledgeMergeBody,session:session_dependency):
        return {'data':book_knowledge_service().merge(session,workspace_id,book_id,body.document_id,body.structure_version,body.unit_ids,body.expected_review_versions,body.name,body.statement,body.reason)}

    @app.put('/api/v1/workspaces/{workspace_id}/books/{book_id}/knowledge-merges/{merge_id}/revoke',operation_id='revokeBookKnowledgeMerge')
    def revoke_unit_merge(workspace_id:UUID,book_id:UUID,merge_id:UUID,body:KnowledgeMergeRevokeBody,session:session_dependency):
        return {'data':book_knowledge_service().revoke_merge(session,workspace_id,book_id,body.document_id,body.structure_version,merge_id,body.expected_version)}

    @app.post('/api/v1/workspaces/{workspace_id}/books/{book_id}/semantic-duplicates',operation_id='suggestBookSemanticDuplicates')
    def semantic_units(workspace_id:UUID,book_id:UUID,body:KnowledgeScopeBody,session:session_dependency):
        return {'data':book_knowledge_service().suggestions(session,workspace_id,book_id,body.document_id,body.structure_version)}

    @app.get('/api/v1/workspaces/{workspace_id}/books/{book_id}/knowledge-coverage',operation_id='getBookKnowledgeCoverage')
    def unit_coverage(workspace_id:UUID,book_id:UUID,document_id:UUID,structure_version:int,session:session_dependency):
        return {'data':book_knowledge_service().coverage(session,workspace_id,book_id,document_id,structure_version)}

    @app.get('/api/v1/workspaces/{workspace_id}/books/{book_id}/duplicates',operation_id='findBookDuplicates')
    def book_duplicates(workspace_id:UUID,book_id:UUID,session:session_dependency):
        return {'data':workbench().duplicates(session,workspace_id,book_id)}

    @app.put('/api/v1/workspaces/{workspace_id}/books/{book_id}/duplicates',operation_id='decideBookDuplicate')
    def decide_duplicate(workspace_id:UUID,book_id:UUID,body:DuplicateDecisionBody,session:session_dependency):
        return {'data':workbench().decide_duplicate(session,workspace_id,book_id,body.candidate_id,body.other_id,body.decision)}

    @app.get("/api/v1/workspaces/{workspace_id}/candidates", operation_id="listCandidates")
    def list_candidates(workspace_id: UUID, session: session_dependency,
                        task_id: UUID | None = None, offset: int = Query(0, ge=0, le=1000000)):
        return {"data": resources.candidates(session, workspace_id, task_id, offset)}

    @app.get("/api/v1/workspaces/{workspace_id}/tasks", operation_id="listTasks")
    def list_tasks(
        workspace_id: UUID, session: session_dependency, limit: int = Query(50, ge=1, le=100)
    ):
        page = resources.list_tasks(session, workspace_id, limit)
        return {"data": {**page, "items": [public_task(t) for t in page["items"]]}}

    @app.get("/api/v1/workspaces/{workspace_id}/tasks/{task_id}", operation_id="getTask")
    def get_task(workspace_id: UUID, task_id: UUID, session: session_dependency):
        return {"data": public_task(resources.get_task(session, workspace_id, task_id))}

    @app.post("/api/v1/workspaces/{workspace_id}/tasks/{task_id}/cancel", operation_id="cancelTask")
    def cancel_task(workspace_id: UUID, task_id: UUID, session: session_dependency):
        return {"data": public_task(resources.cancel_task(session, workspace_id, task_id))}

    @app.post("/api/v1/workspaces/{workspace_id}/tasks/{task_id}/retry", operation_id="retryTask")
    def retry_task(workspace_id: UUID, task_id: UUID, session: session_dependency):
        return {"data": public_task(resources.retry_task(session, workspace_id, task_id))}

    @app.get("/api/v1/workspaces/{workspace_id}/tasks/{task_id}/events", operation_id="taskEvents")
    def task_events(
        workspace_id: UUID, task_id: UUID, session: session_dependency, after: int = Query(0, ge=0)
    ):
        return {"data": {"items": resources.events(session, workspace_id, task_id, after)}}

    @app.get(
        "/api/v1/workspaces/{workspace_id}/tasks/{task_id}/events/stream",
        operation_id="taskEventsStream",
    )
    async def task_events_stream(
        workspace_id: UUID,
        task_id: UUID,
        request: Request,
        session: session_dependency,
        last_event_id: int = Header(default=0, alias="Last-Event-ID", ge=0),
    ):
        import asyncio
        from functools import partial
        from anyio import to_thread
        from fastapi.responses import StreamingResponse

        # Reject unauthorized/missing tasks before the response headers are committed.
        await to_thread.run_sync(partial(resources.get_task, session, workspace_id, task_id))

        async def stream():
            cursor = last_event_id
            for _ in range(300):
                if await request.is_disconnected():
                    return
                try:
                    task = await to_thread.run_sync(
                        partial(resources.get_task, session, workspace_id, task_id)
                    )
                    items = await to_thread.run_sync(
                        partial(resources.events, session, workspace_id, task_id, cursor)
                    )
                except PlatformError:
                    yield "event: access_revoked\ndata: {}\n\n"
                    return
                for event in items:
                    cursor = event["sequence"]
                    yield encode_task_event(event)
                if task["status"] in {"succeeded", "failed", "cancelled"} and not items:
                    yield "event: complete\ndata: {}\n\n"
                    return
                yield ": heartbeat\n\n"
                await asyncio.sleep(1)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )


class BookBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=300)


class UploadBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book_id: UUID | None = None
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=255)
    expected_size: int | None = Field(default=None, gt=0)
    expected_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class CompleteUploadBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TaskBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payload: dict = Field(default_factory=dict)


class ModelPolicyBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    cloud_enabled: bool


class StructureCorrectionBody(BaseModel):
    model_config=ConfigDict(extra='forbid')
    document_id:UUID
    expected_version:int=Field(ge=0,strict=True)
    sections:list[dict]=Field(min_length=1,max_length=2000)


class SourceBlockChangeBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    block_id:str=Field(pattern=r'^block-[1-9][0-9]{0,4}$')
    sha256:str=Field(pattern=r'^[a-f0-9]{64}$')
    included:bool=Field(strict=True)


class SourceBlockCorrectionBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    document_id:UUID
    structure_version:int=Field(ge=0,strict=True)
    changes:list[SourceBlockChangeBody]=Field(min_length=1,max_length=100)
    reason:str=Field(min_length=1,max_length=200)


class BookAnalysisBody(BaseModel):
    model_config=ConfigDict(extra='forbid')
    document_id:UUID
    structure_version:int=Field(ge=1,strict=True)
    operation:str=Field(pattern='^(chapter-summary|book-synthesis|knowledge-extraction)$')
    section_id:str|None=Field(default=None,pattern=r'^section-[1-9][0-9]{0,3}$')
    model_backend:str=Field(pattern='^(local-ollama|authorized-cloud)$')
    cloud_consent:bool=Field(default=False,strict=True)


class SummaryReviewBody(BaseModel):
    model_config=ConfigDict(extra='forbid')
    status:str=Field(pattern='^(confirmed|rejected)$')
    expected_version:int=Field(ge=0,strict=True)


class KnowledgeScopeBody(BaseModel):
    model_config=ConfigDict(extra='forbid')
    document_id:UUID
    structure_version:int=Field(ge=1,strict=True)


class KnowledgeUnitReviewBody(KnowledgeScopeBody):
    unit_id:str=Field(pattern=r'^[0-9a-f-]{36}:[0-9]{1,6}:[0-5]$')
    status:str=Field(pattern='^(accepted|rejected)$')
    expected_version:int=Field(ge=0,strict=True)
    reason:str=Field(min_length=1,max_length=500)

    @field_validator('reason')
    @classmethod
    def clean_reason(cls,value):
        if not value.strip():
            raise ValueError('reason required')
        return value.strip()


class KnowledgeMergeBody(KnowledgeScopeBody):
    unit_ids:list[str]=Field(min_length=2,max_length=10)
    expected_review_versions:dict[str,Annotated[int,Field(ge=0,strict=True)]]=Field(min_length=2,max_length=10)
    name:str=Field(min_length=1,max_length=120)
    statement:str=Field(min_length=1,max_length=1000)
    reason:str=Field(min_length=1,max_length=500)

    @field_validator('name','statement','reason')
    @classmethod
    def nonblank(cls,value):
        if not value.strip():
            raise ValueError('nonblank value required')
        return value.strip()


class KnowledgeMergeRevokeBody(KnowledgeScopeBody):
    expected_version:int=Field(ge=1,strict=True)


class DuplicateDecisionBody(BaseModel):
    model_config=ConfigDict(extra='forbid')
    candidate_id:UUID
    other_id:UUID
    decision:str=Field(pattern='^(duplicate|keep-both)$')


class DistillTaskBody(TaskBody):
    model_backend: str | None = Field(default=None, pattern="^(local-ollama|authorized-cloud)$")
    document_sha256: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")
    cloud_consent: bool = Field(default=False, strict=True)


def encode_task_event(event):
    return f"id: {event['sequence']}\nevent: {event['event_type']}\ndata: {json.dumps(event, default=str)}\n\n"


def public_task(task):
    keys = {
        "id",
        "workspace_id",
        "book_id",
        "kind",
        "status",
        "attempt",
        "max_attempts",
        "progress",
        "error_code",
        "created_at",
        "updated_at",
        "started_at",
        "finished_at",
        "cancel_requested",
        "coverage",
    }
    return {**{key: value for key, value in task.items() if key in keys},
            "model_backend": task.get("payload", {}).get("model_backend")}


class CreateCardBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision_id: UUID


class EditCardBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=10000)


class MarkdownImportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book_id: UUID
    title: str = Field(min_length=1, max_length=300)
    markdown: str = Field(min_length=1, max_length=10000)
    preview_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class EvidenceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chunk_id: UUID
    quote: str = Field(min_length=1, max_length=4000)


class RelationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_card_id: UUID
    kind: str = Field(pattern="^(supports|contradicts|extends|related)$")


class ReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(default="", max_length=2000)


class SuccessorBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    previous_submission_id: UUID


class GovernanceBody(BaseModel):
    expected_version: int | None = Field(default=None, ge=1)
    model_config = ConfigDict(extra="forbid")
    target_id: UUID
    action: str = Field(pattern=r"^(user\.(status|roles|profile)|workspace\.(quota|create|profile|status))$")
    payload: dict


class PasswordResetBody(BaseModel):
    expected_version: int | None = Field(default=None, ge=1)
    model_config = ConfigDict(extra="forbid")
    temporary_password: SecretStr = Field(min_length=8, max_length=128)


class PasswordChangeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: SecretStr = Field(min_length=1, max_length=128)
    new_password: SecretStr = Field(min_length=8, max_length=128)


class ManagedUserCreateBody(PasswordResetBody):
    login_name: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{2,63}$")
    display_name: str = Field(default="", max_length=100)
    roles: list[str] = Field(min_length=1, max_length=5)

    @field_validator("roles")
    @classmethod
    def known_roles(cls, value):
        if len(set(value)) != len(value) or not set(value) <= {"user", "reviewer", "admin", "ops", "auditor"}:
            raise ValueError("invalid roles")
        return value

    @field_validator("display_name")
    @classmethod
    def safe_display_name(cls, value):
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("invalid display name")
        return value.strip()


class DirectManagementBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_id: UUID
    action: str = Field(pattern=r"^(user\.(profile|roles|status)|workspace\.(create|profile|status|member))$")
    expected_version: int = Field(ge=1)
    payload: dict
