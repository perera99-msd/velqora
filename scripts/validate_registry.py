"""Strict validation gate for registry/models.json and registry/egress-allowlist.json.

Used by `make validate-registry`, `.github/workflows/ci.yml`, and
`.github/workflows/registry-validate.yml` so local and CI checks are identical.
"""

from __future__ import annotations

import json
import sys
import urllib.parse
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY_DIR = REPO_ROOT / "registry"

RETIRED_PROVIDER_SLUGS = frozenset(
    {
        "github-models",
        "cerebras",
        "huggingface-inference",
        "hume-ai",
        "sambanova",
        "mistral",
    }
)


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_registry(registry_dir: Path = REGISTRY_DIR) -> list[str]:
    """Return a list of validation errors (empty when the registry is valid)."""
    errors: list[str] = []

    models = _load(registry_dir / "models.json")
    egress = _load(registry_dir / "egress-allowlist.json")
    flags = _load(registry_dir / "feature-flags.json")

    for schema_name, document in (
        ("models.schema.json", models),
        ("egress-allowlist.schema.json", egress),
    ):
        validator = Draft202012Validator(_load(registry_dir / "schema" / schema_name))
        for err in validator.iter_errors(document):
            location = "/".join(str(p) for p in err.absolute_path) or "<root>"
            errors.append(f"{schema_name}: {location}: {err.message}")

    allowed_hosts = {item["hostname"] for item in egress.get("allowed_hosts", [])}
    blocked_hosts = {
        host
        for item in egress.get("blocked_retired_providers", [])
        for host in item.get("blocked_hosts", [])
    }

    seen_ids: set[str] = set()
    for provider in models.get("providers", []):
        pid = provider.get("provider_id", "<missing>")
        if pid in seen_ids:
            errors.append(f"Duplicate provider_id: {pid}")
        seen_ids.add(pid)

        if any(slug in pid for slug in RETIRED_PROVIDER_SLUGS):
            errors.append(f"Retired/excluded provider present: {pid}")

        parsed = urllib.parse.urlparse(provider.get("base_url", ""))
        if parsed.scheme != "https":
            errors.append(f"{pid}: base_url must use https://")
        if parsed.hostname not in allowed_hosts:
            errors.append(
                f"{pid}: host {parsed.hostname} missing from egress-allowlist.json"
            )
        if parsed.hostname in blocked_hosts:
            errors.append(f"{pid}: host {parsed.hostname} is a blocked retired host")

    kill_switch_ids = set(flags.get("provider_kill_switches", {}))
    if kill_switch_ids != seen_ids:
        missing = sorted(seen_ids - kill_switch_ids)
        extra = sorted(kill_switch_ids - seen_ids)
        errors.append(
            f"feature-flags.json kill-switch mismatch: missing={missing} extra={extra}"
        )

    return errors


def main() -> int:
    errors = validate_registry()
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    models = _load(REGISTRY_DIR / "models.json")
    print(f"Registry OK: {len(models['providers'])} providers validated.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
