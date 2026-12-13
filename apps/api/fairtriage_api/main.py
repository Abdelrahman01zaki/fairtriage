"""The FairTriage API: a thin web layer over the core package."""

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from fairtriage_api.coordinator import SHUTDOWN_TIMEOUT_SECONDS, Coordinator
from fairtriage_api.errors import (
    ApiError,
    ApiErrorCode,
    api_error_handler,
    error_response,
    http_exception_handler,
    request_validation_error_handler,
)
from fairtriage_api.evidence import _EvidenceRegistration, create_evidence_router
from fairtriage_api.repository import ExperimentRepository
from fairtriage_api.settings import ApiSettings
from fairtriage_api.storage import initialize_database

_ALLOWED_HOSTS = ("127.0.0.1", "localhost")


class LocalHostPolicyMiddleware:
    """Reject non-local or malformed HTTP Host authorities with a safe envelope.

    This checks the request Host header only. It does not bind the listening
    socket; deployment must explicitly bind the server to 127.0.0.1.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not self._host_is_allowed(scope):
            response = error_response(ApiErrorCode.INVALID_HOST)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)

    @staticmethod
    def _host_is_allowed(scope: Scope) -> bool:
        headers = scope.get("headers", [])
        host_values = [value for name, value in headers if name.lower() == b"host"]
        if len(host_values) != 1:
            return False

        try:
            host = host_values[0].decode("ascii")
        except UnicodeDecodeError:
            return False
        if not host or any(
            ord(character) <= 32 or ord(character) >= 127 for character in host
        ):
            return False
        if host.endswith(":"):
            return False

        try:
            authority = urlsplit(f"//{host}")
            hostname = authority.hostname
            port = authority.port
        except ValueError:
            return False

        if (
            authority.netloc != host
            or authority.path
            or authority.query
            or authority.fragment
            or authority.username is not None
            or authority.password is not None
        ):
            return False
        if port is not None and not 1 <= port <= 65535:
            return False
        return hostname is not None and hostname.lower() in _ALLOWED_HOSTS


class HealthResponse(BaseModel):
    status: str


def _lifecycle_configuration_is_complete(config: ApiSettings) -> bool:
    configured = (
        config.database_path is not None,
        config.artifact_root is not None,
        config.application_state_dir is not None,
    )
    if not any(configured):
        return False
    if not all(configured):
        raise RuntimeError(
            "lifecycle requires explicit database, artifact, and "
            "application-state roots"
        )

    assert config.artifact_root is not None
    try:
        artifact_root = config.artifact_root.resolve(strict=True)
    except (OSError, RuntimeError):
        raise RuntimeError("configured artifact root must already exist") from None
    if not artifact_root.is_dir():
        raise RuntimeError("configured artifact root must be a directory")
    return True


@asynccontextmanager
async def _application_lifespan(
    app: FastAPI,
    config: ApiSettings,
) -> AsyncIterator[None]:
    app.state.coordinator = None
    app.state.experiment_repository = None
    if not _lifecycle_configuration_is_complete(config):
        yield
        return

    assert config.application_state_dir is not None
    coordinator = Coordinator(config.application_state_dir)
    app.state.coordinator = coordinator
    try:
        await asyncio.to_thread(coordinator.start)
        await asyncio.to_thread(initialize_database, config)
        app.state.experiment_repository = ExperimentRepository(config)
    except BaseException as startup_error:
        try:
            await asyncio.to_thread(coordinator.stop, SHUTDOWN_TIMEOUT_SECONDS)
        except BaseException as shutdown_error:
            raise RuntimeError(
                "coordinator startup failed and owner-thread shutdown was not "
                f"confirmed: {shutdown_error}"
            ) from startup_error
        raise

    try:
        yield
    finally:
        await asyncio.to_thread(coordinator.stop, SHUTDOWN_TIMEOUT_SECONDS)


def create_app(settings: ApiSettings | None = None) -> FastAPI:
    """Construct the production API with the fixed baseline evidence registry."""
    config = settings or ApiSettings()
    app = FastAPI(
        title=config.title,
        version=config.version,
        lifespan=lambda application: _application_lifespan(application, config),
    )
    # Host validation is additional to, not a substitute for, loopback binding.
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=list(_ALLOWED_HOSTS),
        www_redirect=False,
    )
    # Added outside TrustedHostMiddleware to envelope its expected rejection cases.
    app.add_middleware(LocalHostPolicyMiddleware)
    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(RequestValidationError, request_validation_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.include_router(create_evidence_router(config))

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(status="ok")

    return app


def _create_app_with_evidence_registry(
    settings: ApiSettings | None,
    *,
    evidence_registry: Mapping[str, _EvidenceRegistration],
) -> FastAPI:
    """Private test-only construction hook for an explicitly owned registry."""
    config = settings or ApiSettings()
    app = FastAPI(
        title=config.title,
        version=config.version,
        lifespan=lambda application: _application_lifespan(application, config),
    )
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=list(_ALLOWED_HOSTS),
        www_redirect=False,
    )
    app.add_middleware(LocalHostPolicyMiddleware)
    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(RequestValidationError, request_validation_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)

    app.include_router(create_evidence_router(config, evidence_registry))

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(status="ok")

    return app


app = create_app()
