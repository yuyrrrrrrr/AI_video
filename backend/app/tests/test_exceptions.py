from fastapi.testclient import TestClient

from app.core.exceptions import AppError
from app.main import create_app


def _client_with_test_routes() -> TestClient:
    app = create_app()

    @app.get("/test/app-error")
    def raise_app_error():
        raise AppError(
            code="project_not_found",
            message="项目不存在",
            status_code=404,
            details={"id": "1"},
        )

    @app.get("/test/unexpected")
    def raise_unexpected():
        raise RuntimeError("boom")

    return TestClient(app, raise_server_exceptions=False)


def test_app_error_uses_unified_error_envelope():
    response = _client_with_test_routes().get("/test/app-error")

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "project_not_found"
    assert error["message"] == "项目不存在"
    assert error["details"] == {"id": "1"}
    assert error["request_id"] == response.headers["X-Request-ID"]


def test_unexpected_error_is_masked_as_internal_error():
    response = _client_with_test_routes().get("/test/unexpected")

    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == "internal_error"
    assert error["message"] == "服务器内部错误"
    assert "boom" not in response.text
