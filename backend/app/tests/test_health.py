from fastapi.testclient import TestClient

from app.main import create_app


def test_health_endpoint_reports_ok():
    client = TestClient(create_app())
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app"] == "AI-Videos"
    assert "environment" in body


def test_response_carries_request_id_header():
    client = TestClient(create_app())
    response = client.get("/api/v1/health", headers={"X-Request-ID": "req-123"})

    assert response.headers["X-Request-ID"] == "req-123"


def test_generated_request_id_when_header_absent():
    client = TestClient(create_app())
    response = client.get("/api/v1/health")

    assert response.headers.get("X-Request-ID")
