"""Internal-only FastAPI entrypoint for VELQORA Key Broker (Trust Zone 4)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import redis.asyncio as aioredis
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.anomaly import (
    AlertSink,
    CompositeAlertSink,
    DecryptRateMonitor,
    LoggingAlertSink,
    RedisSlidingWindowCounter,
    WebhookAlertSink,
)
from app.core.config import BrokerSettings, settings
from app.core.kill_switch import (
    InMemoryKillSwitchStore,
    KillSwitchStore,
    RedisKillSwitchStore,
)
from app.core.kms import KmsProvider, build_kms_provider
from app.core.logging import RequestLoggingMiddleware, configure_logging, redact_string
from app.core.security import disable_core_dumps
from app.core.service_auth import RedisReplayStore, ReplayStore
from app.db.repository import BrokerVaultService, PostgresVaultRepository, VaultRepository
from app.routes.internal_keys import router as internal_keys_router

logger = logging.getLogger("velqora.key_broker")


def create_app(
    *,
    cfg: BrokerSettings | None = None,
    repo: VaultRepository | None = None,
    kms: KmsProvider | None = None,
    replay_store: ReplayStore | None = None,
    rate_monitor: DecryptRateMonitor | None = None,
    kill_switch_store: KillSwitchStore | None = None,
) -> FastAPI:
    """Build the isolated Key Broker FastAPI app with optional test dependency overrides."""
    active_cfg = cfg or settings
    configure_logging(active_cfg.log_level)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        core_disabled = disable_core_dumps()
        application.state.core_dumps_disabled = core_disabled
        application.state.cfg = active_cfg
        application.state.service_auth_public_key = active_cfg.service_auth_public_key

        owned_redis: aioredis.Redis | None = None
        owned_repo: PostgresVaultRepository | None = None

        active_repo = repo
        if active_repo is None:
            owned_repo = PostgresVaultRepository(active_cfg.broker_database_url)
            active_repo = owned_repo

        active_kms = kms or build_kms_provider(active_cfg)

        active_replay = replay_store
        active_monitor = rate_monitor
        active_kill_switch = kill_switch_store
        if active_replay is None or active_monitor is None:
            owned_redis = aioredis.from_url(active_cfg.redis_url, decode_responses=True)
            if active_replay is None:
                active_replay = RedisReplayStore(owned_redis)
            if active_monitor is None:
                sinks: list[AlertSink] = [LoggingAlertSink()]
                if active_cfg.alert_webhook_url:
                    sinks.append(WebhookAlertSink(active_cfg.alert_webhook_url))
                active_monitor = DecryptRateMonitor(
                    counter=RedisSlidingWindowCounter(owned_redis),
                    alert_sink=CompositeAlertSink(sinks),
                    window_seconds=active_cfg.decrypt_rate_window_seconds,
                    user_threshold=active_cfg.decrypt_rate_user_threshold,
                    global_threshold=active_cfg.decrypt_rate_global_threshold,
                )
            if active_kill_switch is None:
                active_kill_switch = RedisKillSwitchStore(owned_redis)
        if active_kill_switch is None:
            active_kill_switch = InMemoryKillSwitchStore()

        application.state.replay_store = active_replay
        application.state.rate_monitor = active_monitor
        application.state.kill_switch_store = active_kill_switch
        application.state.vault_service = BrokerVaultService(
            repo=active_repo,
            kms=active_kms,
            key_ref_resolver=active_cfg.get_key_ref,
            rate_monitor=active_monitor,
            kill_switch_getter=lambda: active_cfg.key_broker_kill_switch,
            kill_switch_store=active_kill_switch,
        )
        try:
            yield
        finally:
            if owned_redis is not None:
                await owned_redis.aclose()
            if owned_repo is not None:
                await owned_repo.close()

    application = FastAPI(
        title="VELQORA Isolated Key Broker",
        version=active_cfg.app_version,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    application.add_middleware(RequestLoggingMiddleware)

    @application.exception_handler(HTTPException)
    async def _http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
        del request
        if exc.status_code == 401:
            return JSONResponse(
                status_code=401,
                content={"error": {"code": "UNAUTHORIZED", "message": "Unauthorized"}},
            )
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": "HTTP_ERROR", "message": redact_string(str(exc.detail))}},
        )

    @application.exception_handler(RequestValidationError)
    async def _validation_exception_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        del request
        # Never echo raw input values in 422 payloads (prevents plaintext secret reflection)
        safe_fields = [".".join(str(part) for part in err.get("loc", ())) for err in exc.errors()]
        logger.warning("Validation error on fields=%s", safe_fields)
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Invalid request payload",
                    "fields": safe_fields,
                }
            },
        )

    @application.exception_handler(Exception)
    async def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        del request
        # RedactingJsonFormatter scrubs any accidental secret pattern inside exception strings
        logger.exception("Unhandled Key Broker internal error: %s", exc.__class__.__name__)
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "INTERNAL_ERROR", "message": "Internal Key Broker error"}},
        )

    @application.get("/internal/health")
    async def internal_health(request: Request) -> dict[str, object]:
        """Internal-only liveness check reporting kill-switch and memory hardening state."""
        return {
            "status": "halted_kill_switch" if active_cfg.key_broker_kill_switch else "ok",
            "service": active_cfg.app_name,
            "version": active_cfg.app_version,
            "trust_zone": "zone_4_isolated_key_broker",
            "kill_switch_active": active_cfg.key_broker_kill_switch,
            "core_dumps_disabled": bool(getattr(request.app.state, "core_dumps_disabled", False)),
        }

    application.include_router(internal_keys_router)
    return application


app = create_app()
