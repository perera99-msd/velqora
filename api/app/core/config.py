"""Gateway configuration settings loaded via Pydantic Settings."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class GatewaySettings(BaseSettings):
    """Runtime settings for Trust Zone 3 (Core Gateway)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "velqora-api"
    app_env: str = "local"
    app_version: str = "0.1.0-sprint0"
    log_level: str = "INFO"
    registry_dir: Path = Path("../registry")


settings = GatewaySettings()
