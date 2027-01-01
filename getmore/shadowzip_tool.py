"""Bridge to the bundled Sub-Zero (shadow zip) tool."""
from __future__ import annotations

import shutil
import subprocess
import sys
import threading

from .engine import AUTHOR


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def missing_tools(execute: bool) -> list[str]:
    """Tools needed for a Sub-Zero run; only 7z matters for a real run."""
    needed = ["7z"] if execute else []
    return [tool for tool in needed if shutil.which(tool) is None]


def build_args(
    backend: str,
    source: str,
    output: str,
    fmt: str = "7z",
    level: int = 5,
    volumes: str = "",
    disk: str = "",
    lvm_size: str = "",
    dry_run: bool = True,
) -> list[str]:
    args = ["--backend", backend, "--source", source, "--output", output]
    args += ["--format", fmt, "--level", str(level)]
    if volumes.strip():
        args += ["--volumes", volumes.strip()]
    if disk.strip():
        args += ["--disk", disk.strip()]
    if lvm_size.strip():
        args += ["--lvm-size", lvm_size.strip()]
    if not dry_run:
        args.append("--execute")
    return args


def run_subzero(args: list[str], on_output=None, on_done=None) -> threading.Thread:
    """Run the bundled Sub-Zero CLI in a child process and stream its output."""

    def worker() -> None:
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--shadowzip", *args]
        else:
            cmd = [sys.executable, "-m", "getmore", "--shadowzip", *args]
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            if proc.stdout is not None:
                for line in proc.stdout:
                    if on_output:
                        on_output(line.rstrip("\n"))
            code = proc.wait()
        except OSError as exc:
            if on_done:
                on_done(1, f"Cannot start Sub-Zero: {exc}")
            return
        if on_done:
            on_done(code, f"Sub-Zero finished (exit {code})." if code == 0 else f"Sub-Zero failed (exit {code}).")

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return thread


__all__ = ["AUTHOR", "build_args", "is_linux", "missing_tools", "run_subzero"]
