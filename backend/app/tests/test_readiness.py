from fastapi.testclient import TestClient

from app.api import health as health_module
from app.db.readiness import DatabaseReadiness
from app.main import create_app


def test_ready_reports_ok_with_migrations(monkeypatch):
    monkeypatch.setattr(
        health_module,
        "check_database_readiness",
        lambda settings: DatabaseReadiness(
            ok=True, migrations=["001_init_schema.sql", "002_seed_defaults.sql"]
        ),
    )

    response = TestClient(create_app()).get("/api/v1/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["latest_migration"] == "002_seed_defaults.sql"


def test_ready_returns_503_when_database_unavailable(monkeypatch):
    monkeypatch.setattr(
        health_module,
        "check_database_readiness",
        lambda settings: DatabaseReadiness(ok=False, migrations=[], detail="OperationalError"),
    )

    response = TestClient(create_app()).get("/api/v1/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["database"] == "error"
    assert body["detail"] == "OperationalError"


def test_health_stays_liveness_only():
    response = TestClient(create_app()).get("/api/v1/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
