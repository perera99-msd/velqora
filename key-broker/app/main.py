"""Internal-only FastAPI entrypoint for VELQORA Key Broker (Trust Zone 4)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import settings
from app.core.security import disable_core_dumps

_CORE_DUMPS_DISABLED = False


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Harden process memory on startup prior to handling any requests."""
    del application
    global _CORE_DUMPS_DISABLED
    _CORE_DUMPS_DISABLED = disable_core_dumps()
    yield


app = FastAPI(
    title="VELQORA Isolated Key Broker",
    version=settings.app_version,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


@app.get("/internal/health")
async def internal_health() -> dict[str, object]:
    """Internal-only liveness check reporting kill-switch and memory hardening state."""
    return {
        "status": "halted_kill_switch" if settings.key_broker_kill_switch else "ok",
        "service": settings.app_name,
        "version": settings.app_version,
        "trust_zone": "zone_4_isolated_key_broker",
        "kill_switch_active": settings.key_broker_kill_switch,
        "core_dumps_disabled": _CORE_DUMPS_DISABLED,
    }
