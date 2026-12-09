"""Static Python AST validator for Trust Zone 5 Data/Excel Sandbox scripts."""

from __future__ import annotations

import ast

ALLOWED_IMPORTS = frozenset(
    {
        "collections",
        "csv",
        "datetime",
        "decimal",
        "io",
        "itertools",
        "json",
        "math",
        "numpy",
        "openpyxl",
        "pandas",
        "re",
        "statistics",
        "xml",
        "zipfile",
    }
)

FORBIDDEN_BUILTINS = frozenset(
    {
        "__import__",
        "breakpoint",
        "compile",
        "delattr",
        "eval",
        "exec",
        "getattr",
        "globals",
        "input",
        "locals",
        "memoryview",
        "setattr",
        "vars",
    }
)

FORBIDDEN_ATTRS = frozenset(
    {
        "__builtins__",
        "__class__",
        "__globals__",
        "__mro__",
        "__subclasses__",
        "environ",
        "popen",
        "spawnl",
        "system",
    }
)

FORBIDDEN_PATH_TOKENS = ("/proc", "/etc/", "/sys/", "/dev/", "..")


class SandboxValidationError(ValueError):
    """Raised when generated analysis code fails Trust Zone 5 AST security validation."""


class ASTCodeValidator:
    """Enforces strict allowlisted imports and blocks syscalls/network/env traversal pre-exec."""

    @classmethod
    def validate(cls, source: str) -> None:
        if not source or not source.strip():
            raise SandboxValidationError("Sandbox script cannot be empty.")
        if len(source) > 50_000:
            raise SandboxValidationError("Sandbox script exceeds maximum length (50 KB).")

        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            raise SandboxValidationError(f"Syntax error in analysis script: {exc.msg}") from exc

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_mod = alias.name.split(".", 1)[0]
                    if root_mod not in ALLOWED_IMPORTS:
                        raise SandboxValidationError(
                            f"Disallowed import '{alias.name}' blocked by Zone 5 sandbox policy."
                        )
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                root_mod = mod.split(".", 1)[0]
                if root_mod not in ALLOWED_IMPORTS:
                    raise SandboxValidationError(
                        f"Disallowed import from '{mod}' blocked by Zone 5 sandbox policy."
                    )
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_BUILTINS:
                    raise SandboxValidationError(
                        f"Forbidden builtin call '{node.func.id}()' blocked by Zone 5 policy."
                    )
            elif isinstance(node, ast.Attribute):
                if node.attr in FORBIDDEN_ATTRS:
                    raise SandboxValidationError(
                        f"Forbidden attribute access '.{node.attr}' blocked by Zone 5 policy."
                    )
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                lower_val = node.value.lower()
                for token in FORBIDDEN_PATH_TOKENS:
                    if token in lower_val:
                        raise SandboxValidationError(
                            f"Forbidden path token '{token}' blocked by Zone 5 sandbox policy."
                        )
