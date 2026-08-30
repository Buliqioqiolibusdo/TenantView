"""Control-plane org roster: employee id → departments. Never trusted from the LLM."""

from __future__ import annotations

import json
import re
from pathlib import Path

from tenantview.config import data_root

_DEPT_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def load_org(data: Path | None = None) -> dict[str, tuple[str, ...]]:
    root = data if data is not None else data_root()
    path = root / "org.json"
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    employees = raw.get("employees") if isinstance(raw, dict) else None
    if not isinstance(employees, dict):
        raise ValueError("org.json: missing employees object")
    out: dict[str, tuple[str, ...]] = {}
    for uid, body in employees.items():
        if not isinstance(uid, str) or not uid:
            continue
        depts: list[str] = []
        seen: set[str] = set()
        blob = body if isinstance(body, dict) else {}
        for item in blob.get("depts") or []:
            if not isinstance(item, str) or not _DEPT_RE.fullmatch(item):
                raise ValueError(f"org.json: bad department id {item!r} for {uid}")
            if item not in seen:
                seen.add(item)
                depts.append(item)
        out[uid] = tuple(depts)
    return out


def departments_for(uid: str, *, data: Path | None = None) -> tuple[str, ...]:
    return load_org(data).get(uid, ())
