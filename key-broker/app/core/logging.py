"""Structured JSON logging with mandatory secret scrubbing for Key Broker."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

from app.core.secrets import redact_sensitive


class RedactingJsonFormatter(logging.Formatter):
    """Structured JSON log formatter that scrubs all key patterns and tokens."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_sensitive(record.getMessage()),
        }
        if record.exc_info:
            payload["exception"] = redact_sensitive(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=True)


def configure_logging(level: str = "INFO") -> None:
    """Configure Key Broker logging with global secret redaction."""
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingJsonFormatter())

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(level.upper())
