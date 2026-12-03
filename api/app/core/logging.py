"""Global secret-redacting structured JSON logging and Sentry before_send hook."""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"gsk_[A-Za-z0-9]{12,}"),
    re.compile(r"sk-(?:proj-|or-v1-)?[A-Za-z0-9_-]{12,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"nvapi-[A-Za-z0-9_-]{12,}"),
    re.compile(r"thsk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"vq_[A-Za-z0-9_-]{12,}"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._-]+"),
    re.compile(r"(?i)(Authorization[\"']?\s*[:=]\s*[\"']?)[^\s\"',}]+"),
)


def redact_secrets(value: str) -> str:
    """Scrub known API key prefixes and Bearer/Authorization headers."""
    redacted = value
    for pattern in SECRET_PATTERNS:
        if pattern.groups:
            redacted = pattern.sub(r"\1[REDACTED_SECRET]", redacted)
        else:
            redacted = pattern.sub("[REDACTED_SECRET]", redacted)
    return redacted


def scrub_mapping(data: Any) -> Any:
    """Recursively scrub strings and sensitive keys inside telemetry/log dicts."""
    if isinstance(data, str):
        return redact_secrets(data)
    if isinstance(data, list):
        return [scrub_mapping(item) for item in data]
    if isinstance(data, dict):
        cleaned: dict[str, Any] = {}
        for k, v in data.items():
            if str(k).lower() in {"authorization", "api_key", "x-api-key", "bearer", "token"}:
                cleaned[k] = "[REDACTED_SECRET]"
            else:
                cleaned[k] = scrub_mapping(v)
        return cleaned
    return data


def sentry_before_send(event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any]:
    """Sentry before_send hook ensuring zero key material leaves the host."""
    del hint
    return scrub_mapping(event)


class RedactingJsonFormatter(logging.Formatter):
    """Structured JSON formatter applying global secret redaction."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_secrets(record.getMessage()),
        }
        if record.exc_info:
            payload["exception"] = redact_secrets(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=True)


def configure_logging(level: str = "INFO") -> None:
    """Configure root logger with secret-redacting JSON formatting."""
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingJsonFormatter())

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(level.upper())
