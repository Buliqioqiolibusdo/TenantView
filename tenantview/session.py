"""Per-employee session transcripts and MEMORY.md on the profile disk."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from tenantview.config import data_root
from tenantview.paths import Roots, resolve

_SID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
MEMORY_INJECT_LIMIT = 8 * 1024


def session_path(uid: str, session_id: str, *, roots: Roots | None = None) -> Path:
    if not session_id or not _SID_RE.fullmatch(session_id):
        raise ValueError(f"invalid session id: {session_id!r}")
    roots = roots or resolve(uid, data_root())
    path = roots.profile / "sessions" / f"{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def load_session(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    messages: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        messages.append(json.loads(line))
    return messages


def save_session(path: Path, messages: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = "\n".join(json.dumps(m, ensure_ascii=False) for m in messages)
    path.write_text(payload + ("\n" if messages else ""), encoding="utf-8")


def memory_file(uid: str, *, roots: Roots | None = None) -> Path:
    roots = roots or resolve(uid, data_root())
    path = roots.memory / "MEMORY.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file():
        path.write_text("# Memory\n", encoding="utf-8")
    return path


def load_memory_excerpt(uid: str, *, roots: Roots | None = None) -> str:
    path = memory_file(uid, roots=roots)
    text = path.read_text(encoding="utf-8", errors="replace")
    if len(text.encode("utf-8")) > MEMORY_INJECT_LIMIT:
        text = text.encode("utf-8")[:MEMORY_INJECT_LIMIT].decode("utf-8", errors="ignore")
        text += "\n...[truncated]\n"
    text = text.strip()
    if not text or text == "# Memory":
        return ""
    return "\n长期记忆 MEMORY.md（全文，≤8KiB）：\n" + text + "\n"
