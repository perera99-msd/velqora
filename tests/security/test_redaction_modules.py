"""Shared redaction vector tests across independent api/ and key-broker/ modules."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from app.core import logging as kb_logging
from app.core import redaction as kb_redaction

from api.app.core import logging as api_logging
from api.app.core import redaction as api_redaction

VECTORS_PATH = Path(__file__).resolve().parent / "redaction_vectors.json"
REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_vectors() -> dict[str, Any]:
    return dict(json.loads(VECTORS_PATH.read_text(encoding="utf-8")))


def _get_nested(data: dict[str, Any], dotted_path: str) -> Any:
    curr: Any = data
    for part in dotted_path.split("."):
        curr = curr[part]
    return curr


@pytest.mark.parametrize(
    ("service_name", "redaction_mod", "logging_mod"),
    [
        ("api", api_redaction, api_logging),
        ("key-broker", kb_redaction, kb_logging),
    ],
)
def test_shared_redaction_vectors(
    service_name: str,
    redaction_mod: Any,
    logging_mod: Any,
) -> None:
    vectors = _load_vectors()

    for vec in vectors["string_vectors"]:
        out = redaction_mod.redact_string(vec["input"])
        for forbidden in vec["must_not_contain"]:
            assert forbidden not in out, (
                f"[{service_name}] {vec['name']} leaked {forbidden}"
            )
        for expected in vec["must_contain"]:
            assert expected in out, f"[{service_name}] {vec['name']} missing {expected}"

    for vec in vectors["mapping_vectors"]:
        if "sentry" in vec["name"]:
            out_map = logging_mod.sentry_before_send(vec["input"], {})
        else:
            out_map = redaction_mod.redact_value(vec["input"])
        serialized = json.dumps(out_map)
        for forbidden in vec["must_not_contain"]:
            assert forbidden not in serialized, (
                f"[{service_name}] {vec['name']} leaked {forbidden}"
            )
        for dotted_path, expected_val in vec.get("must_preserve_paths", {}).items():
            assert _get_nested(out_map, dotted_path) == expected_val


@pytest.mark.parametrize("logging_mod", [api_logging, kb_logging])
def test_traceback_locals_disabled_and_uvicorn_config_wired(logging_mod: Any) -> None:
    assert logging_mod.RedactingJsonFormatter.show_locals is False

    sentinel = "gsk_LOCAL_VAR_SHOULD_NOT_APPEAR_9999"
    try:
        local_secret_var = sentinel
        del local_secret_var
        raise RuntimeError(f"boom while holding {sentinel}")
    except RuntimeError:
        formatted = logging_mod.format_exception_without_locals(sys.exc_info())

    assert sentinel not in formatted
    assert "local_secret_var" not in formatted
    assert "[REDACTED]" in formatted

    uv_cfg = logging_mod.build_uvicorn_log_config("INFO")
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        assert logger_name in uv_cfg["loggers"]
    assert (
        uv_cfg["formatters"]["redacting_json"]["()"]
        == "app.core.logging.RedactingJsonFormatter"
    )


def test_no_cross_service_runtime_imports_between_api_and_key_broker() -> None:
    """Enforce Trust Zone 3 <-> Zone 4 zero shared runtime imports."""
    for py_file in (REPO_ROOT / "api" / "app").rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("key_broker"), (
                        f"Cross-import in {py_file}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("key_broker"), (
                    f"Cross-import in {py_file}"
                )

    for py_file in (REPO_ROOT / "key-broker" / "app").rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("api"), (
                        f"Cross-import in {py_file}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("api"), f"Cross-import in {py_file}"
