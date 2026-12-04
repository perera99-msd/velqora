"""Zero-Trust Authentication, Sessions, TOTP, WebAuthn Passkeys & Step-Up Re-Auth routes."""

from __future__ import annotations

import base64
import uuid
from typing import Annotated, Any, Literal

import pyotp
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr, Field
from pyotp.totp import TOTP

from ..core.config import GatewaySettings
from ..core.email import EmailMessage, EmailProvider, send_security_alert
from ..core.passwords import (
    PasswordService,
    decrypt_totp_secret,
    encrypt_totp_secret,
    generate_opaque_token,
    hash_token,
)
from ..core.rate_limit import AuthRateLimiter, RateLimitExceededError
from ..core.turnstile import TurnstileVerifier
from ..core.webauthn_service import WebAuthnService
from ..db.auth_repository import AuthRepository, utc_after
from .deps import (
    AuthenticatedSession,
    clear_session_cookies,
    get_cfg,
    get_current_session,
    get_email_provider,
    get_mfa_verified_session,
    get_passwords,
    get_rate_limiter,
    get_repo,
    get_turnstile,
    get_webauthn,
    new_csrf_token,
    set_session_cookies,
)

router = APIRouter(prefix="/v1/auth", tags=["Auth & Sessions"])


class SignupRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    turnstile_token: str = Field(min_length=1)


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=8)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    turnstile_token: str = Field(min_length=1)
    totp_code: str | None = None


class PasswordResetRequestBody(BaseModel):
    email: EmailStr
    turnstile_token: str = Field(min_length=1)


class PasswordResetConfirmBody(BaseModel):
    token: str = Field(min_length=8)
    new_password: str = Field(min_length=12, max_length=128)


class TotpVerifyBody(BaseModel):
    code: str = Field(min_length=6, max_length=8)


class PasskeyRegisterOptionsBody(BaseModel):
    label: str | None = Field(default=None, max_length=64)


class PasskeyRegisterVerifyBody(BaseModel):
    challenge_id: str = Field(min_length=8)
    label: str = Field(default="Passkey", min_length=1, max_length=64)
    credential: dict[str, Any]


class PasskeyAuthOptionsBody(BaseModel):
    email: EmailStr | None = None


class PasskeyAuthVerifyBody(BaseModel):
    challenge_id: str = Field(min_length=8)
    credential: dict[str, Any]


class ReauthRequestBody(BaseModel):
    method: Literal["password", "totp", "passkey"]
    assertion: str | None = None
    challenge_id: str | None = None
    credential: dict[str, Any] | None = None


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _user_agent(request: Request) -> str | None:
    ua = request.headers.get("user-agent")
    return ua[:256] if ua else None


async def _enforce_turnstile(
    verifier: TurnstileVerifier,
    token: str,
    remote_ip: str,
) -> None:
    ok = await verifier.verify(token, remote_ip=remote_ip)
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bot verification failed",
        )


async def _enforce_rate_limits(
    limiter: AuthRateLimiter,
    *,
    route_group: str,
    client_ip: str,
    account_key: str | None = None,
    check_lockout: bool = False,
) -> None:
    try:
        await limiter.check_rate_limit(
            route_group=route_group,
            client_ip=client_ip,
            account_key=account_key,
        )
        if check_lockout and account_key:
            await limiter.check_not_locked(account_key=account_key)
    except RateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests",
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc


@router.post("/signup", status_code=202)
async def signup(
    request: Request,
    body: SignupRequest,
    repo: Annotated[AuthRepository, Depends(get_repo)],
    passwords: Annotated[PasswordService, Depends(get_passwords)],
    turnstile: Annotated[TurnstileVerifier, Depends(get_turnstile)],
    limiter: Annotated[AuthRateLimiter, Depends(get_rate_limiter)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
) -> JSONResponse:
    ip = _client_ip(request)
    email = str(body.email).strip().lower()
    await _enforce_rate_limits(limiter, route_group="signup", client_ip=ip, account_key=email)
    await _enforce_turnstile(turnstile, body.turnstile_token, ip)

    pw_hash = passwords.hash_password(body.password)
    user = await repo.create_user(email=email, password_hash=pw_hash)
    if user is not None:
        raw_token = generate_opaque_token()
        await repo.create_verification_token(
            user_id=user.user_id,
            token_hash=hash_token(raw_token),
            expires_at=utc_after(86400),
        )
        await email_provider.send(
            EmailMessage(
                to=user.email,
                subject="[VELQORA] Verify your email address",
                body=f"Verify your account with token: {raw_token}",
            )
        )
    return JSONResponse(
        status_code=202,
        content={"message": "If eligible, a verification link has been sent."},
    )


@router.post("/verify-email")
async def verify_email(
    request: Request,
    body: VerifyEmailRequest,
    repo: Annotated[AuthRepository, Depends(get_repo)],
    limiter: Annotated[AuthRateLimiter, Depends(get_rate_limiter)],
) -> dict[str, str]:
    await _enforce_rate_limits(limiter, route_group="verify_email", client_ip=_client_ip(request))
    user_id = await repo.consume_verification_token(hash_token(body.token.strip()))
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired verification token",
        )
    await repo.mark_email_verified(user_id)
    return {"message": "Email verified"}


@router.post("/login")
async def login(
    request: Request,
    response: Response,
    body: LoginRequest,
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    passwords: Annotated[PasswordService, Depends(get_passwords)],
    turnstile: Annotated[TurnstileVerifier, Depends(get_turnstile)],
    limiter: Annotated[AuthRateLimiter, Depends(get_rate_limiter)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
) -> dict[str, Any]:
    ip = _client_ip(request)
    email = str(body.email).strip().lower()
    await _enforce_rate_limits(
        limiter,
        route_group="login",
        client_ip=ip,
        account_key=email,
        check_lockout=True,
    )
    await _enforce_turnstile(turnstile, body.turnstile_token, ip)

    user = await repo.get_user_by_email(email)
    pw_valid = passwords.verify_password(user.password_hash if user else None, body.password)
    if not pw_valid or user is None or not user.is_active:
        await limiter.record_failure(account_key=email)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
        )

    totp = await repo.get_totp_secret(user.user_id)
    mfa_enabled = bool(totp is not None and totp.enabled)
    mfa_verified = not mfa_enabled

    if mfa_enabled and body.totp_code:
        assert totp is not None
        secret = decrypt_totp_secret(
            totp.encrypted_secret,
            totp.nonce,
            user_id=user.user_id,
            key=cfg.resolve_totp_key(),
        )
        if not TOTP(secret).verify(body.totp_code.strip(), valid_window=1):
            await limiter.record_failure(account_key=email)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid credentials",
            )
        mfa_verified = True

    await limiter.reset_failures(account_key=email)

    # Session fixation defense: revoke any prior cookie session presented on login
    prior_raw = request.cookies.get(cfg.session_cookie_name)
    if prior_raw:
        prior_sess = await repo.get_session_by_hash(hash_token(prior_raw))
        if prior_sess is not None:
            await repo.revoke_session(session_id=prior_sess.session_id, user_id=prior_sess.user_id)

    raw_session = generate_opaque_token()
    await repo.create_session(
        user_id=user.user_id,
        session_id_hash=hash_token(raw_session),
        mfa_verified=mfa_verified,
        user_agent=_user_agent(request),
        ip_address=ip,
        expires_at=utc_after(cfg.session_absolute_timeout_seconds),
    )
    csrf_token = new_csrf_token(cfg)
    set_session_cookies(
        response=response,
        cfg=cfg,
        raw_session_token=raw_session,
        csrf_token=csrf_token,
    )
    await send_security_alert(
        email_provider,
        to_email=user.email,
        event_title="New sign-in to your VELQORA account",
        detail=f"A new session was created from IP {ip}.",
    )
    return {
        "user_id": user.user_id,
        "csrf_token": csrf_token,
        "mfa_required": not mfa_verified,
    }


@router.post("/logout")
async def logout(
    response: Response,
    auth: Annotated[AuthenticatedSession, Depends(get_current_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
) -> dict[str, str]:
    await repo.revoke_session(session_id=auth.session.session_id, user_id=auth.user.user_id)
    clear_session_cookies(response=response, cfg=cfg)
    return {"message": "Logged out"}


@router.post("/logout-all")
async def logout_all(
    response: Response,
    auth: Annotated[AuthenticatedSession, Depends(get_current_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
) -> dict[str, str]:
    await repo.revoke_all_sessions(auth.user.user_id)
    clear_session_cookies(response=response, cfg=cfg)
    return {"message": "All sessions revoked"}


@router.post("/password-reset/request", status_code=202)
async def password_reset_request(
    request: Request,
    body: PasswordResetRequestBody,
    repo: Annotated[AuthRepository, Depends(get_repo)],
    turnstile: Annotated[TurnstileVerifier, Depends(get_turnstile)],
    limiter: Annotated[AuthRateLimiter, Depends(get_rate_limiter)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
) -> JSONResponse:
    ip = _client_ip(request)
    email = str(body.email).strip().lower()
    await _enforce_rate_limits(limiter, route_group="pw_reset", client_ip=ip, account_key=email)
    await _enforce_turnstile(turnstile, body.turnstile_token, ip)

    user = await repo.get_user_by_email(email)
    if user is not None and user.is_active:
        raw_token = generate_opaque_token()
        await repo.create_reset_token(
            user_id=user.user_id,
            token_hash=hash_token(raw_token),
            expires_at=utc_after(1800),
        )
        await email_provider.send(
            EmailMessage(
                to=user.email,
                subject="[VELQORA] Password reset request",
                body=f"Use this single-use reset token within 30 minutes: {raw_token}",
            )
        )
    return JSONResponse(
        status_code=202,
        content={"message": "If an account exists, password reset instructions were sent."},
    )


@router.post("/password-reset/confirm")
async def password_reset_confirm(
    request: Request,
    body: PasswordResetConfirmBody,
    repo: Annotated[AuthRepository, Depends(get_repo)],
    passwords: Annotated[PasswordService, Depends(get_passwords)],
    limiter: Annotated[AuthRateLimiter, Depends(get_rate_limiter)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
) -> dict[str, str]:
    await _enforce_rate_limits(
        limiter, route_group="pw_reset_confirm", client_ip=_client_ip(request)
    )
    user_id = await repo.consume_reset_token(hash_token(body.token.strip()))
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired password reset token",
        )
    new_hash = passwords.hash_password(body.new_password)
    await repo.update_password_hash(user_id=user_id, password_hash=new_hash)
    await repo.revoke_all_sessions(user_id)
    user = await repo.get_user_by_id(user_id)
    if user is not None:
        await limiter.reset_failures(account_key=user.email)
        await send_security_alert(
            email_provider,
            to_email=user.email,
            event_title="Password changed",
            detail=(
                "Your VELQORA account password was reset and all existing sessions were revoked."
            ),
        )
    return {"message": "Password updated"}


@router.post("/totp/enroll")
async def totp_enroll(
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
) -> dict[str, str]:
    secret = pyotp.random_base32()
    enc, nonce = encrypt_totp_secret(
        secret,
        user_id=auth.user.user_id,
        key=cfg.resolve_totp_key(),
    )
    await repo.upsert_totp_secret(user_id=auth.user.user_id, encrypted_secret=enc, nonce=nonce)
    uri = TOTP(secret).provisioning_uri(name=auth.user.email, issuer_name="VELQORA")
    return {"provisioning_uri": uri, "secret_preview": f"...{secret[-4:]}"}


@router.post("/totp/verify")
async def totp_verify(
    request: Request,
    response: Response,
    body: TotpVerifyBody,
    auth: Annotated[AuthenticatedSession, Depends(get_current_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    limiter: Annotated[AuthRateLimiter, Depends(get_rate_limiter)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
) -> dict[str, Any]:
    await _enforce_rate_limits(
        limiter,
        route_group="totp_verify",
        client_ip=_client_ip(request),
        account_key=auth.user.email,
        check_lockout=True,
    )
    totp = await repo.get_totp_secret(auth.user.user_id)
    if totp is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="TOTP not enrolled")

    secret = decrypt_totp_secret(
        totp.encrypted_secret,
        totp.nonce,
        user_id=auth.user.user_id,
        key=cfg.resolve_totp_key(),
    )
    if not TOTP(secret).verify(body.code.strip(), valid_window=1):
        await limiter.record_failure(account_key=auth.user.email)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication code",
        )

    await limiter.reset_failures(account_key=auth.user.email)
    newly_enabled = not totp.enabled
    if newly_enabled:
        await repo.set_totp_enabled(user_id=auth.user.user_id, enabled=True)
        await send_security_alert(
            email_provider,
            to_email=auth.user.email,
            event_title="Two-factor authentication enabled",
            detail="TOTP authenticator MFA has been enabled on your VELQORA account.",
        )

    # Rotate session ID on MFA completion / enrollment verification
    new_raw = generate_opaque_token()
    await repo.rotate_session(
        old_session_id=auth.session.session_id,
        user_id=auth.user.user_id,
        new_session_id_hash=hash_token(new_raw),
        mfa_verified=True,
        user_agent=_user_agent(request),
        ip_address=_client_ip(request),
        expires_at=utc_after(cfg.session_absolute_timeout_seconds),
    )
    csrf_token = new_csrf_token(cfg)
    set_session_cookies(
        response=response,
        cfg=cfg,
        raw_session_token=new_raw,
        csrf_token=csrf_token,
    )
    return {"user_id": auth.user.user_id, "csrf_token": csrf_token, "mfa_required": False}


@router.post("/totp/disable")
async def totp_disable(
    body: TotpVerifyBody,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
) -> dict[str, str]:
    totp = await repo.get_totp_secret(auth.user.user_id)
    if totp is None or not totp.enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="TOTP not enabled")
    secret = decrypt_totp_secret(
        totp.encrypted_secret,
        totp.nonce,
        user_id=auth.user.user_id,
        key=cfg.resolve_totp_key(),
    )
    if not TOTP(secret).verify(body.code.strip(), valid_window=1):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication code",
        )
    await repo.delete_totp_secret(auth.user.user_id)
    await send_security_alert(
        email_provider,
        to_email=auth.user.email,
        event_title="Two-factor authentication disabled",
        detail="TOTP authenticator MFA was removed from your VELQORA account.",
    )
    return {"message": "TOTP disabled"}


@router.post("/passkeys/register/options")
async def passkey_register_options(
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    webauthn_svc: Annotated[WebAuthnService, Depends(get_webauthn)],
) -> dict[str, Any]:
    existing = await repo.list_passkeys(auth.user.user_id)
    challenge_id, options = await webauthn_svc.create_registration_options(
        user_id=auth.user.user_id,
        user_email=auth.user.email,
        existing_credential_ids=[p.credential_id for p in existing],
    )
    return {"challenge_id": challenge_id, "options": options}


@router.post("/passkeys/register/verify", status_code=201)
async def passkey_register_verify(
    body: PasskeyRegisterVerifyBody,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    webauthn_svc: Annotated[WebAuthnService, Depends(get_webauthn)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
) -> dict[str, Any]:
    try:
        verified = await webauthn_svc.verify_registration(
            challenge_id=body.challenge_id,
            expected_user_id=auth.user.user_id,
            credential_json=body.credential,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Passkey registration verification failed",
        ) from exc

    rec = await repo.insert_passkey(
        user_id=auth.user.user_id,
        credential_id=verified.credential_id,
        public_key=verified.public_key,
        sign_count=verified.sign_count,
        label=body.label,
    )
    await send_security_alert(
        email_provider,
        to_email=auth.user.email,
        event_title="Passkey registered",
        detail=f"A new passkey ('{rec.label}') was added to your VELQORA account.",
    )
    return {
        "passkey_id": rec.passkey_id,
        "label": rec.label,
        "created_at": rec.created_at.isoformat(),
    }


@router.post("/passkeys/authenticate/options")
async def passkey_auth_options(
    request: Request,
    repo: Annotated[AuthRepository, Depends(get_repo)],
    webauthn_svc: Annotated[WebAuthnService, Depends(get_webauthn)],
    limiter: Annotated[AuthRateLimiter, Depends(get_rate_limiter)],
    body: PasskeyAuthOptionsBody | None = None,
) -> dict[str, Any]:
    await _enforce_rate_limits(limiter, route_group="passkey_opts", client_ip=_client_ip(request))
    allow_ids: list[bytes] = []
    uid: str | None = None
    if body and body.email:
        user = await repo.get_user_by_email(str(body.email))
        if user is not None:
            uid = user.user_id
            pks = await repo.list_passkeys(user.user_id)
            allow_ids = [p.credential_id for p in pks]
    challenge_id, options = await webauthn_svc.create_authentication_options(
        user_id=uid,
        allow_credential_ids=allow_ids,
    )
    return {"challenge_id": challenge_id, "options": options}


def _decode_cred_id(credential_json: dict[str, Any]) -> bytes:
    raw_id = credential_json.get("rawId") or credential_json.get("id") or ""
    if not isinstance(raw_id, str) or not raw_id:
        raise ValueError("Missing credential id")
    padded = raw_id + "=" * (-len(raw_id) % 4)
    return base64.urlsafe_b64decode(padded)


@router.post("/passkeys/authenticate/verify")
async def passkey_auth_verify(
    request: Request,
    response: Response,
    body: PasskeyAuthVerifyBody,
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    webauthn_svc: Annotated[WebAuthnService, Depends(get_webauthn)],
    limiter: Annotated[AuthRateLimiter, Depends(get_rate_limiter)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
) -> dict[str, Any]:
    ip = _client_ip(request)
    await _enforce_rate_limits(limiter, route_group="passkey_verify", client_ip=ip)
    try:
        cred_id = _decode_cred_id(body.credential)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
        ) from exc

    pk = await repo.get_passkey_by_credential_id(cred_id)
    if pk is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
        )
    user = await repo.get_user_by_id(pk.user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
        )

    try:
        verified = await webauthn_svc.verify_authentication(
            challenge_id=body.challenge_id,
            credential_json=body.credential,
            credential_public_key=pk.public_key,
            current_sign_count=pk.sign_count,
            expected_user_id=pk.user_id,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
        ) from exc

    await repo.update_passkey_sign_count(
        user_id=pk.user_id,
        passkey_id=pk.passkey_id,
        sign_count=verified.new_sign_count,
    )

    prior_raw = request.cookies.get(cfg.session_cookie_name)
    if prior_raw:
        prior_sess = await repo.get_session_by_hash(hash_token(prior_raw))
        if prior_sess is not None:
            await repo.revoke_session(session_id=prior_sess.session_id, user_id=prior_sess.user_id)

    raw_session = generate_opaque_token()
    await repo.create_session(
        user_id=user.user_id,
        session_id_hash=hash_token(raw_session),
        mfa_verified=True,
        user_agent=_user_agent(request),
        ip_address=ip,
        expires_at=utc_after(cfg.session_absolute_timeout_seconds),
    )
    csrf_token = new_csrf_token(cfg)
    set_session_cookies(
        response=response,
        cfg=cfg,
        raw_session_token=raw_session,
        csrf_token=csrf_token,
    )
    await send_security_alert(
        email_provider,
        to_email=user.email,
        event_title="New passkey sign-in",
        detail=f"A passkey sign-in occurred from IP {ip}.",
    )
    return {"user_id": user.user_id, "csrf_token": csrf_token, "mfa_required": False}


@router.delete("/passkeys/{passkey_id}")
async def passkey_delete(
    passkey_id: uuid.UUID,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
) -> dict[str, str]:
    deleted = await repo.delete_passkey(user_id=auth.user.user_id, passkey_id=str(passkey_id))
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Passkey not found")
    await send_security_alert(
        email_provider,
        to_email=auth.user.email,
        event_title="Passkey removed",
        detail="A passkey was removed from your VELQORA account.",
    )
    return {"message": "Passkey deleted"}


@router.get("/sessions")
async def list_sessions(
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
) -> dict[str, Any]:
    rows = await repo.list_sessions(auth.user.user_id)
    return {
        "sessions": [
            {
                "session_id": s.session_id,
                "mfa_verified": s.mfa_verified,
                "user_agent": s.user_agent,
                "created_at": s.created_at.isoformat(),
                "last_seen_at": s.last_seen_at.isoformat(),
                "expires_at": s.expires_at.isoformat(),
                "current": s.session_id == auth.session.session_id,
            }
            for s in rows
        ]
    }


@router.delete("/sessions/{session_id}")
async def revoke_session(
    session_id: uuid.UUID,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
) -> dict[str, str]:
    revoked = await repo.revoke_session(session_id=str(session_id), user_id=auth.user.user_id)
    if not revoked:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    return {"message": "Session revoked"}


@router.post("/reauth")
async def step_up_reauth(
    request: Request,
    response: Response,
    body: ReauthRequestBody,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    passwords: Annotated[PasswordService, Depends(get_passwords)],
    webauthn_svc: Annotated[WebAuthnService, Depends(get_webauthn)],
    limiter: Annotated[AuthRateLimiter, Depends(get_rate_limiter)],
) -> dict[str, Any]:
    ip = _client_ip(request)
    await _enforce_rate_limits(
        limiter,
        route_group="reauth",
        client_ip=ip,
        account_key=auth.user.email,
        check_lockout=True,
    )

    verified = False
    if body.method == "password":
        if body.assertion and passwords.verify_password(auth.user.password_hash, body.assertion):
            verified = True
    elif body.method == "totp":
        totp = await repo.get_totp_secret(auth.user.user_id)
        if totp is not None and totp.enabled and body.assertion:
            secret = decrypt_totp_secret(
                totp.encrypted_secret,
                totp.nonce,
                user_id=auth.user.user_id,
                key=cfg.resolve_totp_key(),
            )
            verified = bool(TOTP(secret).verify(body.assertion.strip(), valid_window=1))
    elif body.method == "passkey" and body.challenge_id and body.credential:
        try:
            cred_id = _decode_cred_id(body.credential)
            pk = await repo.get_passkey_by_credential_id(cred_id)
            if pk is not None and pk.user_id == auth.user.user_id:
                res = await webauthn_svc.verify_authentication(
                    challenge_id=body.challenge_id,
                    credential_json=body.credential,
                    credential_public_key=pk.public_key,
                    current_sign_count=pk.sign_count,
                    expected_user_id=auth.user.user_id,
                )
                await repo.update_passkey_sign_count(
                    user_id=pk.user_id,
                    passkey_id=pk.passkey_id,
                    sign_count=res.new_sign_count,
                )
                verified = True
        except Exception:
            verified = False

    if not verified:
        await limiter.record_failure(account_key=auth.user.email)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Step-up verification failed",
        )

    await limiter.reset_failures(account_key=auth.user.email)

    # Rotate session ID on privilege elevation (re-auth) and bind grant to new session_id
    new_raw_session = generate_opaque_token()
    rotated = await repo.rotate_session(
        old_session_id=auth.session.session_id,
        user_id=auth.user.user_id,
        new_session_id_hash=hash_token(new_raw_session),
        mfa_verified=auth.session.mfa_verified,
        user_agent=_user_agent(request),
        ip_address=ip,
        expires_at=utc_after(cfg.session_absolute_timeout_seconds),
    )
    csrf_token = new_csrf_token(cfg)
    set_session_cookies(
        response=response,
        cfg=cfg,
        raw_session_token=new_raw_session,
        csrf_token=csrf_token,
    )

    raw_grant = generate_opaque_token()
    await repo.create_reauth_grant(
        user_id=auth.user.user_id,
        session_id=rotated.session_id,
        grant_token_hash=hash_token(raw_grant),
        method=body.method,
        expires_at=utc_after(cfg.reauth_ttl_seconds),
    )
    return {
        "reauth_token": raw_grant,
        "expires_in_seconds": cfg.reauth_ttl_seconds,
        "csrf_token": csrf_token,
    }
