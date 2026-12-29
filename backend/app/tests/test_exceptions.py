import json
import logging

from fastapi.testclient import TestClient

from app.core.exceptions import AppError
from app.core.logging import JsonFormatter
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
        raise RuntimeError("boom sk-abcdef1234567890")

    return TestClient(app, raise_server_exceptions=False)


def test_app_error_uses_unified_error_envelope():
    response = _client_with_test_routes().get("/test/app-error")

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "project_not_found"
    assert error["message"] == "项目不存在"
    assert error["details"] == {"id": "1"}
    assert error["request_id"] == response.headers["X-Request-ID"]


def test_unexpected_error_is_masked_and_keeps_request_id():
    response = _client_with_test_routes().get(
        "/test/unexpected", headers={"X-Request-ID": "req-500"}
    )

    assert response.status_code == 500
    assert response.headers["X-Request-ID"] == "req-500"
    error = response.json()["error"]
    assert error["code"] == "internal_error"
    assert error["message"] == "服务器内部错误"
    assert error["request_id"] == "req-500"
    assert "boom" not in response.text
    assert "sk-abcdef1234567890" not in response.text


def test_500_is_logged_with_request_id_and_redacted_secret():
    client = _client_with_test_routes()
    records: list[logging.LogRecord] = []

    class MemoryHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    handler = MemoryHandler()
    logger = logging.getLogger("app.http")
    logger.addHandler(handler)
    try:
        response = client.get("/test/unexpected", headers={"X-Request-ID": "req-log"})
    finally:
        logger.removeHandler(handler)

    assert response.status_code == 500
    assert records, "500 请求应输出 http_request 访问/错误日志"
    rendered = "\n".join(JsonFormatter().format(record) for record in records)
    assert "req-log" in rendered
    assert "sk-abcdef1234567890" not in rendered
    payloads = [json.loads(JsonFormatter().format(record)) for record in records]
    assert any(p.get("event") == "http_request" and p.get("status_code") == 500 for p in payloads)
