"""Trust Zone 5 Air-Gapped Sandbox Runner (Docker/gVisor + Restricted Subprocess Double)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.redaction import redact_string
from .validator import ASTCodeValidator, SandboxValidationError

MAX_OUTPUT_FILE_BYTES = 20 * 1024 * 1024  # 20 MB output cap


class SandboxExecutionError(RuntimeError):
    """Raised when sandbox execution fails, times out, or violates isolation bounds."""

    def __init__(self, message: str, *, stderr: str = "", timed_out: bool = False) -> None:
        super().__init__(redact_string(message))
        self.stderr = redact_string(stderr)
        self.timed_out = timed_out


@dataclass(frozen=True)
class SandboxExecutionResult:
    """Outputs retrieved from `/work/output` after ephemeral sandbox termination."""

    result_json: dict[str, Any]
    cleaned_xlsx_bytes: bytes
    execution_ms: int
    backend: str
    stdout: str = ""


def build_docker_sandbox_command(
    *,
    input_dir: Path,
    output_dir: Path,
    image: str = "velqora-sandbox:local",
    use_gvisor: bool = False,
) -> list[str]:
    """Construct hardened air-gapped Docker/gVisor command (ADR-002)."""
    cmd = ["docker", "run", "--rm"]
    if use_gvisor:
        cmd.append("--runtime=runsc")
    cmd.extend(
        [
            "--network=none",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",  # noqa: S108 (container tmpfs mount spec)
            "--memory=256m",
            "--cpus=0.5",
            "--pids-limit=64",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "-e",
            "HOME=/tmp",
            "-v",
            f"{input_dir.resolve()}:/work/input:ro",
            "-v",
            f"{output_dir.resolve()}:/work/output:rw",
            image,
            "/work/input/analysis.py",
        ]
    )
    return cmd


_SUBPROCESS_HARNESS = r"""
import builtins
import os
import pathlib
import socket
import sys

INPUT_DIR = pathlib.Path(sys.argv[1]).resolve()
OUTPUT_DIR = pathlib.Path(sys.argv[2]).resolve()
SCRIPT_PATH = INPUT_DIR / "analysis.py"

# 1. Scrub process environment completely (zero secrets, zero host metadata)
os.environ.clear()

# 2. Block all network socket creation (air-gapped --network=none equivalent)
class _BlockedSocket:
    def __init__(self, *args, **kwargs):
        raise PermissionError("Network access is disabled inside VELQORA Zone 5 sandbox.")

socket.socket = _BlockedSocket  # type: ignore[assignment]
socket.create_connection = lambda *a, **kw: (_ for _ in ()).throw(
    PermissionError("Network access is disabled inside VELQORA Zone 5 sandbox.")
)

# 3. Enforce read-only root FS + read-only /work/input + writable /work/output only
_real_open = builtins.open

def _sandbox_open(file, mode="r", *args, **kwargs):
    raw_str = os.fspath(file)
    if isinstance(raw_str, bytes):
        raw_str = raw_str.decode("utf-8", errors="replace")
    # Map Linux container /work/input & /work/output paths transparently
    if raw_str.startswith("/work/input/"):
        resolved = (INPUT_DIR / raw_str[len("/work/input/"):]).resolve()
    elif raw_str.startswith("/work/output/"):
        resolved = (OUTPUT_DIR / raw_str[len("/work/output/"):]).resolve()
    else:
        resolved = pathlib.Path(raw_str).resolve()

    is_write = any(flag in mode for flag in ("w", "a", "x", "+"))
    if is_write:
        if not (resolved == OUTPUT_DIR or OUTPUT_DIR in resolved.parents):
            raise PermissionError(
                f"Read-only filesystem: write blocked outside /work/output ({raw_str})"
            )
    else:
        allowed_read = (
            resolved == INPUT_DIR
            or INPUT_DIR in resolved.parents
            or resolved == OUTPUT_DIR
            or OUTPUT_DIR in resolved.parents
        )
        if not allowed_read:
            raise PermissionError(f"Read blocked outside /work sandbox ({raw_str})")
    return _real_open(resolved, mode, *args, **kwargs)

builtins.open = _sandbox_open  # type: ignore[assignment]

code_text = _real_open(SCRIPT_PATH, "r", encoding="utf-8").read()
namespace = {"__name__": "__main__", "INPUT_DIR": str(INPUT_DIR), "OUTPUT_DIR": str(OUTPUT_DIR)}
exec(compile(code_text, "analysis.py", "exec"), namespace)
"""


class SandboxRunner:
    """Executes AST-validated Python analysis scripts in an ephemeral Zone 5 sandbox."""

    def __init__(
        self,
        *,
        mode: str = "auto",
        docker_image: str = "velqora-sandbox:local",
        use_gvisor: bool = False,
        timeout_seconds: float = 15.0,
    ) -> None:
        self._mode = mode
        self._docker_image = docker_image
        self._use_gvisor = use_gvisor
        self._timeout = max(1.0, timeout_seconds)

    def _should_use_docker(self) -> bool:
        if self._mode == "subprocess":
            return False
        if self._mode == "docker":
            return True
        return shutil.which("docker") is not None and os.getenv("VELQORA_SANDBOX_DOCKER") == "1"

    async def execute(
        self,
        *,
        script_source: str,
        input_filename: str,
        input_bytes: bytes,
    ) -> SandboxExecutionResult:
        """Validate AST, run ephemeral sandbox, and collect result.json + cleaned.xlsx."""
        ASTCodeValidator.validate(script_source)

        started = time.perf_counter()
        tmp_root = Path(tempfile.mkdtemp(prefix="velqora_sbx_"))
        input_dir = tmp_root / "input"
        output_dir = tmp_root / "output"
        input_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)

        try:
            safe_in_name = Path(input_filename).name
            (input_dir / safe_in_name).write_bytes(input_bytes)
            (input_dir / "analysis.py").write_text(script_source, encoding="utf-8")

            use_docker = self._should_use_docker()
            if use_docker:
                cmd = build_docker_sandbox_command(
                    input_dir=input_dir,
                    output_dir=output_dir,
                    image=self._docker_image,
                    use_gvisor=self._use_gvisor,
                )
                backend = "docker-gvisor" if self._use_gvisor else "docker-hardened"
                proc_env: dict[str, str] = {}
            else:
                harness_path = tmp_root / "_harness.py"
                harness_path.write_text(_SUBPROCESS_HARNESS, encoding="utf-8")
                cmd = [sys.executable, "-I", str(harness_path), str(input_dir), str(output_dir)]
                backend = "restricted-subprocess"
                # Minimal empty env (Windows requires SYSTEMROOT solely for Python DLL init;
                # harness immediately calls os.environ.clear() before executing analysis.py)
                proc_env = (
                    {"SYSTEMROOT": os.environ["SYSTEMROOT"]}
                    if os.name == "nt" and "SYSTEMROOT" in os.environ
                    else {}
                )

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=proc_env,
            )
            try:
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=self._timeout,
                )
            except TimeoutError as exc:
                proc.kill()
                await proc.communicate()
                raise SandboxExecutionError(
                    f"Sandbox execution timed out after {self._timeout:.0f}s.",
                    timed_out=True,
                ) from exc

            elapsed_ms = int((time.perf_counter() - started) * 1000)
            stdout_str = redact_string(stdout_b.decode("utf-8", errors="replace"))[:4000]
            stderr_str = redact_string(stderr_b.decode("utf-8", errors="replace"))[:4000]

            if proc.returncode != 0:
                raise SandboxExecutionError(
                    f"Sandbox analysis script exited with status {proc.returncode}.",
                    stderr=stderr_str,
                )

            result_path = output_dir / "result.json"
            cleaned_path = output_dir / "cleaned.xlsx"
            if not result_path.is_file():
                raise SandboxExecutionError(
                    "Sandbox script completed without producing /work/output/result.json.",
                    stderr=stderr_str,
                )
            if not cleaned_path.is_file():
                raise SandboxExecutionError(
                    "Sandbox script completed without producing /work/output/cleaned.xlsx.",
                    stderr=stderr_str,
                )
            if cleaned_path.stat().st_size > MAX_OUTPUT_FILE_BYTES:
                raise SandboxExecutionError("cleaned.xlsx exceeds maximum output size cap.")

            result_payload: dict[str, Any] = json.loads(result_path.read_text(encoding="utf-8"))
            cleaned_bytes = cleaned_path.read_bytes()
            return SandboxExecutionResult(
                result_json=result_payload,
                cleaned_xlsx_bytes=cleaned_bytes,
                execution_ms=elapsed_ms,
                backend=backend,
                stdout=stdout_str,
            )
        except SandboxValidationError:
            raise
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)
