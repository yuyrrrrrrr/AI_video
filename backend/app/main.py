from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.health import router as health_router
from app.api.clips import router as clips_router
from app.api.distribution import router as distribution_router
from app.api.drafts import router as drafts_router
from app.api.export_batches import router as export_batches_router
from app.api.exports import router as exports_router
from app.api.llm import router as llm_router
from app.api.projects import router as projects_router
from app.api.scripts import router as scripts_router
from app.api.topics import router as topics_router
from app.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(title=settings.app_name, version="0.1.0")

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["*"],
        )

    # 最外层：捕获未处理异常、注入 X-Request-ID 与访问日志
    app.add_middleware(RequestContextMiddleware)

    register_exception_handlers(app)
    app.include_router(health_router, prefix=settings.api_prefix)
    app.include_router(projects_router, prefix=settings.api_prefix)
    app.include_router(clips_router, prefix=settings.api_prefix)
    app.include_router(llm_router, prefix=settings.api_prefix)
    app.include_router(drafts_router, prefix=settings.api_prefix)
    app.include_router(scripts_router, prefix=settings.api_prefix)
    app.include_router(exports_router, prefix=settings.api_prefix)
    app.include_router(export_batches_router, prefix=settings.api_prefix)
    app.include_router(topics_router, prefix=settings.api_prefix)
    app.include_router(distribution_router, prefix=settings.api_prefix)
    return app


app = create_app()
