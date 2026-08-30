import os
import resource
import select
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from tenantview.config import data_root, getenv
from tenantview.paths import Roots, resolve, view_ro_binds

INNER = Path(__file__).resolve().parent / "jail_inner.sh"

DEFAULT_MEMORY = getenv("MEMORY_MAX") or "512M"
DEFAULT_PIDS = getenv("PIDS_MAX") or "256"
DEFAULT_TIMEOUT = int(getenv("TOOL_TIMEOUT") or "60")


@dataclass
class ExecResult:
    argv: list[str]
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False
    mechanism: str = ""


@dataclass
class JailSpec:
    network: str = "none"  # none | host | gateway (slirp + iptables allowlist)
    extra_ro: list[tuple[Path, str]] = field(default_factory=list)
    extra_env: dict[str, str] = field(default_factory=dict)
    jail_path: str = "/usr/local/bin:/usr/bin:/bin"
    tmp_size: str = "64M"
    memory_max: str | None = None
    pids_max: str | None = None
    allow_tcp: tuple[str, int] | None = None


def _cgroup_prefix(*, memory: str, pids: str) -> list[str]:
    if shutil.which("systemd-run") is None:
        return []
    if not os.environ.get("XDG_RUNTIME_DIR"):
        return []
    return [
        "systemd-run",
        "--user",
        "--scope",
        "--quiet",
        "--collect",
        f"-pMemoryMax={memory}",
        f"-pTasksMax={pids}",
        "--",
    ]


def _parse_mem_bytes(value: str) -> int:
    raw = value.strip().upper()
    mul = 1
    if raw.endswith("K"):
        mul, raw = 1024, raw[:-1]
    elif raw.endswith("M"):
        mul, raw = 1024**2, raw[:-1]
    elif raw.endswith("G"):
        mul, raw = 1024**3, raw[:-1]
    return int(float(raw) * mul)


def _rlimit_as_for(cap: int):
    def _set() -> None:
        try:
            resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
        except (ValueError, resource.error, OSError):
            pass

    return _set


def _proc_children(pid: int) -> list[int]:
    path = Path(f"/proc/{pid}/task/{pid}/children")
    try:
        return [int(x) for x in path.read_text().split()]
    except (OSError, ValueError):
        return []


def _find_netns_pid(root_pid: int, *, timeout: float = 2.0) -> int:
    host_net = os.readlink("/proc/self/ns/net")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        stack = [root_pid]
        seen: set[int] = set()
        while stack:
            pid = stack.pop()
            if pid in seen:
                continue
            seen.add(pid)
            try:
                if os.readlink(f"/proc/{pid}/ns/net") != host_net:
                    return pid
            except OSError:
                continue
            stack.extend(_proc_children(pid))
        time.sleep(0.05)
    raise RuntimeError("could not find jail netns pid")


def _start_slirp(pid: int) -> subprocess.Popen:
    slirp = shutil.which("slirp4netns")
    if not slirp:
        raise RuntimeError("slirp4netns is required for network=gateway")
    if not Path("/dev/net/tun").exists():
        raise RuntimeError("/dev/net/tun is required for slirp4netns")
    ready_r, ready_w = os.pipe()
    try:
        proc = subprocess.Popen(
            [
                slirp,
                "--configure",
                "--disable-host-loopback",
                "--ready-fd",
                str(ready_w),
                f"--userns-path=/proc/{pid}/ns/user",
                str(pid),
                "tap0",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            pass_fds=(ready_w,),
        )
    finally:
        os.close(ready_w)
    try:
        ready, _, _ = select.select([ready_r], [], [], 10)
        if not ready:
            proc.kill()
            raise RuntimeError("slirp4netns ready timeout")
        os.read(ready_r, 1)
    finally:
        os.close(ready_r)
    if proc.poll() is not None:
        raise RuntimeError("slirp4netns exited before ready")
    return proc


def run(
    uid: str,
    argv: list[str],
    *,
    timeout: int | None = None,
    stdin: str | bytes | None = None,
    roots: Roots | None = None,
    spec: JailSpec | None = None,
    cancel: threading.Event | None = None,
) -> ExecResult:
    if not argv:
        raise ValueError("empty command")
    roots = roots or resolve(uid, data_root())
    spec = spec or JailSpec()
    if spec.network not in {"none", "host", "gateway"}:
        raise ValueError(f"unknown network mode: {spec.network}")
    if spec.network == "gateway":
        if not spec.allow_tcp:
            raise ValueError("network=gateway requires allow_tcp=(ip, port)")
        allow_ip, allow_port = spec.allow_tcp
        if not allow_ip or not (1 <= int(allow_port) <= 65535):
            raise ValueError("bad allow_tcp")
    timeout = DEFAULT_TIMEOUT if timeout is None else timeout
    memory = spec.memory_max or DEFAULT_MEMORY
    pids = spec.pids_max or DEFAULT_PIDS
    extra_ro = list(view_ro_binds(roots)) + list(spec.extra_ro)
    jail_path = spec.jail_path
    venv_bin = roots.skill_runtime / ".venv" / "bin"
    if (venv_bin / "python").exists() or (venv_bin / "python3").exists():
        marker = "/runtime/python/.venv/bin"
        if marker not in jail_path.split(":"):
            jail_path = f"{marker}:{jail_path}"
    extra_env = dict(spec.extra_env)
    if (venv_bin / "python").exists() or (venv_bin / "python3").exists():
        extra_env.setdefault("VIRTUAL_ENV", "/runtime/python/.venv")
    stage = Path(tempfile.mkdtemp(prefix="warden-"))
    bind_file = stage / ".ro-binds"
    lines = []
    seen: set[str] = set()
    for src, dst in extra_ro:
        if not dst.startswith("/") or ".." in dst.split("/") or "|" in dst:
            raise ValueError(f"bad extra_ro dest: {dst!r}")
        src = src.resolve()
        if not src.exists():
            continue
        key = f"{src}|{dst}"
        if key in seen:
            continue
        seen.add(key)
        lines.append(f"{src}|{dst}")
    bind_file.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    env_file = stage / ".extra-env"
    env_lines = []
    for key, value in extra_env.items():
        if not key.replace("_", "").isalnum():
            raise ValueError(f"bad env key: {key}")
        if "\n" in value or "\x00" in value:
            raise ValueError(f"env {key} has newline")
        env_lines.append(f"{key}={value}")
    env_file.write_text("\n".join(env_lines) + ("\n" if env_lines else ""), encoding="utf-8")

    unshare = [
        "unshare",
        "--user",
        "--map-root-user",
        "--mount",
        "--pid",
        "--fork",
        "--kill-child",
        "--mount-proc",
        "--ipc",
    ]
    if spec.network in {"none", "gateway"}:
        unshare.append("--net")
    unshare += [
        "--",
        "/bin/bash",
        str(INNER),
        str(stage),
        str(roots.profile),
        str(roots.global_skills),
        "--",
        *argv,
    ]
    wrapped = _cgroup_prefix(memory=memory, pids=pids) + unshare
    input_bytes: bytes | None
    if stdin is None:
        input_bytes = None
    elif isinstance(stdin, bytes):
        input_bytes = stdin
    else:
        input_bytes = stdin.encode("utf-8")

    child_env = os.environ.copy()
    child_env["WARDEN_NETWORK"] = spec.network
    child_env["WARDEN_TMP_SIZE"] = spec.tmp_size
    child_env["WARDEN_PATH"] = jail_path
    if spec.network == "gateway" and spec.allow_tcp:
        child_env["WARDEN_NET_ALLOW"] = f"{spec.allow_tcp[0]}:{int(spec.allow_tcp[1])}"

    # RLIMIT_AS is virtual address space. Hermes (2G+) mmaps enough that a
    # matching rlimit would false-kill; keep it as a backstop for small tasks.
    mem_bytes = _parse_mem_bytes(memory)
    preexec = _rlimit_as_for(mem_bytes) if mem_bytes <= 512 * 1024 * 1024 else None

    timed_out = False
    slirp_proc: subprocess.Popen | None = None
    try:
        proc = subprocess.Popen(
            wrapped,
            stdin=subprocess.PIPE if input_bytes is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            env=child_env,
            preexec_fn=preexec,
        )
        if spec.network == "gateway":
            slirp_proc = _start_slirp(_find_netns_pid(proc.pid))
            (stage / ".net-ready").touch()

        def _kill_group() -> None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

        watcher: threading.Thread | None = None
        if cancel is not None:

            def _watch_cancel() -> None:
                while proc.poll() is None:
                    if cancel.is_set():
                        _kill_group()
                        return
                    time.sleep(0.05)

            watcher = threading.Thread(target=_watch_cancel, daemon=True)
            watcher.start()
        try:
            out_b, err_b = proc.communicate(input=input_bytes, timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_group()
            out_b, err_b = proc.communicate()
        if cancel is not None and cancel.is_set() and not timed_out:
            _kill_group()
            if proc.poll() is None:
                out_b, err_b = proc.communicate()
        code = proc.returncode if proc.returncode is not None else 137
        if timed_out:
            code = 124
    finally:
        if slirp_proc is not None and slirp_proc.poll() is None:
            slirp_proc.kill()
            slirp_proc.wait(timeout=3)
        shutil.rmtree(stage, ignore_errors=True)

    out = out_b.decode("utf-8", errors="replace")
    err = err_b.decode("utf-8", errors="replace")
    if spec.network == "none":
        net = "empty-netns"
    elif spec.network == "gateway":
        net = f"slirp4netns allow {spec.allow_tcp[0]}:{spec.allow_tcp[1]}" if spec.allow_tcp else "gateway"
    else:
        net = "host-net"
    mech = f"unshare user+mount+pid+ipc ({net}), chroot view"
    if wrapped[0] == "systemd-run":
        mech += f", systemd-run MemoryMax={memory} TasksMax={pids}"
    if preexec:
        mech += f", RLIMIT_AS={memory}"
    return ExecResult(
        argv=list(argv),
        returncode=code,
        stdout=out,
        stderr=err,
        timed_out=timed_out,
        mechanism=mech,
    )


def format_result(result: ExecResult, *, limit: int = 32000) -> str:
    text = result.stdout
    if result.stderr:
        text += ("\n" if text and not text.endswith("\n") else "") + result.stderr
    if result.timed_out:
        text += "\n[timed out]"
    if result.returncode not in (0,):
        text += f"\n[exit {result.returncode}]"
    if len(text) > limit:
        text = text[:limit] + "\n...[truncated]"
    return text if text.strip() else f"[exit {result.returncode} with no output]"
