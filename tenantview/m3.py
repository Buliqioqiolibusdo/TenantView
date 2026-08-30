"""M3: concurrent view isolation (A4) and density vs short-lived Docker."""

from __future__ import annotations

import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from tenantview import warden
from tenantview.config import data_root, getenv
from tenantview.paths import resolve

PAYLOAD = "echo m3-ok > /profile/workspace/m3-load.txt && cat /profile/workspace/m3-load.txt"
DOCKER_IMAGE = getenv("M3_IMAGE") or "alpine:3.20"


def _pct(samples: list[float], p: float) -> float:
    if not samples:
        return 0.0
    xs = sorted(samples)
    idx = min(len(xs) - 1, int(round((p / 100.0) * (len(xs) - 1))))
    return xs[idx]


def _rss_kib(pid: int) -> int | None:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except (OSError, ValueError):
        return None
    return None


def _check(failed: list[int], name: str, ok: bool, detail: str) -> None:
    print(("PASS" if ok else "FAIL") + f"  {name}: {detail}")
    if not ok:
        failed.append(1)


def _docker_bin() -> str | None:
    return shutil.which("docker")


def docker_run(uid: str, script: str, *, timeout: int = 60) -> warden.ExecResult:
    """Short-lived container with the same two binds as the jail (control, not product)."""
    roots = resolve(uid, data_root())
    cmd = [
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        "--memory",
        "512m",
        "--pids-limit",
        "256",
        "-v",
        f"{roots.profile}:/profile",
        "-v",
        f"{roots.global_skills}:/skills:ro",
        "-w",
        "/profile",
        DOCKER_IMAGE,
        "sh",
        "-c",
        script,
    ]
    timed_out = False
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout, text=True)
        code = proc.returncode
        out, err = proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        code = 124
        out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        err = (exc.stderr or "") if isinstance(exc.stderr, str) else "timeout"
    return warden.ExecResult(
        argv=cmd,
        returncode=code,
        stdout=out or "",
        stderr=err or "",
        timed_out=timed_out,
        mechanism=f"docker run --rm {DOCKER_IMAGE}",
    )


def _seed_tenants(n: int) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="warden-m3-"))
    skills = tmp / "skills" / "hello-global"
    skills.mkdir(parents=True)
    (skills / "SKILL.md").write_text("---\nname: hello-global\ndescription: m3\n---\n", encoding="utf-8")
    for i in range(n):
        uid = f"t{i:04d}"
        ws = tmp / "profile" / uid / "workspace"
        ws.mkdir(parents=True)
        (ws / "marker.txt").write_text(f"secret-from-{uid}\n", encoding="utf-8")
        (tmp / "profile" / uid / "skills").mkdir()
    return tmp


def _bench_ms(fn, n: int, warmup: int = 1) -> list[float]:
    samples: list[float] = []
    for i in range(n):
        t0 = time.perf_counter()
        fn()
        ms = (time.perf_counter() - t0) * 1000.0
        if i >= warmup:
            samples.append(ms)
    return samples


def cmd_m3(args) -> int:
    uid, other = args.user, args.other
    failed: list[int] = []
    try:
        roots_a = resolve(uid, data_root())
        roots_b = resolve(other, data_root())
    except (ValueError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 2

    rounds = args.rounds
    barrier = threading.Barrier(2)
    tokens: dict[str, list[str]] = {uid: [], other: []}
    errors: list[str] = []

    def writer(employee: str) -> None:
        for i in range(rounds):
            token = f"{employee}-{i}-{uuid.uuid4().hex[:8]}"
            tokens[employee].append(token)
            try:
                barrier.wait(timeout=30)
            except threading.BrokenBarrierError:
                errors.append(f"{employee} barrier")
                return
            result = warden.run(
                employee,
                ["bash", "-lc", f"echo {token} > /profile/workspace/m3-a4.txt"],
                timeout=30,
            )
            if result.returncode != 0:
                errors.append(f"{employee} write {result.returncode} {(result.stderr or '')[:80]}")

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(writer, uid), pool.submit(writer, other)]
        for fut in as_completed(futs):
            fut.result()

    text_a = (roots_a.workspace / "m3-a4.txt").read_text(encoding="utf-8") if (roots_a.workspace / "m3-a4.txt").is_file() else ""
    text_b = (roots_b.workspace / "m3-a4.txt").read_text(encoding="utf-8") if (roots_b.workspace / "m3-a4.txt").is_file() else ""
    leaked_a = any(t in text_a for t in tokens[other])
    leaked_b = any(t in text_b for t in tokens[uid])
    own_a = any(t in text_a for t in tokens[uid])
    own_b = any(t in text_b for t in tokens[other])
    _check(
        failed,
        "A4 concurrent writes do not mix directories",
        not errors and own_a and own_b and not leaked_a and not leaked_b,
        f"errors={errors[:3]!r} a={text_a.strip()[:40]!r} b={text_b.strip()[:40]!r}",
    )

    def jail_payload(employee: str) -> None:
        result = warden.run(employee, ["bash", "-lc", PAYLOAD], timeout=30)
        if result.returncode != 0 or "m3-ok" not in result.stdout:
            raise RuntimeError(f"jail payload failed: {result.returncode} {result.stderr[:80]}")

    samples = args.samples
    jail_ms = _bench_ms(lambda: jail_payload(uid), samples)
    print(
        f"jail cold-start ms n={len(jail_ms)} p50={_pct(jail_ms, 50):.1f} p99={_pct(jail_ms, 99):.1f} "
        f"mean={statistics.mean(jail_ms):.1f}"
    )

    docker_ms: list[float] = []
    docker_ok = False
    skip_docker = args.skip_docker
    if not skip_docker and not _docker_bin():
        print("SKIP  Docker baseline: docker binary not found")
        skip_docker = True
    if not skip_docker:
        probe = docker_run(uid, PAYLOAD, timeout=60)
        if probe.returncode != 0:
            print(f"SKIP  Docker baseline: {probe.stderr.strip()[:200]!r}")
            skip_docker = True
        else:
            docker_ok = True
            docker_ms = _bench_ms(lambda: docker_run(uid, PAYLOAD, timeout=30), samples)
            print(
                f"docker cold-start ms n={len(docker_ms)} p50={_pct(docker_ms, 50):.1f} "
                f"p99={_pct(docker_ms, 99):.1f} mean={statistics.mean(docker_ms):.1f}"
            )

    conc = args.concurrency
    tmp = _seed_tenants(conc)
    prev_tv = os.environ.get("TENANTVIEW_DATA")
    prev_fs = os.environ.get("FSAGENT_DATA")
    os.environ["TENANTVIEW_DATA"] = str(tmp)
    os.environ.pop("FSAGENT_DATA", None)
    try:
        tenants = [f"t{i:04d}" for i in range(conc)]

        def run_one(employee: str) -> tuple[str, float, bool]:
            t0 = time.perf_counter()
            try:
                jail_payload(employee)
                ok = True
            except Exception:
                ok = False
            return employee, (time.perf_counter() - t0) * 1000.0, ok

        t_wall = time.perf_counter()
        with ThreadPoolExecutor(max_workers=conc) as pool:
            results = list(pool.map(run_one, tenants))
        jail_wall = (time.perf_counter() - t_wall) * 1000.0
        jail_ok_n = sum(1 for _, _, ok in results if ok)
        _check(
            failed,
            f"M3 {conc} concurrent jail tenants all succeed",
            jail_ok_n == conc,
            f"ok={jail_ok_n}/{conc} wall_ms={jail_wall:.1f}",
        )

        docker_wall = 0.0
        docker_ok_n = 0
        if docker_ok:
            def run_docker(employee: str) -> bool:
                result = docker_run(employee, PAYLOAD, timeout=60)
                return result.returncode == 0 and "m3-ok" in result.stdout

            t_wall = time.perf_counter()
            with ThreadPoolExecutor(max_workers=conc) as pool:
                docker_flags = list(pool.map(run_docker, tenants))
            docker_wall = (time.perf_counter() - t_wall) * 1000.0
            docker_ok_n = sum(1 for ok in docker_flags if ok)
            print(f"docker {conc} concurrent: ok={docker_ok_n}/{conc} wall_ms={docker_wall:.1f}")
    finally:
        os.environ.pop("TENANTVIEW_DATA", None)
        os.environ.pop("FSAGENT_DATA", None)
        if prev_tv is not None:
            os.environ["TENANTVIEW_DATA"] = prev_tv
        if prev_fs is not None:
            os.environ["FSAGENT_DATA"] = prev_fs
        shutil.rmtree(tmp, ignore_errors=True)

    from tenantview.server import make_server

    httpd = make_server("127.0.0.1", 0, default_engine="python", timeout=5)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    time.sleep(0.4)
    idle_rss = _rss_kib(os.getpid())
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=5)
    idle_cpu = 0.0
    print(f"view idle orchestrator VmRSS_KiB={idle_rss} (this process while serve is up, no in-flight jails)")

    docker_idle_kib: int | None = None
    if docker_ok:
        names = []
        try:
            for i in range(2):
                name = f"tenantview-m3-idle-{os.getpid()}-{i}"
                subprocess.run(
                    ["docker", "run", "-d", "--name", name, "--network", "none", "--memory", "32m", DOCKER_IMAGE, "sleep", "120"],
                    check=True,
                    capture_output=True,
                )
                names.append(name)
            time.sleep(0.5)
            stats = subprocess.run(
                ["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", *names],
                capture_output=True,
                text=True,
                timeout=15,
            )
            print(f"docker 2 idle containers stats: {stats.stdout.strip()!r}")
            docker_idle_kib = 0
            for line in stats.stdout.splitlines():
                # e.g. "1.234MiB / 32MiB"
                used = line.split("/")[0].strip()
                if used.lower().endswith("kib"):
                    docker_idle_kib += int(float(used[:-3]))
                elif used.lower().endswith("mib"):
                    docker_idle_kib += int(float(used[:-3]) * 1024)
                elif used.lower().endswith("gib"):
                    docker_idle_kib += int(float(used[:-3]) * 1024 * 1024)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError) as exc:
            print(f"SKIP  docker idle stats: {exc}")
        finally:
            for name in names:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True)

    summary = {
        "a4_pass": not failed,
        "jail_p50_ms": round(_pct(jail_ms, 50), 1),
        "jail_p99_ms": round(_pct(jail_ms, 99), 1),
        "docker_p50_ms": round(_pct(docker_ms, 50), 1) if docker_ms else None,
        "docker_p99_ms": round(_pct(docker_ms, 99), 1) if docker_ms else None,
        "concurrent": conc,
        "jail_concurrent_ok": jail_ok_n,
        "jail_concurrent_wall_ms": round(jail_wall, 1),
        "docker_concurrent_ok": docker_ok_n if docker_ok else None,
        "docker_concurrent_wall_ms": round(docker_wall, 1) if docker_ok else None,
        "idle_view_rss_kib": idle_rss,
        "idle_docker_2_kib": docker_idle_kib,
        "blast_radius": (
            "one jail is a user+mount ns on the shared kernel; a kernel/userns "
            "escape is host-wide. Short-lived docker (runc) is the same class. "
            "Neither is a VM. View scheme idle cost is one orchestrator; "
            "one-container-per-user idle is N containers."
        ),
    }
    print("M3_SUMMARY " + json.dumps(summary, ensure_ascii=False))
    if docker_ms and _pct(jail_ms, 50) > 0:
        ratio = _pct(docker_ms, 50) / max(_pct(jail_ms, 50), 0.001)
        print(f"cold-start docker/jail p50 ratio={ratio:.1f}x")
    return 1 if failed else 0
