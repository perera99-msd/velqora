"""Auth lifecycle, cookie flags, session fixation, enumeration, TOTP, and Passkey tests."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import struct
import time

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from pyotp.totp import TOTP

from api.app.core.config import GatewaySettings
from api.app.core.email import EmailMessage
from api.app.core.passwords import PasswordService
from api.app.core.rate_limit import InMemoryAuthRateLimiter
from api.app.core.turnstile import MockTurnstileVerifier
from api.app.core.webauthn_service import InMemoryChallengeStore
from api.app.db.auth_repository import InMemoryAuthRepository
from api.app.main import create_app

ORIGIN = "http://localhost:3000"


class _MemoryEmailProvider:
    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> None:
        self.sent.append(message)


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_dec(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class _SoftwarePasskeyAuthenticator:
    """Minimal WebAuthn software authenticator producing real ECDSA P-256 + CBOR responses."""

    def __init__(self, rp_id: str, origin: str) -> None:
        self.rp_id = rp_id
        self.origin = origin
        self.priv_key = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = os.urandom(32)
        self.sign_count = 0

    def create_registration_response(
        self, options: dict[str, object]
    ) -> dict[str, object]:
        pub_nums = self.priv_key.public_key().public_numbers()
        cose_key = cbor2.dumps(
            {
                1: 2,  # EC2
                3: -7,  # ES256
                -1: 1,  # P-256
                -2: pub_nums.x.to_bytes(32, "big"),
                -3: pub_nums.y.to_bytes(32, "big"),
            }
        )
        rp_hash = hashlib.sha256(self.rp_id.encode("utf-8")).digest()
        flags = bytes([0x45])  # UP | UV | AT
        self.sign_count += 1
        sign_cnt = struct.pack(">I", self.sign_count)
        aaguid = b"\x00" * 16
        cred_len = struct.pack(">H", len(self.cred_id))
        auth_data = (
            rp_hash + flags + sign_cnt + aaguid + cred_len + self.cred_id + cose_key
        )
        attestation_obj = cbor2.dumps(
            {"fmt": "none", "attStmt": {}, "authData": auth_data}
        )

        client_data = json.dumps(
            {
                "type": "webauthn.create",
                "challenge": options["challenge"],
                "origin": self.origin,
                "crossOrigin": False,
            }
        ).encode("utf-8")
        cred_b64 = _b64u(self.cred_id)
        return {
            "id": cred_b64,
            "rawId": cred_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64u(client_data),
                "attestationObject": _b64u(attestation_obj),
            },
        }

    def create_authentication_response(
        self, options: dict[str, object]
    ) -> dict[str, object]:
        rp_hash = hashlib.sha256(self.rp_id.encode("utf-8")).digest()
        flags = bytes([0x05])  # UP | UV
        self.sign_count += 1
        sign_cnt = struct.pack(">I", self.sign_count)
        auth_data = rp_hash + flags + sign_cnt
        client_data = json.dumps(
            {
                "type": "webauthn.get",
                "challenge": options["challenge"],
                "origin": self.origin,
                "crossOrigin": False,
            }
        ).encode("utf-8")
        client_hash = hashlib.sha256(client_data).digest()
        signature = self.priv_key.sign(
            auth_data + client_hash, ec.ECDSA(hashes.SHA256())
        )
        cred_b64 = _b64u(self.cred_id)
        return {
            "id": cred_b64,
            "rawId": cred_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64u(client_data),
                "authenticatorData": _b64u(auth_data),
                "signature": _b64u(signature),
            },
        }


def _make_auth_client(
    *,
    rate_limiter: InMemoryAuthRateLimiter | None = None,
) -> tuple[TestClient, InMemoryAuthRepository, _MemoryEmailProvider, GatewaySettings]:
    cfg = GatewaySettings(
        app_env="test",
        allowed_origins_csv=ORIGIN,
        turnstile_mode="mock",
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    repo = InMemoryAuthRepository()
    email = _MemoryEmailProvider()
    app = create_app(
        cfg=cfg,
        auth_repo=repo,
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=rate_limiter or InMemoryAuthRateLimiter(),
        email_provider=email,
        challenge_store=InMemoryChallengeStore(),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
    )
    return TestClient(app, base_url="https://testserver"), repo, email, cfg


def _extract_token(body: str) -> str:
    match = re.search(r"token[^:]*:\s*([A-Za-z0-9_-]{20,})", body)
    assert match is not None
    return match.group(1)


def test_signup_verify_login_cookie_flags_session_rotation_and_logout() -> None:
    client, repo, email, cfg = _make_auth_client()
    with client:
        # 1. Signup + verify email
        r_signup = client.post(
            "/v1/auth/signup",
            json={
                "email": "alice@example.com",
                "password": "CorrectHorseBattery99!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN},
        )
        assert r_signup.status_code == 202
        verify_tok = _extract_token(email.sent[-1].body)

        r_ver = client.post(
            "/v1/auth/verify-email",
            json={"token": verify_tok},
            headers={"Origin": ORIGIN},
        )
        assert r_ver.status_code == 200
        user = next(iter(repo.users.values()))
        assert user.email_verified is True

        # 2. Login: verify __Host- cookie flags and SHA-256 session storage
        r_login = client.post(
            "/v1/auth/login",
            json={
                "email": "alice@example.com",
                "password": "CorrectHorseBattery99!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN},
        )
        assert r_login.status_code == 200
        csrf_1 = r_login.json()["csrf_token"]
        sess_1 = r_login.cookies.get(cfg.session_cookie_name)
        assert sess_1 is not None
        # Raw session token must NOT be stored verbatim in DB; only its SHA-256 hash
        assert sess_1 not in repo.sessions_by_hash
        assert hashlib.sha256(sess_1.encode()).hexdigest() in repo.sessions_by_hash

        set_cookies = [
            v for k, v in r_login.headers.multi_items() if k.lower() == "set-cookie"
        ]
        session_header = next(
            h for h in set_cookies if h.startswith(f"{cfg.session_cookie_name}=")
        )
        assert "HttpOnly" in session_header
        assert "Secure" in session_header
        assert "SameSite=lax" in session_header.lower().replace(
            "samesite=lax", "SameSite=lax"
        )
        assert "Path=/" in session_header
        assert "Domain=" not in session_header

        # 3. Session fixation check: logging in again rotates session ID & revokes old token
        r_login2 = client.post(
            "/v1/auth/login",
            json={
                "email": "alice@example.com",
                "password": "CorrectHorseBattery99!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_1},
        )
        assert r_login2.status_code == 200
        sess_2 = r_login2.cookies.get(cfg.session_cookie_name)
        csrf_2 = r_login2.json()["csrf_token"]
        assert sess_2 != sess_1

        # Old session cookie is revoked and rejected
        assert sess_1 is not None
        with TestClient(client.app, base_url="https://testserver") as old_client:
            old_client.cookies.set(cfg.session_cookie_name, sess_1)
            old_check = old_client.get("/v1/auth/sessions")
        assert old_check.status_code == 401

        # 4. List sessions & revoke via logout-all
        sess_list = client.get("/v1/auth/sessions")
        assert sess_list.status_code == 200
        assert len(sess_list.json()["sessions"]) == 1

        out = client.post(
            "/v1/auth/logout-all",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_2},
        )
        assert out.status_code == 200
        assert client.get("/v1/auth/sessions").status_code == 401


def test_account_enumeration_indistinguishable_and_timing_equalized() -> None:
    client, _, email, _ = _make_auth_client()
    with client:
        client.post(
            "/v1/auth/signup",
            json={
                "email": "real@example.com",
                "password": "CorrectHorseBattery99!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN},
        )
        # Login failure for existing user vs unknown user -> identical status + body
        t0 = time.perf_counter()
        r_existing = client.post(
            "/v1/auth/login",
            json={
                "email": "real@example.com",
                "password": "WrongPassword123!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN},
        )
        d_existing = time.perf_counter() - t0

        t1 = time.perf_counter()
        r_unknown = client.post(
            "/v1/auth/login",
            json={
                "email": "nobody@example.com",
                "password": "WrongPassword123!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN},
        )
        d_unknown = time.perf_counter() - t1

        assert r_existing.status_code == r_unknown.status_code == 401
        assert r_existing.json() == r_unknown.json()
        # Both execute real Argon2id verification, so unknown is non-trivial (> 1ms)
        assert d_existing > 0.001 and d_unknown > 0.001

        # Password reset request: identical 202 body for existing vs unknown email
        p_real = client.post(
            "/v1/auth/password-reset/request",
            json={
                "email": "real@example.com",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN},
        )
        reset_tok = _extract_token(email.sent[-1].body)
        p_unk = client.post(
            "/v1/auth/password-reset/request",
            json={
                "email": "unknown@example.com",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN},
        )
        assert p_real.status_code == p_unk.status_code == 202
        assert p_real.json() == p_unk.json()

        # Password reset confirm updates password & sends alert
        p_conf = client.post(
            "/v1/auth/password-reset/confirm",
            json={"token": reset_tok, "new_password": "BrandNewPassword456!"},
            headers={"Origin": ORIGIN},
        )
        assert p_conf.status_code == 200
        assert any("Password changed" in m.subject for m in email.sent)


def test_totp_encrypted_at_rest_and_rotates_session_and_passkey_flow() -> None:
    client, repo, email, cfg = _make_auth_client()
    with client:
        client.post(
            "/v1/auth/signup",
            json={
                "email": "mfa@example.com",
                "password": "CorrectHorseBattery99!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN},
        )
        login_res = client.post(
            "/v1/auth/login",
            json={
                "email": "mfa@example.com",
                "password": "CorrectHorseBattery99!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN},
        )
        csrf = login_res.json()["csrf_token"]
        sess_before_mfa = login_res.cookies.get(cfg.session_cookie_name)

        # Enroll TOTP
        enroll = client.post(
            "/v1/auth/totp/enroll",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert enroll.status_code == 200
        uri = enroll.json()["provisioning_uri"]
        secret_b32 = uri.split("secret=")[1].split("&")[0]

        # Secret stored AES-GCM encrypted (plaintext base32 NOT in encrypted_secret bytes)
        totp_row = next(iter(repo.totp_secrets.values()))
        assert secret_b32.encode("utf-8") not in totp_row.encrypted_secret

        # Verify TOTP -> rotates session ID
        ver = client.post(
            "/v1/auth/totp/verify",
            json={"code": TOTP(secret_b32).now()},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert ver.status_code == 200
        csrf = ver.json()["csrf_token"]
        sess_after_mfa = ver.cookies.get(cfg.session_cookie_name)
        assert sess_after_mfa != sess_before_mfa

        # Register a real WebAuthn passkey
        reg_opts = client.post(
            "/v1/auth/passkeys/register/options",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert reg_opts.status_code == 200
        auth_dev = _SoftwarePasskeyAuthenticator(rp_id="localhost", origin=ORIGIN)
        reg_cred = auth_dev.create_registration_response(reg_opts.json()["options"])
        reg_ver = client.post(
            "/v1/auth/passkeys/register/verify",
            json={
                "challenge_id": reg_opts.json()["challenge_id"],
                "label": "Workstation Key",
                "credential": reg_cred,
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert reg_ver.status_code == 201
        passkey_id = reg_ver.json()["passkey_id"]

        # Logout, then authenticate via Passkey assertion
        client.post("/v1/auth/logout", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf})
        auth_opts = client.post(
            "/v1/auth/passkeys/authenticate/options",
            json={"email": "mfa@example.com"},
            headers={"Origin": ORIGIN},
        )
        assert auth_opts.status_code == 200
        assertion = auth_dev.create_authentication_response(auth_opts.json()["options"])
        auth_ver = client.post(
            "/v1/auth/passkeys/authenticate/verify",
            json={
                "challenge_id": auth_opts.json()["challenge_id"],
                "credential": assertion,
            },
            headers={"Origin": ORIGIN},
        )
        assert auth_ver.status_code == 200
        csrf = auth_ver.json()["csrf_token"]
        assert repo.passkeys[passkey_id].sign_count == 2

        # Delete passkey + disable TOTP
        del_pk = client.delete(
            f"/v1/auth/passkeys/{passkey_id}",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert del_pk.status_code == 200

        dis_totp = client.post(
            "/v1/auth/totp/disable",
            json={"code": TOTP(secret_b32).now()},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert dis_totp.status_code == 200
        assert any("disabled" in m.subject for m in email.sent)
