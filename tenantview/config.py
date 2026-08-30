from __future__ import annotations

import os
import socket
import sys
from pathlib import Path
from urllib.parse import urlparse

_DEPRECATED_FSAGENT: set[str] = set()


def repo_root() -> Path:
    here = Path(__file__).resolve().parent.parent
    if (here / "data" / "profile").is_dir():
        return here
    cwd = Path.cwd()
    if (cwd / "data" / "profile").is_dir():
        return cwd
    return here


def getenv(suffix: str, default: str = "") -> str:
    """Read TENANTVIEW_<suffix>, then deprecated FSAGENT_<suffix>."""
    new_key = f"TENANTVIEW_{suffix}"
    old_key = f"FSAGENT_{suffix}"
    new_val = os.environ.get(new_key)
    if new_val:
        return new_val
    old_val = os.environ.get(old_key)
    if old_val:
        if old_key not in _DEPRECATED_FSAGENT:
            _DEPRECATED_FSAGENT.add(old_key)
            print(
                f"tenantview: {old_key} is deprecated; use {new_key}",
                file=sys.stderr,
            )
        return old_val
    return default


def load_dotenv(path: Path | None = None) -> None:
    candidates = []
    if path is not None:
        candidates.append(path)
    else:
        candidates.append(repo_root() / ".env")
        data = getenv("DATA")
        if data:
            candidates.append(Path(data) / ".env")
        candidates.append(Path("/run/secrets/tenantview.env"))
        candidates.append(Path("/run/secrets/fsagent.env"))
    seen: set[Path] = set()
    for env_path in candidates:
        env_path = Path(env_path)
        if env_path in seen or not env_path.is_file():
            continue
        seen.add(env_path)
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip("'").strip('"')
            os.environ.setdefault(key, value)


def data_root() -> Path:
    override = getenv("DATA")
    if override:
        return Path(override).resolve()
    return (repo_root() / "data").resolve()


def hermes_home() -> Path:
    override = getenv("HERMES_HOME").strip()
    if override:
        return Path(override)
    return Path.home() / ".hermes" / "hermes-agent"


def serve_token() -> str:
    return getenv("SERVE_TOKEN").strip()


def is_loopback_host(host: str) -> bool:
    return host in {"127.0.0.1", "localhost", "::1", "::", "0:0:0:0:0:0:0:1"}


def model_config() -> tuple[str, str, str]:
    base = getenv("BASE_URL").rstrip("/")
    key = getenv("API_KEY")
    model = getenv("MODEL") or "Qwen3.0"
    if not base or not key:
        raise SystemExit(
            "missing TENANTVIEW_BASE_URL or TENANTVIEW_API_KEY (copy .env.example to .env)"
        )
    return base, key, model


def gateway_tcp() -> tuple[str, int]:
    """Resolve the private model gateway to an IPv4 (host, port) allowlist tuple."""
    base, _, _ = model_config()
    parsed = urlparse(base)
    host = parsed.hostname
    port = parsed.port or (443 if (parsed.scheme or "").lower() == "https" else 80)
    if not host or not port:
        raise ValueError("TENANTVIEW_BASE_URL has no host/port")
    infos = socket.getaddrinfo(host, int(port), socket.AF_INET, socket.SOCK_STREAM)
    return infos[0][4][0], int(port)
