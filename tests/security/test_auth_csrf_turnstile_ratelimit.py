"""Security header, CSRF, Origin, Turnstile fail-closed, and rate-limit/lockout tests."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from api.app.core.config import GatewaySettings
from api.app.core.passwords import PasswordService
from api.app.core.rate_limit import InMemoryAuthRateLimiter
from api.app.core.turnstile import CloudflareTurnstileVerifier, MockTurnstileVerifier
from api.app.core.webauthn_service import InMemoryChallengeStore
from api.app.db.auth_repository import InMemoryAuthRepository
from api.app.main import create_app
from tests.security.test_auth_flows_and_cookies import ORIGIN, _MemoryEmailProvider


def test_security_headers_csrf_and_origin_enforcement() -> None:
    cfg = GatewaySettings(
        app_env="test",
        allowed_origins_csv=ORIGIN,
        turnstile_mode="mock",
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    app = create_app(
        cfg=cfg,
        auth_repo=InMemoryAuthRepository(),
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=InMemoryAuthRateLimiter(),
        email_provider=_MemoryEmailProvider(),
        challenge_store=InMemoryChallengeStore(),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
    )
    client = TestClient(app, base_url="https://testserver")

    with client:
        # 1. Strict CSP (no unsafe-inline), HSTS, X-Content-Type-Options, Referrer-Policy
        health = client.get("/health")
        assert health.status_code == 200
        csp = health.headers["content-security-policy"]
        assert "unsafe-inline" not in csp
        assert "frame-ancestors 'none'" in csp
        assert "max-age=" in health.headers["strict-transport-security"]
        assert health.headers["x-content-type-options"] == "nosniff"
        assert health.headers["referrer-policy"] == "strict-origin-when-cross-origin"

        # 2. Origin mismatch rejected (403)
        bad_origin = client.post(
            "/v1/auth/signup",
            json={
                "email": "o@example.com",
                "password": "CorrectHorseBattery99!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": "https://evil.attacker.invalid"},
        )
        assert bad_origin.status_code == 403
        assert bad_origin.json()["error"]["code"] == "CSRF_ORIGIN_MISMATCH"

        # 3. Signup + Login, then test missing/mismatched CSRF token rejection
        client.post(
            "/v1/auth/signup",
            json={
                "email": "csrf@example.com",
                "password": "CorrectHorseBattery99!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN},
        )
        login_res = client.post(
            "/v1/auth/login",
            json={
                "email": "csrf@example.com",
                "password": "CorrectHorseBattery99!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN},
        )
        assert login_res.status_code == 200

        no_csrf = client.post("/v1/auth/logout", headers={"Origin": ORIGIN})
        assert no_csrf.status_code == 403
        assert no_csrf.json()["error"]["code"] == "CSRF_TOKEN_INVALID"

        bad_csrf = client.post(
            "/v1/auth/logout",
            headers={"Origin": ORIGIN, "X-CSRF-Token": "forged.token"},
        )
        assert bad_csrf.status_code == 403
        assert bad_csrf.json()["error"]["code"] == "CSRF_TOKEN_INVALID"

        # 4. Browser session POST /v1/chat/completions enforces Origin + CSRF;
        # Bearer vq_ Virtual Gateway calls (without cookies) and /v1/virtual/ bypass CSRF
        browser_chat_no_csrf = client.post("/v1/chat/completions", json={})
        assert browser_chat_no_csrf.status_code == 403

        exempt_virtual = client.post("/v1/virtual/chat/completions", json={})
        assert (
            exempt_virtual.status_code == 404
        )  # Passed CSRF middleware cleanly (Sprint 6)

        client.cookies.clear()
        vq_header_no_cookie = client.post(
            "/v1/chat/completions",
            json={},
            headers={"Authorization": "Bearer vq_virtual_test_token"},
        )
        assert (
            vq_header_no_cookie.status_code == 401
        )  # Passed CSRF middleware -> auth required


@pytest.mark.asyncio
async def test_turnstile_fails_closed_on_missing_secret_error_or_network_failure() -> (
    None
):
    # Missing secret -> False
    v_no_secret = CloudflareTurnstileVerifier(secret_key="")
    assert await v_no_secret.verify("any-token") is False

    # Empty token -> False
    v_empty = CloudflareTurnstileVerifier(secret_key="secret")
    assert await v_empty.verify("") is False

    # Network error -> fail-closed False
    def _raise_err(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("network down", request=request)

    v_net = CloudflareTurnstileVerifier(
        secret_key="secret",
        transport=httpx.MockTransport(_raise_err),
    )
    assert await v_net.verify("tok") is False

    # HTTP 500 -> fail-closed False
    v_500 = CloudflareTurnstileVerifier(
        secret_key="secret",
        transport=httpx.MockTransport(lambda req: httpx.Response(500)),
    )
    assert await v_500.verify("tok") is False

    # success=false -> False
    v_fail = CloudflareTurnstileVerifier(
        secret_key="secret",
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={"success": False})
        ),
    )
    assert await v_fail.verify("tok") is False

    # success=true -> True
    v_ok = CloudflareTurnstileVerifier(
        secret_key="secret",
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={"success": True})
        ),
    )
    assert await v_ok.verify("tok") is True

    # MockTurnstileVerifier refused in production
    with pytest.raises(RuntimeError):
        MockTurnstileVerifier(app_env="production")


def test_rate_limit_and_progressive_lockout() -> None:
    limiter = InMemoryAuthRateLimiter(
        window_seconds=60,
        ip_max=100,
        account_max=100,
        lockout_threshold=2,
        lockout_base_seconds=30,
    )
    cfg = GatewaySettings(
        app_env="test",
        allowed_origins_csv=ORIGIN,
        turnstile_mode="mock",
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    app = create_app(
        cfg=cfg,
        auth_repo=InMemoryAuthRepository(),
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=limiter,
        email_provider=_MemoryEmailProvider(),
        challenge_store=InMemoryChallengeStore(),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
    )
    client = TestClient(app, base_url="https://testserver")
    with client:
        client.post(
            "/v1/auth/signup",
            json={
                "email": "lock@example.com",
                "password": "CorrectHorseBattery99!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN},
        )
        # 2 wrong passwords trigger progressive lockout (threshold=2)
        for _ in range(2):
            r = client.post(
                "/v1/auth/login",
                json={
                    "email": "lock@example.com",
                    "password": "WrongPassword!",
                    "turnstile_token": "mock-turnstile-pass",
                },
                headers={"Origin": ORIGIN},
            )
            assert r.status_code == 401

        locked = client.post(
            "/v1/auth/login",
            json={
                "email": "lock@example.com",
                "password": "CorrectHorseBattery99!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN},
        )
        assert locked.status_code == 429
        assert "retry-after" in locked.headers
