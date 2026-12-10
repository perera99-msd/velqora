"""Shared FastAPI authentication, session, cookie, and step-up re-auth dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, Response, status

from ..auth.virtual_keys import (
    GatewayPrincipal,
    VirtualKeyRateLimiter,
    authenticate_virtual_key_token,
    extract_bearer_token,
)
from ..core.broker_client import BrokerClient
from ..core.config import GatewaySettings
from ..core.csrf import mint_csrf_token
from ..core.email import EmailProvider
from ..core.kill_switch import KillSwitchStore
from ..core.passwords import PasswordService, hash_token
from ..core.provider_tester import ProviderTester
from ..core.rate_limit import AuthRateLimiter
from ..core.turnstile import TurnstileVerifier
from ..core.webauthn_service import WebAuthnService
from ..db.auth_repository import AuthRepository, ReauthGrantRecord, SessionRecord, UserRecord
from ..db.chat_repository import ChatRepository
from ..db.media_repository import MediaRepository
from ..db.rag_repository import RagRepository
from ..db.virtual_keys_repository import VirtualKeysRepository
from ..gateway.council import CouncilExecutor
from ..gateway.executor import ChatGatewayExecutor
from ..gateway.multimodal import MultimodalStudioExecutor
from ..gateway.registry import ProviderMetadata
from ..gateway.router import ProviderHealthTracker
from ..rag.embeddings import EmbeddingAndRerankExecutor
from ..sandbox.runner import SandboxRunner
from ..storage.r2_client import R2StorageClient
from ..workers.clamav_scanner import ScanQueue
from ..workers.video_worker import VideoJobStore


@dataclass(frozen=True)
class AuthenticatedSession:
    """Resolved server-side session + user bound to the current request."""

    session: SessionRecord
    user: UserRecord


def get_cfg(request: Request) -> GatewaySettings:
    cfg: GatewaySettings = request.app.state.cfg
    return cfg


def get_repo(request: Request) -> AuthRepository:
    repo: AuthRepository = request.app.state.auth_repo
    return repo


def get_chat_repo(request: Request) -> ChatRepository:
    repo: ChatRepository = request.app.state.chat_repo
    return repo


def get_media_repo(request: Request) -> MediaRepository:
    repo: MediaRepository = request.app.state.media_repo
    return repo


def get_rag_repo(request: Request) -> RagRepository:
    repo: RagRepository = request.app.state.rag_repo
    return repo


def get_virtual_keys_repo(request: Request) -> VirtualKeysRepository:
    repo: VirtualKeysRepository = request.app.state.virtual_keys_repo
    return repo


def get_virtual_key_rate_limiter(request: Request) -> VirtualKeyRateLimiter:
    limiter: VirtualKeyRateLimiter = request.app.state.virtual_key_rate_limiter
    return limiter


def get_rag_embedder(request: Request) -> EmbeddingAndRerankExecutor:
    embedder: EmbeddingAndRerankExecutor = request.app.state.rag_embedder
    return embedder


def get_sandbox_runner(request: Request) -> SandboxRunner:
    runner: SandboxRunner = request.app.state.sandbox_runner
    return runner


def get_council_executor(request: Request) -> CouncilExecutor:
    executor: CouncilExecutor = request.app.state.council_executor
    return executor


def get_r2_storage(request: Request) -> R2StorageClient:
    storage: R2StorageClient = request.app.state.r2_storage
    return storage


def get_scan_queue(request: Request) -> ScanQueue:
    queue: ScanQueue = request.app.state.scan_queue
    return queue


def get_passwords(request: Request) -> PasswordService:
    svc: PasswordService = request.app.state.password_service
    return svc


def get_turnstile(request: Request) -> TurnstileVerifier:
    verifier: TurnstileVerifier = request.app.state.turnstile
    return verifier


def get_rate_limiter(request: Request) -> AuthRateLimiter:
    limiter: AuthRateLimiter = request.app.state.rate_limiter
    return limiter


def get_email_provider(request: Request) -> EmailProvider:
    provider: EmailProvider = request.app.state.email_provider
    return provider


def get_broker_client(request: Request) -> BrokerClient:
    client: BrokerClient = request.app.state.broker_client
    return client


def get_kill_switch_store(request: Request) -> KillSwitchStore:
    store: KillSwitchStore = request.app.state.kill_switch_store
    return store


def get_webauthn(request: Request) -> WebAuthnService:
    svc: WebAuthnService = request.app.state.webauthn_service
    return svc


def get_provider_tester(request: Request) -> ProviderTester:
    tester: ProviderTester = request.app.state.provider_tester
    return tester


def get_key_test_rate_limiter(request: Request) -> AuthRateLimiter:
    limiter: AuthRateLimiter = request.app.state.key_test_rate_limiter
    return limiter


def get_chat_rate_limiter(request: Request) -> AuthRateLimiter:
    limiter: AuthRateLimiter = request.app.state.chat_rate_limiter
    return limiter


def get_provider_health_tracker(request: Request) -> ProviderHealthTracker:
    tracker: ProviderHealthTracker = request.app.state.health_tracker
    return tracker


def get_chat_executor(request: Request) -> ChatGatewayExecutor:
    executor: ChatGatewayExecutor = request.app.state.chat_executor
    return executor


def get_multimodal_executor(request: Request) -> MultimodalStudioExecutor:
    executor: MultimodalStudioExecutor = request.app.state.multimodal_executor
    return executor


def get_video_job_store(request: Request) -> VideoJobStore:
    store: VideoJobStore = request.app.state.video_job_store
    return store


def get_provider_catalog(request: Request) -> dict[str, ProviderMetadata]:
    catalog: dict[str, ProviderMetadata] = request.app.state.provider_catalog
    return catalog


def set_session_cookies(
    *,
    response: Response,
    cfg: GatewaySettings,
    raw_session_token: str,
    csrf_token: str,
) -> None:
    """Set __Host- prefixed httpOnly/Secure/SameSite=Lax session + CSRF cookies."""
    response.set_cookie(
        key=cfg.session_cookie_name,
        value=raw_session_token,
        max_age=cfg.session_absolute_timeout_seconds,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    response.set_cookie(
        key=cfg.csrf_cookie_name,
        value=csrf_token,
        max_age=cfg.session_absolute_timeout_seconds,
        path="/",
        secure=True,
        httponly=False,
        samesite="lax",
    )


def clear_session_cookies(*, response: Response, cfg: GatewaySettings) -> None:
    response.delete_cookie(key=cfg.session_cookie_name, path="/", secure=True, samesite="lax")
    response.delete_cookie(key=cfg.csrf_cookie_name, path="/", secure=True, samesite="lax")


def new_csrf_token(cfg: GatewaySettings, *, scope_id: str = "anon") -> str:
    return mint_csrf_token(cfg.resolve_csrf_secret(), scope_id=scope_id)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


async def get_current_session(
    request: Request,
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
) -> AuthenticatedSession:
    """Validate opaque __Host- session cookie (SHA-256 hash, idle & absolute timeouts)."""
    raw_cookie = request.cookies.get(cfg.session_cookie_name)
    if not raw_cookie:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    sess = await repo.get_session_by_hash(hash_token(raw_cookie))
    now = datetime.now(UTC)
    if sess is None or sess.revoked_at is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid session",
        )
    if _as_utc(sess.expires_at) <= now:
        await repo.revoke_session(session_id=sess.session_id, user_id=sess.user_id)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired",
        )
    idle_elapsed = (now - _as_utc(sess.last_seen_at)).total_seconds()
    if idle_elapsed > cfg.session_idle_timeout_seconds:
        await repo.revoke_session(session_id=sess.session_id, user_id=sess.user_id)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session timed out due to inactivity",
        )
    user = await repo.get_user_by_id(sess.user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "account_suspended",
                "message": "Account is suspended",
            },
        )
    await repo.touch_session(session_id=sess.session_id, user_id=sess.user_id)
    return AuthenticatedSession(session=sess, user=user)


async def get_mfa_verified_session(
    auth: Annotated[AuthenticatedSession, Depends(get_current_session)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
) -> AuthenticatedSession:
    """Enforce that users with TOTP enabled have completed MFA on this session."""
    totp = await repo.get_totp_secret(auth.user.user_id)
    if totp is not None and totp.enabled and not auth.session.mfa_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="MFA verification required",
        )
    return auth


async def require_recent_reauth(
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    x_reauth_token: Annotated[str | None, Header()] = None,
) -> ReauthGrantRecord:
    """Enforce a valid session-bound step-up re-authentication grant (5-min TTL)."""
    if not x_reauth_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "reauth_required",
                "message": "Step-up re-authentication required",
            },
        )
    grant = await repo.get_valid_reauth_grant(
        user_id=auth.user.user_id,
        session_id=auth.session.session_id,
        grant_token_hash=hash_token(x_reauth_token.strip()),
    )
    if grant is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "reauth_required",
                "message": "Step-up re-authentication expired or invalid for this session",
            },
        )
    return grant


async def get_chat_gateway_principal(
    request: Request,
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    vk_repo: Annotated[VirtualKeysRepository, Depends(get_virtual_keys_repo)],
    vk_rate_limiter: Annotated[VirtualKeyRateLimiter, Depends(get_virtual_key_rate_limiter)],
) -> GatewayPrincipal:
    """Authenticate POST /v1/chat/completions via Bearer uah_... OR MFA-verified session cookie."""
    bearer = extract_bearer_token(request)
    if bearer is not None:
        return await authenticate_virtual_key_token(
            raw_token=bearer,
            required_scope="chat.completions",
            auth_repo=repo,
            vk_repo=vk_repo,
            vk_rate_limiter=vk_rate_limiter,
        )
    sess = await get_current_session(request=request, cfg=cfg, repo=repo)
    verified = await get_mfa_verified_session(auth=sess, repo=repo)
    return GatewayPrincipal(
        user=verified.user,
        auth_type="session",
        session=verified.session,
        virtual_key=None,
    )
