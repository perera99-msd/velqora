"""FastAPI entrypoint for VELQORA Core Gateway (Trust Zone 3)."""

from __future__ import annotations

from fastapi import FastAPI

from app.core.config import settings
from app.core.logging import configure_logging
from app.routes.health import router as health_router

configure_logging(settings.log_level)

app = FastAPI(
    title="VELQORA Gateway API",
    version=settings.app_version,
    docs_url="/docs" if settings.app_env == "local" else None,
    redoc_url=None,
)

app.include_router(health_router)
