"""Unit gate: the signed model registry must always pass strict validation."""

from __future__ import annotations

from validate_registry import validate_registry


def test_registry_is_valid() -> None:
    assert validate_registry() == []
