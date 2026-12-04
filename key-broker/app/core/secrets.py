"""Plaintext secret wrappers and log/telemetry redaction primitives.

Any SecretBytes / SecretStr instance returns ``[REDACTED]`` on ``str()``,
``repr()``, and ``format()`` so accidental logging or exception formatting
cannot leak key material.
"""

from __future__ import annotations

import hmac
import re
from typing import Any

from pydantic import GetCoreSchemaHandler
from pydantic_core import CoreSchema, core_schema

REDACTED_PLACEHOLDER = "[REDACTED]"

SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"gsk_[A-Za-z0-9_-]{8,}"),
    re.compile(r"sk-(?:proj-|or-v1-)?[A-Za-z0-9_-]{8,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{12,}"),
    re.compile(r"nvapi-[A-Za-z0-9_-]{8,}"),
    re.compile(r"thsk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"vq_[A-Za-z0-9_-]{8,}"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._-]+"),
    re.compile(r"(?i)(Authorization[\"']?\s*[:=]\s*[\"']?)[^\s\"',}]+"),
)


def redact_sensitive(value: str) -> str:
    """Scrub known API key patterns and Authorization/Bearer tokens from strings."""
    redacted = value
    for pattern in SECRET_PATTERNS:
        if pattern.groups:
            redacted = pattern.sub(rf"\1{REDACTED_PLACEHOLDER}", redacted)
        else:
            redacted = pattern.sub(REDACTED_PLACEHOLDER, redacted)
    return redacted


class SecretBytes:
    """Immutable-interface byte secret wrapper whose str/repr is always '[REDACTED]'."""

    __slots__ = ("_value",)

    def __init__(self, value: bytes) -> None:
        if not isinstance(value, (bytes, bytearray)):
            raise TypeError("SecretBytes requires bytes")
        self._value = bytearray(value)

    def get_secret_bytes(self) -> bytes:
        return bytes(self._value)

    def clear(self) -> None:
        """Overwrite backing buffer with zeroes and release reference."""
        for i in range(len(self._value)):
            self._value[i] = 0
        self._value.clear()

    def __len__(self) -> int:
        return len(self._value)

    def __bool__(self) -> bool:
        return len(self._value) > 0

    def __str__(self) -> str:
        return REDACTED_PLACEHOLDER

    def __repr__(self) -> str:
        return REDACTED_PLACEHOLDER

    def __format__(self, format_spec: str) -> str:
        del format_spec
        return REDACTED_PLACEHOLDER

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SecretBytes):
            return False
        return hmac.compare_digest(self._value, other._value)


class SecretStr:
    """String secret wrapper whose str/repr/format is always '[REDACTED]'."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        if not isinstance(value, str):
            raise TypeError("SecretStr requires str")
        self._value = value

    def get_secret_value(self) -> str:
        return self._value

    def __len__(self) -> int:
        return len(self._value)

    def __bool__(self) -> bool:
        return bool(self._value)

    def __str__(self) -> str:
        return REDACTED_PLACEHOLDER

    def __repr__(self) -> str:
        return REDACTED_PLACEHOLDER

    def __format__(self, format_spec: str) -> str:
        del format_spec
        return REDACTED_PLACEHOLDER

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SecretStr):
            return False
        return hmac.compare_digest(
            self._value.encode("utf-8"),
            other._value.encode("utf-8"),
        )

    @classmethod
    def __get_pydantic_core_schema__(
        cls,
        source_type: Any,
        handler: GetCoreSchemaHandler,
    ) -> CoreSchema:
        del source_type, handler

        def _validate(val: Any) -> SecretStr:
            if isinstance(val, SecretStr):
                return val
            if isinstance(val, str):
                if len(val) < 8:
                    raise ValueError("API key length below minimum")
                return cls(val)
            raise ValueError("Expected string secret")

        return core_schema.no_info_plain_validator_function(
            _validate,
            serialization=core_schema.plain_serializer_function_ser_schema(
                lambda s: s.get_secret_value(),
                when_used="json",
            ),
        )
