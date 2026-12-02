"""Run Creality Print's headless slicing command on a patched project."""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .errors import EnvironmentProblem, ValidationBlocked
from .models import InstallInfo


@dataclass(frozen=True)
class SliceResult:
    gcode_path: Path
    stdout: str
    stderr: str
    exit_code: int
    elapsed_seconds: float


def _terminate_process_tree(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            capture_output=True,
            text=True,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    else:
        process.kill()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()


def slice_project(
    install: InstallInfo,
    project_path: Path,
    output_dir: Path,
    *,
    timeout_seconds: int = 900,
) -> SliceResult:
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    output_dir.mkdir(parents=True, exist_ok=True)
    command = [
        str(install.executable),
        "--slice",
        "0",
        "--outputdir",
        str(output_dir),
        str(project_path),
    ]
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    started = time.monotonic()
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creation_flags,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired as exc:
        _terminate_process_tree(process)
        stdout, stderr = process.communicate()
        (output_dir / "creality_print.log").write_text(
            f"COMMAND: {command!r}\n\nSTDOUT:\n{stdout}\n\nSTDERR:\n{stderr}\n",
            encoding="utf-8",
        )
        raise EnvironmentProblem(
            "creality_print_timeout",
            f"Creality Print did not finish slicing within {timeout_seconds} seconds.",
            details={"timeout_seconds": timeout_seconds, "command": command},
        ) from exc

    elapsed = time.monotonic() - started
    (output_dir / "creality_print.log").write_text(
        f"COMMAND: {command!r}\nEXIT_CODE: {process.returncode}\n"
        f"ELAPSED_SECONDS: {elapsed:.3f}\n\nSTDOUT:\n{stdout}\n\nSTDERR:\n{stderr}\n",
        encoding="utf-8",
    )
    if process.returncode != 0:
        raise EnvironmentProblem(
            "creality_print_slice_failed",
            f"Creality Print exited with code {process.returncode}.",
            details={
                "exit_code": process.returncode,
                "stdout_tail": stdout[-4000:],
                "stderr_tail": stderr[-4000:],
                "log": str(output_dir / "creality_print.log"),
            },
        )

    gcode_files = sorted(output_dir.glob("*.gcode"))
    if len(gcode_files) != 1:
        raise ValidationBlocked(
            "unexpected_gcode_count",
            "Creality Print must produce exactly one G-code file for a single-plate project.",
            details={
                "files": [str(path) for path in gcode_files],
                "stdout_tail": stdout[-2000:],
                "stderr_tail": stderr[-2000:],
            },
        )
    gcode = gcode_files[0]
    if gcode.stat().st_size == 0:
        raise ValidationBlocked(
            "empty_gcode",
            "Creality Print produced an empty G-code file.",
            details={"path": str(gcode)},
        )
    return SliceResult(
        gcode_path=gcode,
        stdout=stdout,
        stderr=stderr,
        exit_code=process.returncode,
        elapsed_seconds=elapsed,
    )

