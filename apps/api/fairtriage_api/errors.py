"""Safe machine-readable API errors and their response models."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException


class ApiErrorCode(StrEnum):
    INVALID_HOST = "invalid_host"
    REQUEST_TOO_LARGE = "request_too_large"
    INVALID_MANIFEST = "invalid_manifest"
    INVALID_REQUEST = "invalid_request"
    ROUTE_NOT_FOUND = "route_not_found"
    UNKNOWN_EXPERIMENT = "unknown_experiment"
    UNKNOWN_ARTIFACT = "unknown_artifact"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    INVALID_TRANSITION = "invalid_transition"
    CAPACITY_REJECTED = "capacity_rejected"
    WORKER_UNAVAILABLE = "worker_unavailable"
    HTTP_ERROR = "http_error"


class ErrorDetail(BaseModel):
    code: ApiErrorCode
    message: str


class ErrorEnvelope(BaseModel):
    error: ErrorDetail


@dataclass(frozen=True, slots=True)
class _ErrorDefinition:
    status_code: int
    message: str


_ERROR_DEFINITIONS: Mapping[ApiErrorCode, _ErrorDefinition] = MappingProxyType(
    {
        ApiErrorCode.INVALID_HOST: _ErrorDefinition(
            400, "The request Host header is not allowed."
        ),
        ApiErrorCode.REQUEST_TOO_LARGE: _ErrorDefinition(
            413, "The request body is too large."
        ),
        ApiErrorCode.INVALID_MANIFEST: _ErrorDefinition(
            422, "The experiment manifest is invalid."
        ),
        ApiErrorCode.INVALID_REQUEST: _ErrorDefinition(422, "The request is invalid."),
        ApiErrorCode.ROUTE_NOT_FOUND: _ErrorDefinition(
            404, "The requested API route was not found."
        ),
        ApiErrorCode.UNKNOWN_EXPERIMENT: _ErrorDefinition(
            404, "The requested experiment was not found."
        ),
        ApiErrorCode.UNKNOWN_ARTIFACT: _ErrorDefinition(
            404, "The requested artifact was not found."
        ),
        ApiErrorCode.METHOD_NOT_ALLOWED: _ErrorDefinition(
            405, "The requested method is not allowed."
        ),
        ApiErrorCode.INVALID_TRANSITION: _ErrorDefinition(
            409, "The requested lifecycle transition is not allowed."
        ),
        ApiErrorCode.CAPACITY_REJECTED: _ErrorDefinition(
            429, "The service cannot accept this request at the moment."
        ),
        ApiErrorCode.WORKER_UNAVAILABLE: _ErrorDefinition(
            503, "The experiment worker is unavailable."
        ),
        ApiErrorCode.HTTP_ERROR: _ErrorDefinition(
            500, "The request could not be completed."
        ),
    }
)

_ALLOW_METHOD_TOKEN = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+\Z")
_RETRY_AFTER_SECONDS = re.compile(r"[0-9]{1,10}\Z")
_MAX_RETRY_AFTER_SECONDS = 2_147_483_647


def _exception_header(headers: Mapping[str, str], name: str) -> str | None:
    values = [value for key, value in headers.items() if key.lower() == name]
    return values[0] if len(values) == 1 else None


def _safe_exception_headers(error: StarletteHTTPException) -> dict[str, str]:
    """Allow validated Allow for 405 and bounded Retry-After for 429/503 only.

    Other exception headers, including authentication challenges, are omitted.
    Retry-After HTTP-date values are also omitted; only delta-seconds are kept.
    """
    raw_headers = error.headers or {}
    safe_headers: dict[str, str] = {}

    # RFC 9110 requires Allow on 405; accept only a list of HTTP method tokens.
    if error.status_code == 405:
        allow = _exception_header(raw_headers, "allow")
        if allow is not None:
            methods = [method.strip(" " + chr(9)) for method in allow.split(",")]
            if methods and all(_ALLOW_METHOD_TOKEN.fullmatch(m) for m in methods):
                safe_headers["Allow"] = ", ".join(dict.fromkeys(methods))

    # Retry-After is useful for capacity/worker responses; retain bounded delta
    # seconds only. HTTP-date values are omitted because no date parser is used.
    if error.status_code in {429, 503}:
        retry_after = _exception_header(raw_headers, "retry-after")
        if retry_after is not None and _RETRY_AFTER_SECONDS.fullmatch(retry_after):
            if int(retry_after) <= _MAX_RETRY_AFTER_SECONDS:
                safe_headers["Retry-After"] = retry_after

    return safe_headers


class ApiError(Exception):
    """An expected API error represented only by a reviewed code and safe text."""

    def __init__(self, code: ApiErrorCode) -> None:
        if not isinstance(code, ApiErrorCode):
            raise TypeError("code must be an ApiErrorCode")
        self.code = code
        super().__init__(code.value)


def _error_content(code: ApiErrorCode) -> dict[str, object]:
    definition = _ERROR_DEFINITIONS[code]
    envelope = ErrorEnvelope(error=ErrorDetail(code=code, message=definition.message))
    return envelope.model_dump(mode="json")


def error_response(
    code: ApiErrorCode, *, status_code: int | None = None
) -> JSONResponse:
    """Build the documented envelope without serializing exception details."""
    definition = _ERROR_DEFINITIONS[code]
    response_status = definition.status_code if status_code is None else status_code
    return JSONResponse(
        status_code=response_status,
        content=_error_content(code),
    )


async def api_error_handler(_request: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, ApiError):
        raise TypeError("api_error_handler requires an ApiError")
    return error_response(error.code)


async def request_validation_error_handler(
    _request: Request, error: Exception
) -> JSONResponse:
    """Keep FastAPI's 422 status while omitting input values and internals."""
    if not isinstance(error, RequestValidationError):
        raise TypeError("request_validation_error_handler requires a validation error")
    return error_response(ApiErrorCode.INVALID_REQUEST)


_HTTP_EXCEPTION_CODES: Mapping[int, ApiErrorCode] = MappingProxyType(
    {
        404: ApiErrorCode.ROUTE_NOT_FOUND,
        405: ApiErrorCode.METHOD_NOT_ALLOWED,
        409: ApiErrorCode.INVALID_TRANSITION,
        413: ApiErrorCode.REQUEST_TOO_LARGE,
        422: ApiErrorCode.INVALID_REQUEST,
        429: ApiErrorCode.CAPACITY_REJECTED,
        503: ApiErrorCode.WORKER_UNAVAILABLE,
    }
)


async def http_exception_handler(_request: Request, error: Exception) -> JSONResponse:
    """Preserve framework HTTP statuses without exposing ``detail`` values."""
    if not isinstance(error, StarletteHTTPException):
        raise TypeError("http_exception_handler requires an HTTP exception")
    code = _HTTP_EXCEPTION_CODES.get(error.status_code, ApiErrorCode.HTTP_ERROR)
    return JSONResponse(
        status_code=error.status_code,
        content=_error_content(code),
        headers=_safe_exception_headers(error) or None,
    )
