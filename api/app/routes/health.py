"""Health and configuration endpoints matching docs/openapi/v1.yaml."""

from __future__ import annotations

from fastapi import APIRouter

from app.core.config import settings
from app.core.feature_flags import load_feature_flags

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    """Return Gateway health and Trust Zone metadata."""
    return {
        "status": "ok",
        "service": settings.app_name,
        "version": settings.app_version,
        "trust_zone": "zone_3_core_gateway",
    }


@router.get("/v1/config/flags")
async def get_feature_flags() -> dict[str, object]:
    """Return active agent, platform, and provider kill-switch flags."""
    return load_feature_flags()
