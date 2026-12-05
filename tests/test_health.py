"""Smoke tests for Phase 1 liveness, OpenAPI, and error handling."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.errors import LeaveFlowError
from app.main import app, create_app


def test_health_live_succeeds_without_database_env(monkeypatch) -> None:
    """Liveness must return 200 without database configuration or connectivity."""
    for env_var in (
        "DATABASE_URL",
        "MIGRATION_DATABASE_URL",
        "TEST_DATABASE_URL",
        "TEST_MIGRATION_DATABASE_URL",
    ):
        monkeypatch.delenv(env_var, raising=False)

    with TestClient(app) as client:
        response = client.get("/health/live")
        ready_response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "live"}
    assert ready_response.status_code == 503
    assert ready_response.json()["code"] == "DATABASE_NOT_CONFIGURED"


def test_docs_and_openapi_are_served() -> None:
    """Swagger UI and OpenAPI schema should load cleanly."""
    with TestClient(app) as client:
        docs_response = client.get("/docs")
        openapi_response = client.get("/openapi.json")

    assert docs_response.status_code == 200
    assert "Swagger UI" in docs_response.text
    assert openapi_response.status_code == 200
    schema = openapi_response.json()
    assert schema["info"]["title"] == "LeaveFlow API"
    assert "/health/live" in schema["paths"]


def test_leaveflow_error_handler_returns_structured_payload() -> None:
    """Custom LeaveFlowError instances serialize to the standard error shape."""
    test_app = create_app()

    @test_app.get("/_test-error", include_in_schema=False)
    def raise_test_error() -> None:
        raise LeaveFlowError(409, "EXAMPLE_CONFLICT", "Example conflict message")

    with TestClient(test_app) as client:
        response = client.get("/_test-error")

    assert response.status_code == 409
    assert response.json() == {
        "code": "EXAMPLE_CONFLICT",
        "message": "Example conflict message",
    }


def test_same_origin_static_serving_preserves_api_and_health_routes(
    tmp_path: Path,
) -> None:
    """When static_dir is set, API/health/docs match before SPA fallback."""
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "app.js").write_text("console.log('ok');", encoding="utf-8")
    (tmp_path / "index.html").write_text("<html><body>SPA</body></html>", encoding="utf-8")

    static_app = create_app(static_dir=tmp_path)
    with TestClient(static_app) as client:
        assert client.get("/").text == "<html><body>SPA</body></html>"
        assert client.get("/team-approvals").text == "<html><body>SPA</body></html>"
        assert client.get("/assets/app.js").status_code == 200
        assert client.get("/health/live").json() == {"status": "live"}
        assert client.get("/docs").status_code == 200
        assert client.get("/openapi.json").status_code == 200
        assert client.get("/v1/nonexistent").status_code == 404
