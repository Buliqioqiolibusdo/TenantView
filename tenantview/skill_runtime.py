"""Shared uv environment for company/department skill scripts (not per employee)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from tenantview.config import data_root


def runtime_root(data: Path | None = None) -> Path:
    return (data if data is not None else data_root()) / "runtime" / "python"


def sync_skill_runtime(*, data: Path | None = None) -> Path:
    root = runtime_root(data)
    root.mkdir(parents=True, exist_ok=True)
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        raise FileNotFoundError(f"missing {pyproject}")
    uv = shutil.which("uv")
    if not uv:
        raise FileNotFoundError("uv is not installed; cannot sync the shared skill runtime")
    cmd = [uv, "sync", "--directory", str(root)]
    lock = root / "uv.lock"
    if lock.is_file():
        cmd.insert(2, "--frozen")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr or proc.stdout or f"uv sync failed ({proc.returncode})\n")
        raise RuntimeError("uv sync failed")
    venv_py = root / ".venv" / "bin" / "python"
    if not venv_py.is_file() and not venv_py.is_symlink():
        raise FileNotFoundError(f"uv sync did not create {venv_py}")
    return venv_py
