"""Independent secret-redaction module for VELQORA Isolated Key Broker (Trust Zone 4).

Maintained independently from api/ with zero cross-service runtime imports.
All redaction rules are verified against tests/security/redaction_vectors.json.
"""

from __future__ import annotations

import re
from typing import Any

REDACTED_PLACEHOLDER = "[REDACTED]"

# Prefixed API keys, Bearer tokens, sensitive headers, and inline secret assignments.
SECRET_STRING_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"gsk_[A-Za-z0-9_-]{8,}"),
    re.compile(r"sk-(?:proj-|or-v1-|ant-)?[A-Za-z0-9_-]{8,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{12,}"),
    re.compile(r"nvapi-[A-Za-z0-9_-]{8,}"),
    re.compile(r"thsk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"vq_[A-Za-z0-9_-]{8,}"),
    re.compile(r"uah_[A-Za-z0-9_-]+"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)((?:Authorization|Set-Cookie|Cookie)\s*[:=]\s*[\"']?)([^\r\n\"',}]+)"),
    re.compile(
        r"(?i)([\"']?(?:api_?key|access_token|refresh_token|client_secret|"
        r"private_key|totp_secret|password|secret|token)[\"']?\s*[:=]\s*[\"']?)"
        r"([^\s\"',}&;\r\n]+)"
    ),
)

SENSITIVE_HEADER_NAMES: frozenset[str] = frozenset(
    {
        "authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "x-reauth-token",
        "x-csrf-token",
    }
)

SENSITIVE_KEY_TOKENS: tuple[str, ...] = (
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "password",
    "secret",
    "token",
    "key",
    "plaintext",
)

# Non-secret structural metadata keys that contain 'key' or 'token' in their name.
SAFE_METADATA_KEYS: frozenset[str] = frozenset(
    {
        "key_id",
        "virtual_key_id",
        "key_version",
        "dek_version",
        "passkey_id",
        "public_key",
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "max_tokens",
    }
)


def is_sensitive_key(key_name: str) -> bool:
    """Return True when a dict/header/field name should have its value redacted."""
    lowered = key_name.strip().lower()
    if lowered in SENSITIVE_HEADER_NAMES:
        return True
    if lowered in SAFE_METADATA_KEYS:
        return False
    return any(tok in lowered for tok in SENSITIVE_KEY_TOKENS)


def redact_string(value: str) -> str:
    """Scrub known API key prefixes, Bearer tokens, sensitive headers, and inline secrets."""
    redacted = value
    for pattern in SECRET_STRING_PATTERNS:
        if pattern.groups >= 1:
            redacted = pattern.sub(rf"\1{REDACTED_PLACEHOLDER}", redacted)
        else:
            redacted = pattern.sub(REDACTED_PLACEHOLDER, redacted)
    return redacted


def redact_value(data: Any) -> Any:
    """Recursively redact strings, mappings, lists, tuples, and error payloads."""
    if isinstance(data, str):
        return redact_string(data)
    if isinstance(data, bytes):
        return redact_string(data.decode("utf-8", errors="replace"))
    if isinstance(data, list):
        return [redact_value(item) for item in data]
    if isinstance(data, tuple):
        return tuple(redact_value(item) for item in data)
    if isinstance(data, dict):
        cleaned: dict[Any, Any] = {}
        for k, v in data.items():
            key_str = str(k)
            if is_sensitive_key(key_str):
                cleaned[k] = REDACTED_PLACEHOLDER
            else:
                cleaned[k] = redact_value(v)
        return cleaned
    return data


def redact_headers(headers: dict[str, str]) -> dict[str, str]:
    """Redact sensitive HTTP headers case-insensitively and scrub values of remaining headers."""
    out: dict[str, str] = {}
    for k, v in headers.items():
        if is_sensitive_key(k):
            out[k] = REDACTED_PLACEHOLDER
        else:
            out[k] = redact_string(str(v))
    return out


def scrub_sentry_event(event: dict[str, Any], hint: dict[str, Any] | None = None) -> dict[str, Any]:
    """Sentry before_send hook scrubbing messages, tags, contexts, breadcrumbs, and frame locals."""
    del hint
    scrubbed: dict[str, Any] = redact_value(event)
    exc_section = scrubbed.get("exception")
    if isinstance(exc_section, dict):
        values = exc_section.get("values")
        if isinstance(values, list):
            for exc_item in values:
                if not isinstance(exc_item, dict):
                    continue
                stacktrace = exc_item.get("stacktrace")
                if not isinstance(stacktrace, dict):
                    continue
                frames = stacktrace.get("frames")
                if not isinstance(frames, list):
                    continue
                for frame in frames:
                    if isinstance(frame, dict) and "vars" in frame:
                        frame.pop("vars", None)
    return scrubbed
