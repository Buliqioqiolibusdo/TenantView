from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from tenantview.org import departments_for

_UID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


@dataclass(frozen=True)
class Roots:
    uid: str
    data: Path
    global_skills: Path
    profile: Path
    dept_skills: tuple[tuple[str, Path], ...] = ()

    @property
    def workspace(self) -> Path:
        return self.profile / "workspace"

    @property
    def harness(self) -> Path:
        return self.profile / "harness"

    @property
    def memory(self) -> Path:
        return self.profile / "memory"

    @property
    def jobs(self) -> Path:
        return self.profile / "jobs"

    @property
    def skill_runtime(self) -> Path:
        return self.data / "runtime" / "python"


def resolve(uid: str, data: Path) -> Roots:
    if not uid or not _UID_RE.fullmatch(uid):
        raise ValueError(f"invalid employee id: {uid!r}")
    data = data.resolve()
    profiles = (data / "profile").resolve()
    profile = (profiles / uid).resolve()
    try:
        profile.relative_to(profiles)
    except ValueError as exc:
        raise ValueError("employee id escaped profile root") from exc
    if profile == profiles:
        raise ValueError("employee id resolved to profile root")
    if not profile.is_dir():
        raise FileNotFoundError(f"unknown employee id: {uid}")
    skills = (data / "skills").resolve()
    if not skills.is_dir():
        raise FileNotFoundError(f"missing global skills at {skills}")
    dept_skills: list[tuple[str, Path]] = []
    for dept in departments_for(uid, data=data):
        host = (data / "dept" / dept / "skills").resolve()
        try:
            host.relative_to((data / "dept").resolve())
        except ValueError as exc:
            raise ValueError("department id escaped dept root") from exc
        if host.is_dir():
            dept_skills.append((dept, host))
    return Roots(
        uid=uid,
        data=data,
        global_skills=skills,
        profile=profile,
        dept_skills=tuple(dept_skills),
    )


def view_ro_binds(roots: Roots) -> list[tuple[Path, str]]:
    """Read-only trees this employee may see besides company /skills children."""
    binds: list[tuple[Path, str]] = []
    for dept, host in roots.dept_skills:
        binds.append((host, f"/skills/dept/{dept}"))
    runtime = roots.skill_runtime
    if runtime.is_dir():
        binds.append((runtime, "/runtime/python"))
        for uv_root in (
            Path(os.environ.get("UV_PYTHON_INSTALL_DIR") or ""),
            Path("/opt/uv-python"),
            Path.home() / ".local" / "share" / "uv" / "python",
            Path.home() / ".hermes" / "uv-python",
        ):
            if not uv_root.is_absolute() or not uv_root.is_dir():
                continue
            binds.append((uv_root, str(uv_root)))
    return binds


def jail_path_allowed(path: str, *, write: bool) -> str:
    """Validate a path as it appears *inside* the jail (not host paths)."""
    if not path or path.startswith("-"):
        raise ValueError(f"bad path: {path!r}")
    if "\x00" in path:
        raise ValueError("nul in path")
    posix = path.replace("\\", "/")
    if write and not (posix == "/profile" or posix.startswith("/profile/")):
        raise ValueError("writes are only allowed under /profile")
    if posix.startswith("/profile/") or posix == "/profile":
        return posix
    if posix.startswith("/skills/") or posix == "/skills":
        if write:
            raise ValueError("global skills are read-only")
        return posix
    if posix.startswith("/runtime/python") or posix == "/runtime/python":
        if write:
            raise ValueError("skill runtime is read-only")
        return posix
    if not posix.startswith("/"):
        # relative paths are resolved from /profile in the jail
        return posix
    raise ValueError(f"path not in jail view: {path}")
