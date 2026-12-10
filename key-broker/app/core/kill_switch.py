"""Emergency global and per-provider decrypt kill-switch state (Trust Zone 4)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from app.core.redaction import redact_string

KILL_SWITCH_REDIS_KEY = "velqora:kill_switch:state"


@dataclass(frozen=True)
class KillSwitchState:
    """Global and per-provider decrypt halt state enforced inside Key Broker."""

    global_decrypt_disabled: bool = False
    disabled_providers: tuple[str, ...] = ()
    reason: str = "nominal"
    updated_at: str = ""

    def is_blocked(self, provider_id: str | None = None) -> bool:
        if self.global_decrypt_disabled:
            return True
        if provider_id and provider_id.strip().lower() in self.disabled_providers:
            return True
        return False

    def to_dict(self) -> dict[str, Any]:
        return {
            "global_decrypt_disabled": self.global_decrypt_disabled,
            "disabled_providers": list(self.disabled_providers),
            "reason": redact_string(self.reason),
            "updated_at": self.updated_at or datetime.now(UTC).isoformat(),
        }


def _normalize_providers(providers: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    cleaned: list[str] = []
    for raw in providers:
        p = raw.strip().lower()
        if p and p not in cleaned:
            cleaned.append(p)
    return tuple(sorted(cleaned))


class KillSwitchStore(Protocol):
    """Redis-backed or in-memory store for Key Broker kill-switch enforcement."""

    async def get_state(self) -> KillSwitchState: ...

    async def set_state(
        self,
        *,
        global_decrypt_disabled: bool,
        disabled_providers: list[str] | tuple[str, ...],
        reason: str,
    ) -> KillSwitchState: ...


class RedisKillSwitchStore:
    """Redis-backed kill-switch store for Trust Zone 4."""

    def __init__(self, redis_client: Any, *, key: str = KILL_SWITCH_REDIS_KEY) -> None:
        self._redis = redis_client
        self._key = key

    async def get_state(self) -> KillSwitchState:
        raw = await self._redis.get(self._key)
        if not raw:
            return KillSwitchState(updated_at=datetime.now(UTC).isoformat())
        data = json.loads(raw)
        return KillSwitchState(
            global_decrypt_disabled=bool(data.get("global_decrypt_disabled", False)),
            disabled_providers=_normalize_providers(data.get("disabled_providers", [])),
            reason=redact_string(str(data.get("reason", "nominal"))),
            updated_at=str(data.get("updated_at", datetime.now(UTC).isoformat())),
        )

    async def set_state(
        self,
        *,
        global_decrypt_disabled: bool,
        disabled_providers: list[str] | tuple[str, ...],
        reason: str,
    ) -> KillSwitchState:
        state = KillSwitchState(
            global_decrypt_disabled=bool(global_decrypt_disabled),
            disabled_providers=_normalize_providers(disabled_providers),
            reason=redact_string(reason.strip())[:500] or "updated",
            updated_at=datetime.now(UTC).isoformat(),
        )
        await self._redis.set(self._key, json.dumps(state.to_dict()))
        return state


class InMemoryKillSwitchStore:
    """In-memory kill-switch store for deterministic unit/security tests."""

    def __init__(self) -> None:
        self._state = KillSwitchState(updated_at=datetime.now(UTC).isoformat())

    async def get_state(self) -> KillSwitchState:
        return self._state

    async def set_state(
        self,
        *,
        global_decrypt_disabled: bool,
        disabled_providers: list[str] | tuple[str, ...],
        reason: str,
    ) -> KillSwitchState:
        self._state = KillSwitchState(
            global_decrypt_disabled=bool(global_decrypt_disabled),
            disabled_providers=_normalize_providers(disabled_providers),
            reason=redact_string(reason.strip())[:500] or "updated",
            updated_at=datetime.now(UTC).isoformat(),
        )
        return self._state
