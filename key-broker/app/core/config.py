"""Configuration for Trust Zone 4 (Isolated Key Broker)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


@dataclass(frozen=True)
class KeyRef:
    """Identifies a KMS root key and its logical integer key_version."""

    kms_key_id: str
    key_version: int


class BrokerSettings(BaseSettings):
    """Runtime settings for the internal-only Key Broker."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "velqora-key-broker"
    app_env: str = "local"
    app_version: str = "0.1.0-sprint1"
    log_level: str = "INFO"

    broker_database_url: str = (
        "postgresql+asyncpg://broker_role:CHANGE_ME_LOCAL_ONLY@localhost:5432/velqora"
    )
    redis_url: str = "redis://localhost:6379/1"

    kms_provider: Literal["local", "aws"] = "local"
    kms_region: str = "us-east-1"
    local_kms_endpoint_url: str = "http://localhost:8080"
    kms_current_key_version: int = 1
    kms_key_versions_json: str = '{"1":"alias/velqora-root-v1","2":"alias/velqora-root-v2"}'

    service_auth_public_key: str = ""
    key_broker_kill_switch: bool = False

    decrypt_rate_window_seconds: int = 60
    decrypt_rate_user_threshold: int = 30
    decrypt_rate_global_threshold: int = 300
    alert_webhook_url: str = ""

    def parsed_key_versions(self) -> dict[int, str]:
        raw = json.loads(self.kms_key_versions_json)
        return {int(k): str(v) for k, v in raw.items()}

    def get_key_ref(self, version: int | None = None) -> KeyRef:
        target_version = self.kms_current_key_version if version is None else version
        mapping = self.parsed_key_versions()
        if target_version not in mapping:
            raise ValueError(f"Unknown KMS key_version: {target_version}")
        return KeyRef(kms_key_id=mapping[target_version], key_version=target_version)


settings = BrokerSettings()
