from fastapi.testclient import TestClient

from fairtriage_api.main import create_app


def test_health_returns_ok() -> None:
    client = TestClient(create_app(), base_url="http://127.0.0.1")
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_openapi_lists_health() -> None:
    client = TestClient(create_app(), base_url="http://127.0.0.1")
    schema = client.get("/openapi.json").json()
    assert "/health" in schema["paths"]
    assert "get" in schema["paths"]["/health"]
