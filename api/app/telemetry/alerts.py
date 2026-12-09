"""AlertDispatcher for VELQORA Core Gateway (Trust Zone 3).

Supports webhook and email alert formatting with automatic secret redaction when
``429_rate_by_provider`` or ``key_broker_decrypt_rate`` exceeds configured
thresholds. All alert payloads contain zero secrets — provider IDs, reason strings,
and counts only.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import httpx

from ..core.redaction import REDACTED_PLACEHOLDER, redact_string

if TYPE_CHECKING:
    from ..core.email import EmailProvider

logger = logging.getLogger("velqora.api.alerts")

# Secret-like patterns that must never appear in alert payloads.
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"gsk_[A-Za-z0-9_-]{8,}"),
    re.compile(r"sk-(?:proj-|or-v1-|ant-)?[A-Za-z0-9_-]{8,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{12,}"),
    re.compile(r"nvapi-[A-Za-z0-9_-]{8,}"),
    re.compile(r"thsk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"vq_[A-Za-z0-9_-]{8,}"),
    re.compile(r"uah_[A-Za-z0-9_-]+"),
    re.compile(r"(?i)Bearer\s+[A-Za-z0-9._~+/=-]+"),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
)


@dataclass(frozen=True)
class Alert:
    """Structured alert record (zero secrets)."""

    alert_type: str
    severity: str
    provider_id: str | None
    metric_name: str
    current_value: float
    threshold: float
    window_seconds: int
    request_id: str | None
    occurred_at: str
    details: dict[str, Any]


class AlertDispatcher:
    """Dispatches alerts via webhook and/or email with automatic secret redaction.

    All payload fields are scrubbed through :func:`redact_string` and additional
    secret-pattern regexes to guarantee zero key material leaves the host.
    """

    def __init__(
        self,
        *,
        webhook_url: str | None = None,
        email_provider: EmailProvider | None = None,
        alert_email_to: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._webhook_url = webhook_url
        self._email_provider = email_provider
        self._alert_email_to = alert_email_to
        self._http_client = http_client
        self._recent_alerts: list[dict[str, Any]] = []

    def list_active_alerts(self) -> list[dict[str, Any]]:
        """Return retained redacted alert records for /v1/ops/telemetry."""
        return list(self._recent_alerts[-50:])

    # -- public API ---------------------------------------------------------

    async def dispatch(
        self,
        *,
        alert_type: str,
        severity: str,
        provider_id: str | None,
        metric_name: str,
        current_value: float,
        threshold: float,
        window_seconds: int,
        request_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Emit an alert through all configured sinks with secret redaction."""
        alert = Alert(
            alert_type=self._redact_string(alert_type),
            severity=self._redact_string(severity),
            provider_id=self._redact_string(provider_id) if provider_id else None,
            metric_name=self._redact_string(metric_name),
            current_value=current_value,
            threshold=threshold,
            window_seconds=window_seconds,
            request_id=self._redact_string(request_id) if request_id else None,
            occurred_at=datetime.now(UTC).isoformat(),
            details=self._redact_dict(details or {}),
        )
        self._recent_alerts.append(asdict(alert))
        if len(self._recent_alerts) > 100:
            del self._recent_alerts[:-100]
        payload = self._format_webhook_payload(alert)
        await self._emit_webhook(payload)
        await self._emit_email(alert)

    async def dispatch_rate_breach(
        self,
        *,
        metric_name: str,
        provider_id: str | None,
        current_rate: float,
        threshold: float,
        window_seconds: int,
        request_id: str | None = None,
    ) -> None:
        """Convenience: dispatch a rate-breach alert (429 or decrypt rate)."""
        severity = "critical" if current_rate >= threshold * 2 else "warning"
        await self.dispatch(
            alert_type="rate_threshold_breach",
            severity=severity,
            provider_id=provider_id,
            metric_name=metric_name,
            current_value=current_rate,
            threshold=threshold,
            window_seconds=window_seconds,
            request_id=request_id,
            details={"breach_type": "rate_exceeded"},
        )

    async def dispatch_canary_degradation(
        self,
        *,
        provider_id: str,
        model_id: str,
        status: str,
        reason: str,
        request_id: str | None = None,
    ) -> None:
        """Convenience: dispatch a canary provider degradation/deprecation alert."""
        await self.dispatch(
            alert_type="canary_provider_degradation",
            severity="critical" if status == "outage" else "warning",
            provider_id=provider_id,
            metric_name="canary_model_health",
            current_value=1.0,
            threshold=0.0,
            window_seconds=0,
            request_id=request_id,
            details={
                "model_id": model_id,
                "status": status,
                "reason": reason,
                "tier_1_or_2": True,
            },
        )

    # -- formatting ---------------------------------------------------------

    def _format_webhook_payload(self, alert: Alert) -> dict[str, Any]:
        """Build a webhook JSON payload (zero secrets)."""
        return {
            "alert": asdict(alert),
            "service": "velqora-api",
            "trust_zone": "zone_3_core_gateway",
        }

    def _format_email_subject(self, alert: Alert) -> str:
        provider = alert.provider_id or "global"
        return f"[VELQORA] {alert.severity.upper()}: {alert.alert_type} on {provider}"

    def _format_email_body(self, alert: Alert) -> str:
        lines = [
            "VELQORA Gateway Alert",
            f"Type: {alert.alert_type}",
            f"Severity: {alert.severity}",
            f"Provider: {alert.provider_id or 'N/A'}",
            f"Metric: {alert.metric_name}",
            f"Current value: {alert.current_value}",
            f"Threshold: {alert.threshold}",
            f"Window (s): {alert.window_seconds}",
            f"Request ID: {alert.request_id or 'N/A'}",
            f"Occurred at: {alert.occurred_at}",
            "",
            "Details:",
            json.dumps(alert.details, indent=2, ensure_ascii=True),
        ]
        return "\n".join(lines)

    # -- delivery -----------------------------------------------------------

    async def _emit_webhook(self, payload: dict[str, Any]) -> None:
        if not self._webhook_url:
            return
        client = self._http_client or httpx.AsyncClient(timeout=3.0)
        try:
            await client.post(self._webhook_url, json=self._redact_dict(payload))
        except Exception:
            logger.warning("Failed to deliver alert webhook", exc_info=True)
        finally:
            if self._http_client is None:
                await client.aclose()

    async def _emit_email(self, alert: Alert) -> None:
        if not self._email_provider or not self._alert_email_to:
            return
        try:
            from ..core.email import EmailMessage

            await self._email_provider.send(
                EmailMessage(
                    to=self._alert_email_to,
                    subject=self._format_email_subject(alert),
                    body=self._format_email_body(alert),
                )
            )
        except Exception:
            logger.warning("Failed to deliver alert email", exc_info=True)

    # -- redaction ----------------------------------------------------------

    @staticmethod
    def _redact_dict(data: Any) -> Any:
        """Recursively redact secret-like strings from any JSON structure."""
        if isinstance(data, str):
            return AlertDispatcher._redact_string(data)
        if isinstance(data, list):
            return [AlertDispatcher._redact_dict(item) for item in data]
        if isinstance(data, tuple):
            return tuple(AlertDispatcher._redact_dict(item) for item in data)
        if isinstance(data, dict):
            return {k: AlertDispatcher._redact_dict(v) for k, v in data.items()}
        return data

    @staticmethod
    def _redact_string(value: str) -> str:
        redacted = redact_string(value)
        for pattern in _SECRET_PATTERNS:
            redacted = pattern.sub(REDACTED_PLACEHOLDER, redacted)
        return redacted


__all__ = [
    "Alert",
    "AlertDispatcher",
]
