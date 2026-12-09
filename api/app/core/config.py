"""Gateway configuration settings loaded via Pydantic Settings."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class GatewaySettings(BaseSettings):
    """Runtime settings for Trust Zone 3 (Core Gateway)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "velqora-api"
    app_env: str = "local"
    app_version: str = "0.1.0-sprint1"
    log_level: str = "INFO"
    registry_dir: Path = Path("../registry")

    database_url: str = "postgresql+asyncpg://web_role:CHANGE_ME_LOCAL_ONLY@localhost:5432/velqora"
    redis_url: str = "redis://localhost:6379/0"

    key_broker_url: str = "http://localhost:8010"
    service_auth_private_key: str = ""
    mock_provider_url: str = "http://localhost:8090"
    egress_connect_timeout_seconds: float = 5.0
    egress_read_timeout_seconds: float = 30.0
    egress_total_timeout_seconds: float = 45.0
    key_test_timeout_seconds: float = 5.0
    key_test_rate_limit_window_seconds: int = 60
    key_test_rate_limit_user_max: int = 5
    key_test_rate_limit_ip_max: int = 10

    chat_rate_limit_window_seconds: int = 60
    chat_rate_limit_user_max: int = 30
    chat_rate_limit_ip_max: int = 60
    chat_max_failover_attempts: int = 3
    circuit_breaker_default_cooldown_seconds: int = 60
    circuit_breaker_failure_threshold: int = 3
    circuit_breaker_failure_window_seconds: int = 120
    circuit_breaker_open_seconds: int = 60

    session_cookie_name: str = "__Host-velqora_session"
    csrf_cookie_name: str = "__Host-velqora_csrf"
    session_idle_timeout_seconds: int = 43200
    session_absolute_timeout_seconds: int = 604800
    reauth_ttl_seconds: int = 300

    auth_totp_encryption_key: str = ""
    csrf_secret_key: str = ""
    allowed_origins_csv: str = "http://localhost:3000,https://velqora.invalid"

    turnstile_mode: Literal["cloudflare", "mock"] = "cloudflare"
    turnstile_secret_key: str = ""
    turnstile_verify_url: str = "https://challenges.cloudflare.com/turnstile/v0/siteverify"

    webauthn_rp_id: str = "localhost"
    webauthn_rp_name: str = "VELQORA"
    webauthn_origin: str = "http://localhost:3000"

    auth_rate_limit_window_seconds: int = 60
    auth_rate_limit_ip_max: int = 20
    auth_rate_limit_account_max: int = 10
    auth_lockout_threshold: int = 5
    auth_lockout_base_seconds: int = 30

    argon2_time_cost: int = 2
    argon2_memory_cost: int = 19456
    argon2_parallelism: int = 1

    email_provider: Literal["console", "mailpit"] = "console"
    mailpit_host: str = "localhost"
    mailpit_port: int = 1025
    email_from: str = "security@velqora.invalid"

    # Private Cloudflare R2 storage & ClamAV quarantine scanning (Sprint 4)
    r2_mode: Literal["memory", "s3"] = "memory"
    r2_endpoint_url: str = ""
    r2_bucket_name: str = "velqora-private-local"
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    media_default_ttl_days: int = 30
    clamav_mode: Literal["mock", "tcp"] = "mock"
    clamav_host: str = "clamav"
    clamav_port: int = 3310

    # Observability, Ops RBAC & Alerting (Sprint 6 Part B)
    ops_admin_emails_csv: str = ""
    ops_alert_webhook_url: str = ""
    ops_alert_email_to: str = ""
    ops_429_rate_alert_threshold: float = 0.5
    ops_decrypt_rate_alert_threshold: float = 120.0
    canary_degraded_latency_ms: float = 2000.0

    @property
    def ops_admin_emails(self) -> set[str]:
        return {e.strip().lower() for e in self.ops_admin_emails_csv.split(",") if e.strip()}

    @property
    def allowed_origins(self) -> set[str]:
        return {o.strip().rstrip("/") for o in self.allowed_origins_csv.split(",") if o.strip()}

    def resolve_totp_key(self) -> bytes:
        raw = self.auth_totp_encryption_key.strip()
        if raw and raw != "CHANGE_ME_LOCAL_ONLY":
            padding = "=" * (-len(raw) % 4)
            decoded = base64.urlsafe_b64decode(raw + padding)
            if len(decoded) != 32:
                raise ValueError("AUTH_TOTP_ENCRYPTION_KEY must decode to 32 bytes")
            return decoded
        if self.app_env not in {"local", "test"}:
            raise RuntimeError("AUTH_TOTP_ENCRYPTION_KEY must be set outside local/test")
        return hashlib.sha256(b"velqora-local-dev-totp-key").digest()

    def resolve_csrf_secret(self) -> bytes:
        raw = self.csrf_secret_key.strip()
        if raw and raw != "CHANGE_ME_LOCAL_ONLY":
            return raw.encode("utf-8")
        if self.app_env not in {"local", "test"}:
            raise RuntimeError("CSRF_SECRET_KEY must be set outside local/test")
        return hashlib.sha256(b"velqora-local-dev-csrf-secret").digest()


settings = GatewaySettings()
