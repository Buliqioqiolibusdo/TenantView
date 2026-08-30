from __future__ import annotations

import json
from typing import Any

from tenantview import warden
from tenantview.paths import jail_path_allowed

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_skills",
            "description": (
                "List company skills (/skills), department skills this employee "
                "can see (/skills/dept/...), and personal skills (/profile/skills)."
            ),
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": (
                "Read a text file inside the jail. Use /profile/... for personal "
                "files or /skills/... for global skills. Relative paths start at "
                "/profile."
            ),
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write a text file under /profile only (workspace or personal skills).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "shell",
            "description": (
                "Run a shell command in the employee's jail. cwd is /profile. "
                "Use python3 -I for Python."
            ),
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "memory_search",
            "description": "grep inside /profile/memory (this employee only).",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "memory_write",
            "description": (
                "Append a note to /profile/memory/MEMORY.md. Use when the user "
                "explicitly asks you to remember something."
            ),
            "parameters": {
                "type": "object",
                "properties": {"note": {"type": "string"}},
                "required": ["note"],
            },
        },
    },
]


def _parse_args(raw: str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    raw = (raw or "").strip()
    if not raw:
        return {}
    return json.loads(raw)


def dispatch(uid: str, name: str, arguments: str | dict[str, Any]) -> str:
    try:
        args = _parse_args(arguments)
    except json.JSONDecodeError as exc:
        return f"invalid tool arguments: {exc}"
    try:
        if name == "list_skills":
            from tenantview.skills import format_skill_catalog

            catalog = format_skill_catalog(uid).strip() or "(no SKILL.md found)"
            return catalog
        if name == "read_file":
            path = jail_path_allowed(str(args.get("path", "")), write=False)
            result = warden.run(uid, ["cat", "--", path])
            return warden.format_result(result)
        if name == "write_file":
            path = jail_path_allowed(str(args.get("path", "")), write=True)
            content = str(args.get("content", ""))
            result = warden.run(
                uid,
                [
                    "python3",
                    "-I",
                    "-c",
                    "import sys; p=sys.argv[1]; data=sys.stdin.buffer.read(); "
                    "import os; os.makedirs(os.path.dirname(p) or '.', exist_ok=True); "
                    "open(p,'wb').write(data)",
                    path,
                ],
                stdin=content,
            )
            if result.returncode == 0 and not result.stdout.strip():
                return f"wrote {path} ({len(content.encode('utf-8'))} bytes)"
            return warden.format_result(result)
        if name == "shell":
            command = args.get("command")
            if not command or not isinstance(command, str):
                return "shell requires string command"
            result = warden.run(uid, ["bash", "-lc", command])
            return warden.format_result(result)
        if name == "memory_search":
            query = str(args.get("query", "")).strip()
            if not query:
                return "memory_search requires query"
            result = warden.run(
                uid,
                ["grep", "-n", "-R", "-F", "--", query, "/profile/memory"],
            )
            if result.returncode == 1 and not result.stdout.strip():
                return "(no matches)"
            return warden.format_result(result)
        if name == "memory_write":
            note = str(args.get("note", "")).strip()
            if not note:
                return "memory_write requires note"
            if "\x00" in note:
                return "memory_write: nul in note"
            result = warden.run(
                uid,
                [
                    "python3",
                    "-I",
                    "-c",
                    "import sys\n"
                    "from pathlib import Path\n"
                    "p = Path('/profile/memory/MEMORY.md')\n"
                    "p.parent.mkdir(parents=True, exist_ok=True)\n"
                    "text = p.read_text(encoding='utf-8') if p.is_file() else '# Memory\\n'\n"
                    "note = sys.stdin.read().strip()\n"
                    "if note and note not in text:\n"
                    "    if not text.endswith('\\n'):\n"
                    "        text += '\\n'\n"
                    "    text += '- ' + note + '\\n'\n"
                    "    p.write_text(text, encoding='utf-8')\n"
                    "print('wrote', p, 'bytes', p.stat().st_size)\n",
                ],
                stdin=note,
            )
            return warden.format_result(result)
        return f"unknown tool: {name}"
    except ValueError as exc:
        return str(exc)
    except FileNotFoundError as exc:
        return str(exc)
