"""Feature-flag loader backed by registry/feature-flags.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.core.config import settings


def load_feature_flags(registry_dir: Path | None = None) -> dict[str, Any]:
    """Load granular per-agent, platform, and provider kill-switch flags."""
    base_dir = registry_dir or settings.registry_dir
    flags_path = base_dir / "feature-flags.json"
    if not flags_path.exists():
        return {
            "schema_version": "1.0.0",
            "agents": {},
            "platform": {},
            "provider_kill_switches": {},
        }
    return json.loads(flags_path.read_text(encoding="utf-8"))
