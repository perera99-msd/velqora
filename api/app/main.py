"""FastAPI entrypoint for VELQORA Core Gateway (Trust Zone 3)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import redis.asyncio as aioredis
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .auth.virtual_keys import (
    InMemoryVirtualKeyRateLimiter,
    RedisVirtualKeyRateLimiter,
    VirtualKeyRateLimiter,
)
from .core.broker_client import BrokerClient
from .core.config import GatewaySettings, settings
from .core.email import ConsoleEmailProvider, EmailProvider, MailpitEmailProvider
from .core.kill_switch import (
    InMemoryKillSwitchStore,
    KillSwitchStore,
    RedisKillSwitchStore,
)
from .core.logging import RequestLoggingMiddleware, configure_logging, redact_string
from .core.middleware import SecurityHeadersAndCsrfMiddleware
from .core.passwords import PasswordService
from .core.provider_tester import HttpProviderTester, ProviderTester
from .core.rate_limit import AuthRateLimiter, InMemoryAuthRateLimiter, RedisAuthRateLimiter
from .core.turnstile import CloudflareTurnstileVerifier, MockTurnstileVerifier, TurnstileVerifier
from .core.webauthn_service import (
    ChallengeStore,
    RedisChallengeStore,
    WebAuthnService,
)
from .db.auth_repository import AuthRepository, InMemoryAuthRepository, PostgresAuthRepository
from .db.chat_repository import ChatRepository, InMemoryChatRepository, PostgresChatRepository
from .db.media_repository import InMemoryMediaRepository, MediaRepository, PostgresMediaRepository
from .db.rag_repository import InMemoryRagRepository, PostgresRagRepository, RagRepository
from .db.virtual_keys_repository import (
    InMemoryVirtualKeysRepository,
    PostgresVirtualKeysRepository,
    VirtualKeysRepository,
)
from .gateway.council import CouncilExecutor
from .gateway.egress import EgressGuard
from .gateway.executor import ChatGatewayExecutor
from .gateway.multimodal import MultimodalStudioExecutor
from .gateway.registry import get_provider_catalog_map
from .gateway.router import (
    AutoRouter,
    InMemoryProviderHealthTracker,
    ProviderHealthTracker,
    RedisProviderHealthTracker,
)
from .rag.embeddings import EmbeddingAndRerankExecutor
from .routes.account_privacy import router as account_privacy_router
from .routes.admin import router as admin_router
from .routes.agents_council import router as agents_council_router
from .routes.agents_data import router as agents_data_router
from .routes.agents_research import router as agents_research_router
from .routes.auth import router as auth_router
from .routes.chat import router as chat_router
from .routes.conversations import router as conversations_router
from .routes.health import router as health_router
from .routes.keys import router as keys_router
from .routes.media import router as media_router
from .routes.models import router as models_router
from .routes.status import router as status_router
from .routes.studios_image import router as studios_image_router
from .routes.studios_video import router as studios_video_router
from .routes.studios_voice import router as studios_voice_router
from .routes.virtual_keys import router as virtual_keys_router
from .routes.well_known import router as well_known_router
from .sandbox.runner import SandboxRunner
from .storage.r2_client import Boto3R2StorageClient, InMemoryR2StorageClient, R2StorageClient
from .telemetry import AlertDispatcher
from .workers.canary import ProviderCanaryRunner
from .workers.clamav_scanner import InMemoryScanQueue, RedisScanQueue, ScanQueue
from .workers.video_worker import InMemoryVideoJobStore, RedisVideoJobStore, VideoJobStore

logger = logging.getLogger("velqora.api")


def create_app(
    *,
    cfg: GatewaySettings | None = None,
    auth_repo: AuthRepository | None = None,
    chat_repo: ChatRepository | None = None,
    media_repo: MediaRepository | None = None,
    rag_repo: RagRepository | None = None,
    virtual_keys_repo: VirtualKeysRepository | None = None,
    virtual_key_rate_limiter: VirtualKeyRateLimiter | None = None,
    kill_switch_store: KillSwitchStore | None = None,
    r2_storage: R2StorageClient | None = None,
    scan_queue: ScanQueue | None = None,
    video_job_store: VideoJobStore | None = None,
    turnstile: TurnstileVerifier | None = None,
    rate_limiter: AuthRateLimiter | None = None,
    email_provider: EmailProvider | None = None,
    broker_client: BrokerClient | None = None,
    challenge_store: ChallengeStore | None = None,
    password_service: PasswordService | None = None,
    provider_tester: ProviderTester | None = None,
    key_test_rate_limiter: AuthRateLimiter | None = None,
    chat_rate_limiter: AuthRateLimiter | None = None,
    health_tracker: ProviderHealthTracker | None = None,
    provider_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Construct Zone 3 Core Gateway app with optional test dependency overrides."""
    active_cfg = cfg or settings
    configure_logging(active_cfg.log_level)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        owned_redis: aioredis.Redis | None = None
        owned_repo: PostgresAuthRepository | None = None
        owned_chat_repo: PostgresChatRepository | None = None
        owned_media_repo: PostgresMediaRepository | None = None
        owned_rag_repo: PostgresRagRepository | None = None
        owned_vk_repo: PostgresVirtualKeysRepository | None = None

        active_repo = auth_repo
        if active_repo is None:
            owned_repo = PostgresAuthRepository(active_cfg.database_url)
            active_repo = owned_repo

        active_chat_repo = chat_repo
        if active_chat_repo is None:
            if isinstance(active_repo, InMemoryAuthRepository):
                active_chat_repo = InMemoryChatRepository()
            else:
                owned_chat_repo = PostgresChatRepository(active_cfg.database_url)
                active_chat_repo = owned_chat_repo

        active_media_repo = media_repo
        if active_media_repo is None:
            if isinstance(active_repo, InMemoryAuthRepository):
                active_media_repo = InMemoryMediaRepository()
            else:
                owned_media_repo = PostgresMediaRepository(active_cfg.database_url)
                active_media_repo = owned_media_repo

        active_rag_repo = rag_repo
        if active_rag_repo is None:
            if isinstance(active_repo, InMemoryAuthRepository):
                active_rag_repo = InMemoryRagRepository()
            else:
                owned_rag_repo = PostgresRagRepository(active_cfg.database_url)
                active_rag_repo = owned_rag_repo

        active_vk_repo = virtual_keys_repo
        if active_vk_repo is None:
            if isinstance(active_repo, InMemoryAuthRepository):
                active_vk_repo = InMemoryVirtualKeysRepository()
            else:
                owned_vk_repo = PostgresVirtualKeysRepository(active_cfg.database_url)
                active_vk_repo = owned_vk_repo

        active_r2 = r2_storage
        if active_r2 is None:
            if active_cfg.r2_mode == "s3" and active_cfg.r2_endpoint_url:
                active_r2 = Boto3R2StorageClient(
                    endpoint_url=active_cfg.r2_endpoint_url,
                    bucket_name=active_cfg.r2_bucket_name,
                    access_key_id=active_cfg.r2_access_key_id,
                    secret_access_key=active_cfg.r2_secret_access_key,
                )
            else:
                active_r2 = InMemoryR2StorageClient(bucket_name=active_cfg.r2_bucket_name)

        active_scan_queue = scan_queue
        active_video_jobs = video_job_store

        active_limiter = rate_limiter
        active_challenges = challenge_store
        active_key_test_limiter = key_test_rate_limiter
        active_chat_limiter = chat_rate_limiter
        active_vk_limiter = virtual_key_rate_limiter
        active_health_tracker = health_tracker
        if isinstance(active_limiter, InMemoryAuthRateLimiter):
            if active_vk_limiter is None:
                active_vk_limiter = InMemoryVirtualKeyRateLimiter()
            if active_key_test_limiter is None:
                active_key_test_limiter = InMemoryAuthRateLimiter(
                    window_seconds=active_cfg.key_test_rate_limit_window_seconds,
                    ip_max=active_cfg.key_test_rate_limit_ip_max,
                    account_max=active_cfg.key_test_rate_limit_user_max,
                    lockout_threshold=9999,
                    lockout_base_seconds=1,
                )
            if active_chat_limiter is None:
                active_chat_limiter = InMemoryAuthRateLimiter(
                    window_seconds=active_cfg.chat_rate_limit_window_seconds,
                    ip_max=active_cfg.chat_rate_limit_ip_max,
                    account_max=active_cfg.chat_rate_limit_user_max,
                    lockout_threshold=9999,
                    lockout_base_seconds=1,
                )
            if active_health_tracker is None:
                active_health_tracker = InMemoryProviderHealthTracker(
                    default_cooldown_seconds=active_cfg.circuit_breaker_default_cooldown_seconds,
                    failure_threshold=active_cfg.circuit_breaker_failure_threshold,
                    failure_window_seconds=active_cfg.circuit_breaker_failure_window_seconds,
                    circuit_open_seconds=active_cfg.circuit_breaker_open_seconds,
                )
            if active_scan_queue is None:
                active_scan_queue = InMemoryScanQueue()
            if active_video_jobs is None:
                active_video_jobs = InMemoryVideoJobStore()
        if (
            active_limiter is None
            or active_challenges is None
            or active_key_test_limiter is None
            or active_chat_limiter is None
            or active_vk_limiter is None
            or active_health_tracker is None
            or active_scan_queue is None
            or active_video_jobs is None
        ):
            owned_redis = aioredis.from_url(active_cfg.redis_url, decode_responses=True)
            if active_limiter is None:
                active_limiter = RedisAuthRateLimiter(
                    owned_redis,
                    window_seconds=active_cfg.auth_rate_limit_window_seconds,
                    ip_max=active_cfg.auth_rate_limit_ip_max,
                    account_max=active_cfg.auth_rate_limit_account_max,
                    lockout_threshold=active_cfg.auth_lockout_threshold,
                    lockout_base_seconds=active_cfg.auth_lockout_base_seconds,
                )
            if active_challenges is None:
                active_challenges = RedisChallengeStore(owned_redis)
            if active_key_test_limiter is None:
                active_key_test_limiter = RedisAuthRateLimiter(
                    owned_redis,
                    window_seconds=active_cfg.key_test_rate_limit_window_seconds,
                    ip_max=active_cfg.key_test_rate_limit_ip_max,
                    account_max=active_cfg.key_test_rate_limit_user_max,
                    lockout_threshold=9999,
                    lockout_base_seconds=1,
                )
            if active_chat_limiter is None:
                active_chat_limiter = RedisAuthRateLimiter(
                    owned_redis,
                    window_seconds=active_cfg.chat_rate_limit_window_seconds,
                    ip_max=active_cfg.chat_rate_limit_ip_max,
                    account_max=active_cfg.chat_rate_limit_user_max,
                    lockout_threshold=9999,
                    lockout_base_seconds=1,
                )
            if active_health_tracker is None:
                active_health_tracker = RedisProviderHealthTracker(
                    owned_redis,
                    default_cooldown_seconds=active_cfg.circuit_breaker_default_cooldown_seconds,
                    failure_threshold=active_cfg.circuit_breaker_failure_threshold,
                    failure_window_seconds=active_cfg.circuit_breaker_failure_window_seconds,
                    circuit_open_seconds=active_cfg.circuit_breaker_open_seconds,
                )
            if active_scan_queue is None:
                active_scan_queue = RedisScanQueue(owned_redis)
            if active_video_jobs is None:
                active_video_jobs = RedisVideoJobStore(owned_redis)
            if active_vk_limiter is None:
                active_vk_limiter = RedisVirtualKeyRateLimiter(owned_redis)

        active_turnstile = turnstile
        if active_turnstile is None:
            if active_cfg.turnstile_mode == "mock":
                active_turnstile = MockTurnstileVerifier(app_env=active_cfg.app_env)
            else:
                active_turnstile = CloudflareTurnstileVerifier(
                    secret_key=active_cfg.turnstile_secret_key,
                    verify_url=active_cfg.turnstile_verify_url,
                )

        active_email = email_provider
        if active_email is None:
            if active_cfg.email_provider == "mailpit":
                active_email = MailpitEmailProvider(
                    host=active_cfg.mailpit_host,
                    port=active_cfg.mailpit_port,
                    sender=active_cfg.email_from,
                )
            else:
                active_email = ConsoleEmailProvider()

        active_broker = broker_client or BrokerClient(
            base_url=active_cfg.key_broker_url,
            private_key_b64=active_cfg.service_auth_private_key,
        )
        active_provider_tester = provider_tester or HttpProviderTester(
            app_env=active_cfg.app_env,
            mock_provider_url=active_cfg.mock_provider_url,
            registry_dir=active_cfg.registry_dir,
            timeout_seconds=active_cfg.key_test_timeout_seconds,
        )

        provider_catalog = get_provider_catalog_map(active_cfg.registry_dir)
        egress_guard = EgressGuard(
            app_env=active_cfg.app_env,
            registry_dir=active_cfg.registry_dir,
            mock_provider_url=active_cfg.mock_provider_url,
            connect_timeout=active_cfg.egress_connect_timeout_seconds,
            read_timeout=active_cfg.egress_read_timeout_seconds,
            total_timeout=active_cfg.egress_total_timeout_seconds,
        )
        active_kill_switch = kill_switch_store
        if active_kill_switch is None:
            if owned_redis is not None:
                active_kill_switch = RedisKillSwitchStore(owned_redis)
            else:
                active_kill_switch = InMemoryKillSwitchStore()

        auto_router = AutoRouter(
            catalog=provider_catalog,
            health_tracker=active_health_tracker,
            kill_switch_store=active_kill_switch,
        )
        chat_executor = ChatGatewayExecutor(
            cfg=active_cfg,
            catalog=provider_catalog,
            router=auto_router,
            health_tracker=active_health_tracker,
            broker=active_broker,
            egress=egress_guard,
            provider_transport=provider_transport,
            max_attempts=active_cfg.chat_max_failover_attempts,
        )

        multimodal_executor = MultimodalStudioExecutor(
            cfg=active_cfg,
            catalog=provider_catalog,
            health_tracker=active_health_tracker,
            broker=active_broker,
            egress=egress_guard,
            provider_transport=provider_transport,
            max_attempts=max(3, active_cfg.chat_max_failover_attempts),
        )

        rag_embedder = EmbeddingAndRerankExecutor(
            cfg=active_cfg,
            catalog=provider_catalog,
            health_tracker=active_health_tracker,
            broker=active_broker,
            egress=egress_guard,
            provider_transport=provider_transport,
            max_attempts=max(3, active_cfg.chat_max_failover_attempts),
        )
        sandbox_runner = SandboxRunner(
            mode="subprocess" if active_cfg.app_env in {"local", "test"} else "auto",
            timeout_seconds=15.0,
        )
        council_executor = CouncilExecutor(
            cfg=active_cfg,
            catalog=provider_catalog,
            health_tracker=active_health_tracker,
            broker=active_broker,
            egress=egress_guard,
            provider_transport=provider_transport,
        )
        alert_dispatcher = AlertDispatcher(
            webhook_url=active_cfg.ops_alert_webhook_url or None,
            email_provider=active_email,
            alert_email_to=active_cfg.ops_alert_email_to or None,
        )
        canary_runner = ProviderCanaryRunner(
            cfg=active_cfg,
            egress=egress_guard,
            redis_client=owned_redis,
            alert_dispatcher=alert_dispatcher,
            registry_dir=active_cfg.registry_dir,
            transport=provider_transport,
        )

        application.state.cfg = active_cfg
        application.state.egress = egress_guard
        application.state.kill_switch_store = active_kill_switch
        application.state.alert_dispatcher = alert_dispatcher
        application.state.canary_runner = canary_runner
        application.state.auth_repo = active_repo
        application.state.chat_repo = active_chat_repo
        application.state.media_repo = active_media_repo
        application.state.rag_repo = active_rag_repo
        application.state.virtual_keys_repo = active_vk_repo
        application.state.virtual_key_rate_limiter = active_vk_limiter
        application.state.rag_embedder = rag_embedder
        application.state.sandbox_runner = sandbox_runner
        application.state.council_executor = council_executor
        application.state.r2_storage = active_r2
        application.state.scan_queue = active_scan_queue
        application.state.video_job_store = active_video_jobs
        application.state.rate_limiter = active_limiter
        application.state.key_test_rate_limiter = active_key_test_limiter
        application.state.chat_rate_limiter = active_chat_limiter
        application.state.health_tracker = active_health_tracker
        application.state.provider_catalog = provider_catalog
        application.state.chat_executor = chat_executor
        application.state.multimodal_executor = multimodal_executor
        application.state.turnstile = active_turnstile
        application.state.email_provider = active_email
        application.state.broker_client = active_broker
        application.state.provider_tester = active_provider_tester
        application.state.password_service = password_service or PasswordService(
            time_cost=active_cfg.argon2_time_cost,
            memory_cost=active_cfg.argon2_memory_cost,
            parallelism=active_cfg.argon2_parallelism,
        )
        application.state.webauthn_service = WebAuthnService(
            rp_id=active_cfg.webauthn_rp_id,
            rp_name=active_cfg.webauthn_rp_name,
            origin=active_cfg.webauthn_origin,
            challenge_store=active_challenges,
        )
        try:
            yield
        finally:
            await canary_runner.close()
            if owned_redis is not None:
                await owned_redis.aclose()
            if owned_repo is not None:
                await owned_repo.close()
            if owned_chat_repo is not None:
                await owned_chat_repo.close()
            if owned_media_repo is not None:
                await owned_media_repo.close()
            if owned_rag_repo is not None:
                await owned_rag_repo.close()
            if owned_vk_repo is not None:
                await owned_vk_repo.close()

    application = FastAPI(
        title="VELQORA Gateway API",
        version=active_cfg.app_version,
        docs_url="/docs" if active_cfg.app_env == "local" else None,
        redoc_url=None,
        lifespan=lifespan,
    )

    application.add_middleware(SecurityHeadersAndCsrfMiddleware)
    application.add_middleware(RequestLoggingMiddleware)

    @application.exception_handler(HTTPException)
    async def _http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
        if isinstance(exc.detail, dict):
            err_code = str(exc.detail.get("code", f"HTTP_{exc.status_code}"))
            err_msg = redact_string(str(exc.detail.get("message", "")))
        else:
            err_code = f"HTTP_{exc.status_code}"
            err_msg = redact_string(str(exc.detail))
        return JSONResponse(
            status_code=exc.status_code,
            headers=exc.headers,
            content={
                "error": {
                    "code": err_code,
                    "message": err_msg,
                    "request_id": redact_string(request.headers.get("x-request-id", "")),
                }
            },
        )

    @application.exception_handler(RequestValidationError)
    async def _validation_exception_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        # Never reflect raw input values in 422 payloads (prevents secret/password reflection)
        fields = [".".join(str(p) for p in err.get("loc", ())) for err in exc.errors()]
        logger.warning("Request validation error fields=%s", fields)
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Invalid request payload",
                    "fields": fields,
                    "request_id": request.headers.get("x-request-id", ""),
                }
            },
        )

    @application.exception_handler(Exception)
    async def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled Gateway error: %s", exc.__class__.__name__)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "Internal Gateway error",
                    "request_id": request.headers.get("x-request-id", ""),
                }
            },
        )

    application.include_router(health_router)
    application.include_router(well_known_router)
    application.include_router(auth_router)
    application.include_router(keys_router)
    application.include_router(models_router)
    application.include_router(conversations_router)
    application.include_router(media_router)
    application.include_router(studios_image_router)
    application.include_router(studios_voice_router)
    application.include_router(studios_video_router)
    application.include_router(agents_research_router)
    application.include_router(agents_data_router)
    application.include_router(agents_council_router)
    application.include_router(virtual_keys_router)
    application.include_router(account_privacy_router)
    application.include_router(admin_router)
    application.include_router(chat_router)
    application.include_router(status_router)
    return application


app = create_app()
