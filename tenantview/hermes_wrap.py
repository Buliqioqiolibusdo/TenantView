"""Launch Hermes (or a stand-in) inside the employee jail — D0 wrap."""

from __future__ import annotations

import os
import shutil
from collections.abc import Sequence
from pathlib import Path

from tenantview.config import gateway_tcp, getenv, hermes_home, model_config
from tenantview.warden import JailSpec
from tenantview.paths import Roots
from tenantview.skills import skill_external_dirs, skill_names


def hermes_binary() -> Path | None:
    home = hermes_home()
    for candidate in (
        home / ".venv" / "bin" / "hermes",
        home / "venv" / "bin" / "hermes",
        Path.home() / ".local" / "bin" / "hermes",
        Path(shutil.which("hermes") or ""),
    ):
        if candidate and candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def collect_ro_binds() -> list[tuple[Path, str]]:
    """Keep host absolute paths so venv shebangs still work in chroot."""
    binds: list[tuple[Path, str]] = []
    seen: set[str] = set()

    def add(src: Path) -> None:
        src = src.resolve()
        if not src.exists():
            return
        key = str(src)
        if key in seen:
            return
        seen.add(key)
        binds.append((src, key))

    home = hermes_home()
    if home.is_dir():
        add(home)
    venv_py = home / ".venv" / "bin" / "python"
    if not venv_py.exists():
        venv_py = home / "venv" / "bin" / "python"
    if venv_py.exists() or venv_py.is_symlink():
        add(venv_py.resolve().parent.parent)
    for uv_root in (
        Path(os.environ.get("UV_PYTHON_INSTALL_DIR") or ""),
        Path("/opt/uv-python"),
        Path.home() / ".local" / "share" / "uv" / "python",
        Path.home() / ".hermes" / "uv-python",
    ):
        if uv_root.is_absolute() and uv_root.is_dir():
            add(uv_root)
    return binds


def _symlink(link: Path, target: str) -> None:
    """Point `link` at `target` (relative or jail-absolute). Replace empty dirs."""
    if link.is_symlink():
        if os.readlink(link) == target:
            return
        link.unlink()
    elif link.is_dir():
        if any(link.iterdir()):
            return
        link.rmdir()
    elif link.exists():
        link.unlink()
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)


def _link_memory(roots: Roots) -> None:
    canonical = roots.memory / "MEMORY.md"
    canonical.parent.mkdir(parents=True, exist_ok=True)
    if not canonical.is_file():
        canonical.write_text("# Memory\n", encoding="utf-8")
    memories = roots.harness / "memories"
    memories.mkdir(parents=True, exist_ok=True)
    link = memories / "MEMORY.md"
    if link.is_file() and not link.is_symlink():
        existing = link.read_text(encoding="utf-8", errors="replace")
        if canonical.read_text(encoding="utf-8", errors="replace").strip() in {"", "# Memory"}:
            if existing.strip() and existing.strip() != "# Memory":
                canonical.write_text(existing, encoding="utf-8")
        link.unlink()
    _symlink(link, "../../memory/MEMORY.md")


def _link_sessions(roots: Roots) -> None:
    dest = roots.profile / "sessions"
    dest.mkdir(parents=True, exist_ok=True)
    link = roots.harness / "sessions"
    if link.is_dir() and not link.is_symlink():
        for child in list(link.iterdir()):
            target = dest / child.name
            if not target.exists():
                child.rename(target)
            else:
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink()
        try:
            link.rmdir()
        except OSError:
            return
    _symlink(link, "../sessions")


def _link_skills_into_harness(roots: Roots) -> None:
    """Hermes scans HERMES_HOME/skills; point entries at jail skill trees."""
    dest = roots.harness / "skills"
    dest.mkdir(parents=True, exist_ok=True)
    mapping: list[tuple[Path, str]] = []
    seen: set[str] = set()

    def add(name: str, target: str) -> None:
        if name in seen:
            return
        seen.add(name)
        mapping.append((dest / name, target))

    for skill_md in sorted(roots.global_skills.glob("*/SKILL.md")):
        if skill_md.parent.name == "dept":
            continue
        add(skill_md.parent.name, f"/skills/{skill_md.parent.name}")
    for dept, host in roots.dept_skills:
        for skill_md in sorted(host.glob("*/SKILL.md")):
            add(skill_md.parent.name, f"/skills/dept/{dept}/{skill_md.parent.name}")
    personal = roots.profile / "skills"
    if personal.is_dir():
        for skill_md in sorted(personal.glob("*/SKILL.md")):
            add(skill_md.parent.name, f"/profile/skills/{skill_md.parent.name}")
    for link, target in mapping:
        _symlink(link, target)


def _ensure_config(home: Path, *, extra_dirs: list[str] | None = None) -> None:
    base, key, model = model_config()
    dirs = extra_dirs or ["/skills", "/profile/skills"]
    dir_yaml = "\n".join(f"    - {d}" for d in dirs)
    config = home / "config.yaml"
    if not config.is_file():
        config.write_text(
            "\n".join(
                [
                    "model:",
                    f"  default: {model}",
                    "  provider: custom",
                    f"  base_url: {base}",
                    "  api_key: ${CUSTOM_API_KEY}",
                    "terminal:",
                    "  backend: local",
                    "memory:",
                    "  memory_enabled: true",
                    "skills:",
                    "  external_dirs:",
                    *[f"    - {d}" for d in dirs],
                    "",
                ]
            ),
            encoding="utf-8",
        )
        env_path = home / ".env"
        if not env_path.is_file():
            env_path.write_text(f"CUSTOM_API_KEY={key}\n", encoding="utf-8")
        return
    text = config.read_text(encoding="utf-8")
    for d in dirs:
        needle = f"- {d}"
        if needle not in text:
            if "external_dirs:" not in text:
                text = text.rstrip() + "\nskills:\n  external_dirs:\n" + dir_yaml + "\n"
            else:
                text = text.rstrip() + "\n    - " + d + "\n"
            config.write_text(text, encoding="utf-8")
            text = config.read_text(encoding="utf-8")
    env_path = home / ".env"
    if not env_path.is_file():
        env_path.write_text(f"CUSTOM_API_KEY={key}\n", encoding="utf-8")


def seed_harness_home(roots: Roots) -> Path:
    home = roots.harness
    (home / "memories").mkdir(parents=True, exist_ok=True)
    (home / "skills").mkdir(parents=True, exist_ok=True)
    (roots.profile / "sessions").mkdir(parents=True, exist_ok=True)
    (roots.memory / "journal").mkdir(parents=True, exist_ok=True)
    (home / ".no-bundled-skills").touch()
    _ensure_config(home, extra_dirs=skill_external_dirs(roots))
    env_path = home / ".env"
    if not env_path.is_file():
        _, key, _ = model_config()
        env_path.write_text(f"CUSTOM_API_KEY={key}\n", encoding="utf-8")
    _link_memory(roots)
    _link_sessions(roots)
    _link_skills_into_harness(roots)
    return home


def wrap_spec(*, with_hermes: bool) -> JailSpec:
    extra_env = {}
    jail_path = "/usr/local/bin:/usr/bin:/bin"
    extra_ro = collect_ro_binds() if with_hermes else []
    binary = hermes_binary()
    if binary:
        extra_env["HERMES_BIN"] = str(binary)
        jail_path = f"{binary.parent}:/usr/local/bin:/usr/bin:/bin"
        _, key, _ = model_config()
        extra_env["CUSTOM_API_KEY"] = key
    from tenantview.config import gateway_tcp

    network = "host"
    allow_tcp = None
    if shutil.which("slirp4netns") and Path("/dev/net/tun").exists():
        try:
            allow_tcp = gateway_tcp()
            network = "gateway"
        except Exception:
            network = "host"
    return JailSpec(
        network=network,
        allow_tcp=allow_tcp,
        extra_ro=extra_ro,
        extra_env=extra_env,
        jail_path=jail_path,
        tmp_size="256M",
        memory_max=getenv("HERMES_MEMORY") or "2G",
        pids_max=getenv("HERMES_PIDS") or "512",
    )


def hermes_argv(
    message: str,
    *,
    safe_mode: bool = False,
    skills: Sequence[str] | None = None,
    session: str | None = None,
) -> list[str]:
    binary = hermes_binary()
    if not binary:
        raise FileNotFoundError("hermes is not installed")
    bin_s = str(binary)
    skill_flags: list[str] = []
    if skills:
        skill_flags = ["--skills", ",".join(skills)]
    if safe_mode:
        return [bin_s, "-z", message, "--cli", "--safe-mode"]
    if session:
        return [
            bin_s,
            "--cli",
            "--yolo",
            *skill_flags,
            "chat",
            "--continue",
            session,
            "--create-if-missing",
            "-q",
            message,
            "--oneshot",
        ]
    return [bin_s, "-z", message, "--cli", "--yolo", *skill_flags]


def hermes_argv_for_user(uid: str, message: str, *, roots: Roots, session: str | None = None) -> list[str]:
    return hermes_argv(message, skills=skill_names(uid, roots=roots), session=session)
