"""Configuration for Trust Zone 4 (Isolated Key Broker)."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class BrokerSettings(BaseSettings):
    """Runtime settings for the internal-only Key Broker."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "velqora-key-broker"
    app_env: str = "local"
    app_version: str = "0.1.0-sprint0"
    key_broker_internal_token: str = ""
    key_broker_kill_switch: bool = False
    kms_key_uri: str = "local-dev-kms://CHANGE_ME_LOCAL_ONLY"


settings = BrokerSettings()
