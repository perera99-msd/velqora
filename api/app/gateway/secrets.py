"""Zone 3 ephemeral SecretStr wrapper ensuring plaintext keys never enter logs or tracebacks."""

from __future__ import annotations

import hmac

REDACTED_PLACEHOLDER = "[REDACTED]"


class SecretStr:
    """In-memory plaintext secret wrapper whose str/repr/format always yield '[REDACTED]'."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        if not isinstance(value, str):
            raise TypeError("SecretStr requires a str value")
        self._value = value

    def get_secret_value(self) -> str:
        """Return the underlying plaintext string strictly at the point of outbound use."""
        return self._value

    def clear(self) -> None:
        """Overwrite and drop the underlying string reference immediately after use."""
        self._value = ""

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
