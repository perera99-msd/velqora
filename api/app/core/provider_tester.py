"""ProviderTester interface and HTTP implementation for POST /v1/keys/{key_id}/test.

In `local` and `test` environments, all verification requests route strictly to
`mock-server` so unit and CI tests never make live external provider calls.
Raw upstream bodies and plaintext keys are NEVER returned, logged, or re-raised.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

import httpx

from ..gateway.egress import EgressGuard, EgressViolationError
from ..gateway.registry import get_provider_catalog_map

TestOutcome = Literal["ok", "invalid", "rate_limited", "provider_error", "timeout"]

OUTCOME_MESSAGES: dict[TestOutcome, str] = {
    "ok": "Provider key verified successfully.",
    "invalid": "Provider rejected the API key as invalid or unauthorized.",
    "rate_limited": "Provider rate limit reached during verification; try again shortly.",
    "provider_error": "Provider returned an unexpected error during verification.",
    "timeout": "Provider verification request timed out.",
}


@dataclass(frozen=True)
class KeyTestResult:
    """Normalized key verification outcome containing zero raw upstream content."""

    outcome: TestOutcome
    message: str


class ProviderTester(Protocol):
    """Interface for performing a single, zero-retention key connectivity check."""

    async def test_key(
        self,
        *,
        provider_id: str,
        api_key: str,
        request_id: str,
    ) -> KeyTestResult: ...


def _load_registry_base_urls(registry_dir: Path) -> dict[str, str]:
    try:
        catalog = get_provider_catalog_map(registry_dir)
    except (OSError, ValueError):
        return {}
    return {
        pid: meta.base_url for pid, meta in catalog.items() if meta.base_url.startswith("https://")
    }


def _zero_bytearray(buf: bytearray) -> None:
    for idx in range(len(buf)):
        buf[idx] = 0
    buf.clear()


class HttpProviderTester:
    """HTTP-backed ProviderTester routing to mock-server in local/test environments."""

    def __init__(
        self,
        *,
        app_env: str,
        mock_provider_url: str,
        registry_dir: Path,
        timeout_seconds: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
        mock_scenario_header: str | None = None,
    ) -> None:
        self._app_env = app_env.strip().lower()
        self._mock_url = mock_provider_url.rstrip("/")
        self._registry_urls = _load_registry_base_urls(registry_dir)
        self._timeout_seconds = timeout_seconds
        self._transport = transport
        self._mock_scenario_header = mock_scenario_header
        self._egress = EgressGuard(
            app_env=self._app_env,
            registry_dir=registry_dir,
            mock_provider_url=self._mock_url,
            connect_timeout=timeout_seconds,
            read_timeout=timeout_seconds,
            total_timeout=timeout_seconds,
        )

    def _resolve_target_url(self, provider_id: str) -> str | None:
        if self._app_env in {"local", "test"}:
            return f"{self._mock_url}/v1/models"
        base = self._registry_urls.get(provider_id)
        if not base or not base.startswith("https://"):
            return None
        return f"{base}/models"

    async def test_key(
        self,
        *,
        provider_id: str,
        api_key: str,
        request_id: str,
    ) -> KeyTestResult:
        target_url = self._resolve_target_url(provider_id)
        if target_url is None:
            return KeyTestResult("provider_error", OUTCOME_MESSAGES["provider_error"])

        # Hold plaintext in an explicit mutable buffer so it is zero-filled on exit.
        key_buf = bytearray(api_key.encode("utf-8"))
        headers: dict[str, str] = {}
        try:
            validated = self._egress.validate_outbound_url(
                provider_id=provider_id,
                url=target_url,
            )
            headers = {
                "Authorization": f"Bearer {key_buf.decode('utf-8')}",
                "X-Request-Id": request_id,
                "Accept": "application/json",
            }
            if self._mock_scenario_header:
                headers["X-Mock-Scenario"] = self._mock_scenario_header

            async with self._egress.build_client(transport=self._transport) as client:
                resp = await client.get(validated.url, headers=headers)
            self._egress.assert_not_redirect(resp)
        except EgressViolationError:
            return KeyTestResult("provider_error", OUTCOME_MESSAGES["provider_error"])
        except httpx.TimeoutException:
            return KeyTestResult("timeout", OUTCOME_MESSAGES["timeout"])
        except Exception:
            return KeyTestResult("provider_error", OUTCOME_MESSAGES["provider_error"])
        finally:
            headers.clear()
            _zero_bytearray(key_buf)

        status_code = resp.status_code
        if status_code in {401, 403}:
            return KeyTestResult("invalid", OUTCOME_MESSAGES["invalid"])
        if status_code == 429:
            return KeyTestResult("rate_limited", OUTCOME_MESSAGES["rate_limited"])
        if 200 <= status_code < 300:
            try:
                resp.json()
            except ValueError:
                return KeyTestResult("provider_error", OUTCOME_MESSAGES["provider_error"])
            return KeyTestResult("ok", OUTCOME_MESSAGES["ok"])
        return KeyTestResult("provider_error", OUTCOME_MESSAGES["provider_error"])
