"""AgentSkills (SKILL.md) catalog. Scan only this employee's jail view."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from tenantview.config import data_root
from tenantview.paths import Roots, resolve

_FRONTMATTER = re.compile(
    r"\A---\s*\n(.*?)\n---\s*\n",
    re.DOTALL,
)


@dataclass(frozen=True)
class SkillSummary:
    name: str
    description: str
    path: str  # jail-visible path to SKILL.md
    version: str = ""
    kind: str = "atomic"
    uses: tuple[str, ...] = ()
    scope: str = "company"  # company | dept | personal


def _unquote(value: str) -> str:
    return value.strip().strip("'").strip('"')


def _parse_uses(raw: str) -> tuple[str, ...]:
    text = raw.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    names: list[str] = []
    for part in text.split(","):
        name = _unquote(part)
        if name:
            names.append(name)
    return tuple(names)


def parse_skill_md(text: str, *, fallback_name: str, jail_path: str, scope: str = "company") -> SkillSummary:
    name = fallback_name
    description = ""
    version = ""
    kind = "atomic"
    uses: tuple[str, ...] = ()
    match = _FRONTMATTER.match(text)
    if match:
        for raw in match.group(1).splitlines():
            line = raw.strip()
            if line.startswith("name:"):
                name = _unquote(line.split(":", 1)[1]) or name
            elif line.startswith("description:"):
                description = _unquote(line.split(":", 1)[1])
            elif line.startswith("version:"):
                version = _unquote(line.split(":", 1)[1])
            elif line.startswith("kind:"):
                kind = _unquote(line.split(":", 1)[1]).lower() or "atomic"
            elif line.startswith("uses:"):
                uses = _parse_uses(line.split(":", 1)[1])
    if kind not in {"atomic", "pack"}:
        kind = "atomic"
    return SkillSummary(
        name=name,
        description=description,
        path=jail_path,
        version=version,
        kind=kind,
        uses=uses,
        scope=scope,
    )


def _scan_tree(host_root: Path, jail_root: str, *, scope: str, skip: frozenset[str] = frozenset()) -> list[SkillSummary]:
    found: list[SkillSummary] = []
    if not host_root.is_dir():
        return found
    for skill_md in sorted(host_root.glob("*/SKILL.md")):
        dirname = skill_md.parent.name
        if dirname in skip:
            continue
        text = skill_md.read_text(encoding="utf-8", errors="replace")
        jail_path = f"{jail_root}/{dirname}/SKILL.md"
        found.append(
            parse_skill_md(text, fallback_name=dirname, jail_path=jail_path, scope=scope)
        )
    return found


def _prefer_shared(skills: list[SkillSummary]) -> list[SkillSummary]:
    """Company and department names win; personal must not shadow them."""
    by_name: dict[str, SkillSummary] = {}
    personal: list[SkillSummary] = []
    for skill in skills:
        if skill.scope == "personal":
            personal.append(skill)
            continue
        if skill.name not in by_name:
            by_name[skill.name] = skill
    for skill in personal:
        if skill.name not in by_name:
            by_name[skill.name] = skill
    return list(by_name.values())


def _filter_packs(skills: list[SkillSummary]) -> list[SkillSummary]:
    visible = list(skills)
    changed = True
    while changed:
        changed = False
        names = {s.name for s in visible}
        keep: list[SkillSummary] = []
        for skill in visible:
            if skill.kind == "pack" and any(dep not in names for dep in skill.uses):
                changed = True
                continue
            keep.append(skill)
        visible = keep
    return visible


def list_skill_summaries(uid: str, *, roots: Roots | None = None) -> list[SkillSummary]:
    """Host-side scan of the same trees the jail exposes (never other users or depts)."""
    roots = roots or resolve(uid, data_root())
    found: list[SkillSummary] = _scan_tree(
        roots.global_skills, "/skills", scope="company", skip=frozenset({"dept"})
    )
    for dept, host in roots.dept_skills:
        found.extend(
            _scan_tree(host, f"/skills/dept/{dept}", scope="dept")
        )
    found.extend(_scan_tree(roots.profile / "skills", "/profile/skills", scope="personal"))
    return _filter_packs(_prefer_shared(found))


def format_skill_catalog(uid: str, *, roots: Roots | None = None) -> str:
    skills = list_skill_summaries(uid, roots=roots)
    if not skills:
        return ""
    lines = [
        "",
        "可用 Skill（仅 name + description；要用时再 read_file 读对应 SKILL.md）：",
    ]
    for skill in skills:
        desc = skill.description or "(no description)"
        extra = []
        if skill.version:
            extra.append(skill.version)
        if skill.kind == "pack":
            extra.append("pack")
        suffix = f" ({', '.join(extra)})" if extra else ""
        lines.append(f"- {skill.name}: {desc}{suffix}  [{skill.path}]")
    return "\n".join(lines) + "\n"


def skill_names(uid: str, *, roots: Roots | None = None) -> list[str]:
    return [s.name for s in list_skill_summaries(uid, roots=roots)]


def skill_external_dirs(roots: Roots) -> list[str]:
    dirs = ["/skills", "/profile/skills"]
    for dept, _host in roots.dept_skills:
        dirs.append(f"/skills/dept/{dept}")
    return dirs
