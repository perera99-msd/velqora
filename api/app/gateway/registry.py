"""Validated registry & egress allowlist loader for Trust Zone 3."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


@dataclass(frozen=True)
class ProviderMetadata:
    """Provider record extracted from validated registry/models.json."""

    provider_id: str
    display_name: str
    tier: str
    region: str
    base_url: str
    adapter: str
    zero_key_pool: bool
    paid_only: bool
    privacy_and_terms: dict[str, Any]
    rate_limits: dict[str, Any]
    models: tuple[dict[str, Any], ...]


def resolve_registry_dir(registry_dir: Path | None = None) -> Path:
    """Resolve registry directory across cwd=api/, cwd=repo_root/, or container /registry."""
    candidates: list[Path] = []
    if registry_dir is not None:
        candidates.append(registry_dir)
    candidates.extend(
        [
            Path("registry"),
            Path("../registry"),
            Path(__file__).resolve().parents[3] / "registry",
            Path("/registry"),
        ]
    )
    for cand in candidates:
        if (cand / "models.json").is_file():
            return cand
    return registry_dir or Path("registry")


def load_model_registry(registry_dir: Path | None = None) -> dict[str, Any]:
    """Load the signed provider & model catalog from registry/models.json."""
    base = resolve_registry_dir(registry_dir)
    raw: dict[str, Any] = json.loads((base / "models.json").read_text(encoding="utf-8"))
    return raw


def load_egress_allowlist(registry_dir: Path | None = None) -> dict[str, Any]:
    """Load allowed and explicitly retired hosts from registry/egress-allowlist.json."""
    base = resolve_registry_dir(registry_dir)
    raw: dict[str, Any] = json.loads((base / "egress-allowlist.json").read_text(encoding="utf-8"))
    return raw


def get_provider_catalog_map(registry_dir: Path | None = None) -> dict[str, ProviderMetadata]:
    """Return provider_id -> ProviderMetadata mapping from registry/models.json."""
    data = load_model_registry(registry_dir)
    mapping: dict[str, ProviderMetadata] = {}
    for item in data.get("providers", []):
        pid = str(item["provider_id"]).strip()
        mapping[pid] = ProviderMetadata(
            provider_id=pid,
            display_name=str(item.get("display_name", pid)),
            tier=str(item.get("tier", "tier_2")),
            region=str(item.get("region", "Global")),
            base_url=str(item["base_url"]).rstrip("/"),
            adapter=str(item["adapter"]),
            zero_key_pool=bool(item.get("zero_key_pool", False)),
            paid_only=bool(item.get("paid_only", False)),
            privacy_and_terms=dict(item.get("privacy_and_terms", {})),
            rate_limits=dict(item.get("rate_limits", {})),
            models=tuple(dict(m) for m in item.get("models", [])),
        )
    return mapping


def build_provider_host_allowlist(
    registry_dir: Path | None = None,
) -> tuple[dict[str, frozenset[str]], frozenset[str]]:
    """Return (provider_id -> allowed hostnames, retired blocked hostnames)."""
    registry = load_model_registry(registry_dir)
    allowlist = load_egress_allowlist(registry_dir)

    blocked: set[str] = set()
    for retired in allowlist.get("blocked_retired_providers", []):
        for host in retired.get("blocked_hosts", []):
            blocked.add(str(host).strip().lower())

    per_provider: dict[str, set[str]] = {}
    for item in registry.get("providers", []):
        pid = str(item["provider_id"]).strip()
        parsed = urlsplit(str(item["base_url"]).strip())
        if parsed.scheme == "https" and parsed.hostname:
            host = parsed.hostname.lower()
            if host not in blocked:
                per_provider.setdefault(pid, set()).add(host)

    for entry in allowlist.get("allowed_hosts", []):
        host = str(entry["hostname"]).strip().lower()
        if host in blocked:
            continue
        for pid in entry.get("provider_ids", []):
            per_provider.setdefault(str(pid).strip(), set()).add(host)

    frozen = {pid: frozenset(hosts) for pid, hosts in per_provider.items()}
    return frozen, frozenset(blocked)


def build_provider_terms(
    privacy_and_terms: dict[str, Any],
    rate_limits: dict[str, Any],
) -> dict[str, Any]:
    """Normalize provider-term badges from registry/models.json for API and UI exposure."""
    trains = bool(privacy_and_terms.get("trains_on_free_data", False))
    zero_training = bool(privacy_and_terms.get("zero_training_eligible", False))
    commercial_raw = str(privacy_and_terms.get("commercial_use", "upstream_varies"))
    ui_badge = str(privacy_and_terms.get("ui_badge", ""))
    quota_note = str(rate_limits.get("quota_summary", "") or ui_badge)

    if zero_training and not trains:
        training_policy = "zero_training"
    elif trains:
        training_policy = "trains_on_free_data"
    else:
        training_policy = "upstream_varies"

    commercial_ok = commercial_raw in {"commercial_ok", "paid_terms"}
    prototyping_only = commercial_raw in {"prototyping_only", "non_commercial_only"}

    return {
        "training_policy": training_policy,
        "commercial_ok": commercial_ok,
        "prototyping_only": prototyping_only,
        "quota_note": quota_note,
        "ui_badge": ui_badge,
    }
