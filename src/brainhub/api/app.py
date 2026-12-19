"""Default health-only API; PostgreSQL platform enabled only by an explicit factory."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

from brainhub import __version__
from brainhub.api.errors import error_response, request_id
from brainhub.platform.errors import PlatformError


def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__, "stage": "scaffold"}


def create_app(*, platform_service=None) -> FastAPI:
    application = FastAPI(
        title="BrainHub V3 API",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @application.middleware("http")
    async def request_boundary(request: Request, call_next):
        rid = request_id(request)
        if request.url.path.startswith("/api/v1/"):
            # JSON commands are small; local binary upload is separately capped.
            max_body = 32 * 1024 * 1024 if request.url.path.endswith("/content") else 16384
            if "/cards" in request.url.path or "/imports" in request.url.path:
                max_body = 64 * 1024
            if "/imports/zip/" in request.url.path:
                max_body = 2 * 1024 * 1024
            if request.url.path.endswith("/structure") and "/books/" in request.url.path:
                # A whole versioned directory can contain up to 2000 bounded nodes.
                max_body = 2 * 1024 * 1024
            chunks = []
            size = 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > max_body:
                    return error_response(request, 413, "BODY_TOO_LARGE", "请求体过大")
                chunks.append(chunk)
            request._body = b"".join(chunks)
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        if request.url.path.startswith("/api/v1/"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @application.exception_handler(PlatformError)
    async def platform_error(request: Request, exc: PlatformError):
        return error_response(request, exc.status, exc.code, exc.message)

    @application.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Do not echo input values (especially login passwords) or Pydantic context.
        return error_response(request, 422, "VALIDATION_ERROR", "请求参数不符合接口要求")

    @application.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return error_response(request, exc.status_code, "HTTP_ERROR", "请求无法处理")

    @application.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception):
        return error_response(request, 500, "INTERNAL_ERROR", "Internal service error")

    application.add_api_route("/health", health, methods=["GET"], operation_id="health")

    @application.get("/api/v1/health", operation_id="apiHealth")
    def api_health() -> dict:
        return {
            "data": {
                "status": "ok",
                "version": __version__,
                "api_version": "v1",
                "stage": "contract",
            }
        }

    if platform_service is not None:
        import psycopg

        from brainhub.api.platform import ErrorResponse, attach_routes

        application.router.responses.update(
            {
                code: {"model": ErrorResponse}
                for code in (400, 401, 403, 404, 409, 413, 422, 428, 429, 500, 503)
            }
        )

        @application.exception_handler(psycopg.Error)
        async def database_error(request: Request, exc: psycopg.Error):
            if exc.sqlstate == "54000":
                return error_response(
                    request, 429, "WORKSPACE_QUOTA_EXCEEDED", "Workspace resource quota exceeded"
                )
            return error_response(request, 503, "SERVICE_UNAVAILABLE", "服务暂不可用")

        @application.exception_handler(OSError)
        @application.exception_handler(RuntimeError)
        async def unsafe_configuration(request: Request, exc: RuntimeError):
            return error_response(request, 503, "SERVICE_UNAVAILABLE", "服务暂不可用")

        attach_routes(application, platform_service)
    return application


def create_platform_app() -> FastAPI:
    from brainhub.platform.service import PlatformService
    from brainhub.platform.settings import PlatformSettings

    return create_app(platform_service=PlatformService(PlatformSettings.from_environment()))


app = create_app()
