"""Focused tests for the local API foundation."""

import asyncio
import json
from pathlib import Path
from typing import cast

import pytest
from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Scope

from fairtriage_api import main as api_main
from fairtriage_api.errors import (
    ApiError,
    ApiErrorCode,
    api_error_handler,
    http_exception_handler,
    request_validation_error_handler,
)
from fairtriage_api.main import LocalHostPolicyMiddleware, create_app
from fairtriage_api.repository import ExperimentRepository
from fairtriage_api.settings import ApiSettings


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [],
        }
    )


@pytest.mark.parametrize(
    ("code", "status_code"),
    [
        (ApiErrorCode.INVALID_HOST, 400),
        (ApiErrorCode.REQUEST_TOO_LARGE, 413),
        (ApiErrorCode.INVALID_MANIFEST, 422),
        (ApiErrorCode.INVALID_REQUEST, 422),
        (ApiErrorCode.ROUTE_NOT_FOUND, 404),
        (ApiErrorCode.UNKNOWN_EXPERIMENT, 404),
        (ApiErrorCode.UNKNOWN_ARTIFACT, 404),
        (ApiErrorCode.METHOD_NOT_ALLOWED, 405),
        (ApiErrorCode.INVALID_TRANSITION, 409),
        (ApiErrorCode.CAPACITY_REJECTED, 429),
        (ApiErrorCode.WORKER_UNAVAILABLE, 503),
    ],
)
def test_api_error_handler_uses_documented_envelope(
    code: ApiErrorCode, status_code: int
) -> None:
    response = asyncio.run(api_error_handler(_request(), ApiError(code)))

    assert response.status_code == status_code
    payload = json.loads(bytes(response.body))
    assert set(payload) == {"error"}
    assert set(payload["error"]) == {"code", "message"}
    assert payload["error"]["code"] == code.value
    assert isinstance(payload["error"]["message"], str)
    assert payload["error"]["message"]


def test_validation_errors_use_safe_envelope_without_input_values() -> None:
    filesystem_path = r"C:\private\scenario.json"
    environment_secret = "test-only-secret-value"
    error = RequestValidationError(
        [
            {
                "type": "value_error",
                "loc": ("body", "output"),
                "msg": "Invalid value",
                "input": f"{filesystem_path}:{environment_secret}",
            }
        ]
    )

    response = asyncio.run(request_validation_error_handler(_request(), error))
    body = bytes(response.body).decode("utf-8")

    assert response.status_code == 422
    assert json.loads(body) == {
        "error": {
            "code": "invalid_request",
            "message": "The request is invalid.",
        }
    }
    assert filesystem_path not in body
    assert environment_secret not in body


def test_http_exceptions_preserve_status_without_exposing_detail_or_headers() -> None:
    internal_detail = r"C:\private\internal-error.txt"
    error = StarletteHTTPException(
        status_code=418,
        detail=internal_detail,
        headers={"X-Internal-Path": internal_detail},
    )

    response = asyncio.run(http_exception_handler(_request(), error))
    body = bytes(response.body).decode("utf-8")

    assert response.status_code == 418
    assert json.loads(body) == {
        "error": {
            "code": "http_error",
            "message": "The request could not be completed.",
        }
    }
    assert internal_detail not in body
    assert "x-internal-path" not in response.headers


@pytest.mark.parametrize(
    ("status_code", "error_code"),
    [(429, "capacity_rejected"), (503, "worker_unavailable")],
)
def test_valid_retry_after_is_preserved_for_capacity_errors_only(
    status_code: int, error_code: str
) -> None:
    error = StarletteHTTPException(
        status_code=status_code,
        detail="internal capacity detail",
        headers={"Retry-After": "120", "X-Internal": "do not forward"},
    )

    response = asyncio.run(http_exception_handler(_request(), error))

    assert response.status_code == status_code
    assert json.loads(bytes(response.body))["error"]["code"] == error_code
    assert response.headers["retry-after"] == "120"
    assert "x-internal" not in response.headers


@pytest.mark.parametrize(
    ("status_code", "error_code"),
    [(429, "capacity_rejected"), (503, "worker_unavailable")],
)
def test_retry_after_accepts_maximum_delta_seconds(
    status_code: int, error_code: str
) -> None:
    retry_after = "2147483647"
    error = StarletteHTTPException(
        status_code=status_code,
        detail="internal capacity detail",
        headers={"Retry-After": retry_after},
    )

    response = asyncio.run(http_exception_handler(_request(), error))

    assert response.status_code == status_code
    assert json.loads(bytes(response.body))["error"]["code"] == error_code
    assert response.headers["retry-after"] == retry_after


@pytest.mark.parametrize(
    "retry_after",
    [
        "-1",
        "1" + chr(13) + chr(10) + "X-Injected: yes",
        "2147483648",
        "Wed, 21 Oct 2015 07:28:00 GMT",
    ],
)
def test_unsafe_or_unsupported_retry_after_is_omitted(retry_after: str) -> None:
    error = StarletteHTTPException(
        status_code=503,
        detail="internal worker detail",
        headers={"Retry-After": retry_after},
    )

    response = asyncio.run(http_exception_handler(_request(), error))

    assert response.status_code == 503
    assert json.loads(bytes(response.body))["error"]["code"] == "worker_unavailable"
    assert "retry-after" not in response.headers


def test_unapproved_or_malformed_allow_headers_are_not_forwarded() -> None:
    error = StarletteHTTPException(
        status_code=405,
        detail="private detail",
        headers={
            "Allow": "GET" + chr(13) + chr(10) + "X-Injected: yes",
            "X-Private": "private-value",
        },
    )

    response = asyncio.run(http_exception_handler(_request(), error))

    assert response.status_code == 405
    assert json.loads(bytes(response.body))["error"]["code"] == "method_not_allowed"
    assert "allow" not in response.headers
    assert "x-private" not in response.headers


def test_settings_are_typed_and_app_instances_are_independent() -> None:
    first = create_app(ApiSettings(title="Research API", version="1.2.3"))
    second = create_app(ApiSettings(title="Local API", version="2.0.0"))

    assert first.title == "Research API"
    assert first.version == "1.2.3"
    assert second.title == "Local API"
    assert second.version == "2.0.0"
    assert first is not second
    assert ApiError in first.exception_handlers
    assert RequestValidationError in first.exception_handlers
    assert StarletteHTTPException in first.exception_handlers


def test_settings_reject_empty_metadata() -> None:
    with pytest.raises(ValueError, match="title"):
        ApiSettings(title=" ")
    with pytest.raises(ValueError, match="version"):
        ApiSettings(version="")


def test_configured_lifecycle_initializes_storage_without_enabling_admission(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state_directory = tmp_path / "state"
    artifact_root = tmp_path / "artifacts"
    state_directory.mkdir()
    artifact_root.mkdir()
    database_path = tmp_path / "fairtriage.sqlite3"
    settings = ApiSettings(
        database_path=database_path,
        artifact_root=artifact_root,
        application_state_dir=state_directory,
    )

    class StubCoordinator:
        admission_enabled = False

        def __init__(self, _state_directory: Path) -> None:
            self.started = False
            self.stopped = False

        def start(self) -> None:
            self.started = True

        def stop(self, _timeout: float) -> None:
            self.stopped = True

    monkeypatch.setattr(api_main, "Coordinator", StubCoordinator)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1"):
        assert isinstance(app.state.experiment_repository, ExperimentRepository)
        assert app.state.coordinator.admission_enabled is False
        assert database_path.is_file()

    assert app.state.coordinator.started is True
    assert app.state.coordinator.stopped is True


def test_partial_lifecycle_configuration_fails_closed(tmp_path: Path) -> None:
    app = create_app(ApiSettings(database_path=tmp_path / "fairtriage.sqlite3"))

    with pytest.raises(RuntimeError, match="requires explicit"):
        with TestClient(app, base_url="http://127.0.0.1"):
            pass


def test_health_is_backward_compatible_and_does_not_expose_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sentinel = "test-environment-secret"
    monkeypatch.setenv("FAIRTRIAGE_TEST_SECRET", sentinel)
    client = TestClient(create_app(), base_url="http://127.0.0.1")

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert sentinel not in response.text
    assert "C:\\" not in response.text


def test_openapi_contains_health_and_fixed_evidence_routes_only() -> None:
    client = TestClient(create_app(), base_url="http://127.0.0.1")

    response = client.get("/openapi.json")
    schema = response.json()

    assert response.status_code == 200
    assert schema["info"]["title"] == "FairTriage API"
    assert set(schema["paths"]) == {"/health", "/evidence/{evidence_id}"}
    assert set(schema["paths"]["/health"]) == {"get"}
    assert set(schema["paths"]["/evidence/{evidence_id}"]) == {"get"}


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "LOCALHOST",
        "LocalHost:8000",
        "localhost:65535",
        "127.0.0.1",
        "127.0.0.1:8000",
    ],
)
def test_host_policy_accepts_local_names_and_valid_ports(host: str) -> None:
    client = TestClient(create_app(), base_url="http://127.0.0.1")

    response = client.get("/health", headers={"host": host})

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize(
    "host",
    [
        "",
        "untrusted.example",
        "localhost.example",
        "localhost:",
        "localhost:bad-port",
        "localhost:0",
        "localhost:99999",
        "localhost/path",
        "[::1]",
        "[::1]:8000",
        "::1",
    ],
)
def test_host_policy_rejects_missing_malformed_external_and_ipv6_hosts(
    host: str,
) -> None:
    client = TestClient(create_app(), base_url="http://127.0.0.1")

    response = client.get("/health", headers={"host": host})

    assert response.status_code == 400
    assert response.json() == {
        "error": {
            "code": "invalid_host",
            "message": "The request Host header is not allowed.",
        }
    }


def test_missing_host_header_is_rejected() -> None:
    scope = cast(Scope, {"type": "http", "headers": []})

    assert not LocalHostPolicyMiddleware._host_is_allowed(scope)


def test_forwarded_host_does_not_override_host_validation() -> None:
    client = TestClient(create_app(), base_url="http://untrusted.example")

    response = client.get("/health", headers={"x-forwarded-host": "localhost"})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_host"


def test_unmatched_routes_and_methods_use_safe_error_envelopes() -> None:
    client = TestClient(create_app(), base_url="http://127.0.0.1")

    missing = client.get("/not-a-route")
    method = client.post("/health")

    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "route_not_found"
    assert method.status_code == 405
    assert method.json()["error"]["code"] == "method_not_allowed"
    assert method.headers["allow"] == "GET"


def test_cors_is_not_enabled() -> None:
    client = TestClient(create_app(), base_url="http://127.0.0.1")

    response = client.get("/health", headers={"Origin": "https://example.invalid"})

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers
