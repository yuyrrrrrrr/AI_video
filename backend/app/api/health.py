from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.db.readiness import check_database_readiness

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    """存活探针（liveness）：只表示进程存活，不检查依赖。"""
    settings = get_settings()
    return {
        "status": "ok",
        "app": settings.app_name,
        "environment": settings.environment,
    }


@router.get("/ready")
def ready() -> JSONResponse:
    """就绪探针（readiness）：检查 PostgreSQL 连通性与迁移是否已应用。"""
    readiness = check_database_readiness(get_settings())
    payload: dict[str, Any] = {
        "status": "ok" if readiness.ok else "not_ready",
        "database": "ok" if readiness.ok else "error",
        "migrations": readiness.migrations,
        "latest_migration": readiness.migrations[-1] if readiness.migrations else None,
    }
    if not readiness.ok:
        payload["detail"] = readiness.detail or "not_ready"
        return JSONResponse(status_code=503, content=payload)
    return JSONResponse(status_code=200, content=payload)
