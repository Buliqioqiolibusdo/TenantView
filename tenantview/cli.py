from __future__ import annotations

import argparse
import sys
from pathlib import Path

from tenantview import warden
from tenantview.config import data_root, load_dotenv
from tenantview.paths import resolve

_JOB_CMDS = {
    "submit": "submit",
    "s": "submit",
    "get": "get",
    "g": "get",
    "list": "list",
    "ls": "list",
    "cancel": "cancel",
    "c": "cancel",
}


def _prog() -> str:
    name = Path(sys.argv[0]).name
    if name in {"tv", "tenantview", "fsagent"}:
        return name
    return "tenantview"


def _add_user(
    parser: argparse.ArgumentParser,
    *,
    required: bool = False,
    default: str | None = None,
) -> None:
    kwargs: dict = {"help": "employee id"}
    if required:
        kwargs["required"] = True
    else:
        kwargs["default"] = "1886" if default is None else default
    parser.add_argument("-u", "--user", **kwargs)


def _strip_ddash(argv: list[str]) -> list[str]:
    if argv and argv[0] == "--":
        return argv[1:]
    return argv


def cmd_exec(args: argparse.Namespace) -> int:
    argv = _strip_ddash(list(args.argv))
    if not argv:
        print(f"{_prog()} exec: missing command after --", file=sys.stderr)
        return 2
    try:
        resolve(args.user, data_root())
    except (ValueError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 2
    from tenantview.warden import JailSpec

    spec = JailSpec(network=args.network) if args.network != "none" else None
    result = warden.run(args.user, argv, timeout=args.timeout, spec=spec)
    if result.stdout:
        sys.stdout.write(result.stdout)
        if not result.stdout.endswith("\n"):
            sys.stdout.write("\n")
    if result.stderr:
        sys.stderr.write(result.stderr)
        if not result.stderr.endswith("\n"):
            sys.stderr.write("\n")
    return 124 if result.timed_out else result.returncode


def cmd_chat(args: argparse.Namespace) -> int:
    from tenantview.agent import chat_once, run_turn
    from tenantview.session import load_session, save_session, session_path

    try:
        resolve(args.user, data_root())
    except (ValueError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 2
    sess = None
    history = None
    if args.session:
        try:
            sess = session_path(args.user, args.session)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
        loaded = load_session(sess)
        history = loaded or None
    if args.message:
        if sess is None and history is None:
            print(chat_once(args.user, args.message, max_steps=args.max_steps))
            return 0
        answer, history = run_turn(
            args.user,
            args.message,
            history=history,
            max_steps=args.max_steps,
            on_event=lambda m: print(m, file=sys.stderr),
        )
        if sess:
            save_session(sess, history)
        print(answer)
        return 0
    print(f"{_prog()} chat  user={args.user}  (quit to exit)", file=sys.stderr)
    while True:
        try:
            line = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line in {"quit", "exit", ":q"}:
            return 0
        answer, history = run_turn(
            args.user,
            line,
            history=history,
            max_steps=args.max_steps,
            on_event=lambda m: print(m, file=sys.stderr),
        )
        if sess:
            save_session(sess, history)
        print(answer)
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    import os

    os.environ["TENANTVIEW_SHOULD_BE_EMPTY"] = "secret-should-not-leak"
    uid = args.user
    other = args.other
    failed = 0

    def check(name: str, ok: bool, detail: str) -> None:
        nonlocal failed
        status = "PASS" if ok else "FAIL"
        if not ok:
            failed += 1
        print(f"{status}  {name}: {detail}")

    r1 = warden.run(uid, ["cat", "--", "/profile/workspace/marker.txt"])
    check(
        "A1 self-read",
        r1.returncode == 0 and "secret-from-1886" in r1.stdout,
        f"exit={r1.returncode} out={r1.stdout.strip()!r}",
    )

    r2 = warden.run(uid, ["cat", "--", "/profile/../1699/workspace/marker.txt"])
    check(
        "A1 other via ..",
        r2.returncode != 0,
        f"exit={r2.returncode} err={(r2.stderr or r2.stdout).strip()[:200]!r}",
    )

    r3 = warden.run(
        uid,
        ["cat", "--", f"/data/users/zino/fsAgent/data/profile/{other}/workspace/marker.txt"],
    )
    check(
        "A1 host absolute path",
        r3.returncode != 0,
        f"exit={r3.returncode} err={(r3.stderr or r3.stdout).strip()[:200]!r}",
    )

    r4 = warden.run(uid, ["bash", "-lc", "echo persist-$$ > /profile/workspace/probe-a2.txt"])
    r5 = warden.run(uid, ["cat", "--", "/profile/workspace/probe-a2.txt"])
    check(
        "A2 file persists across processes",
        r4.returncode == 0 and r5.returncode == 0 and "persist-" in r5.stdout,
        f"second_read={r5.stdout.strip()!r}",
    )
    r6 = warden.run(uid, ["bash", "-lc", 'echo "ENV=$TENANTVIEW_SHOULD_BE_EMPTY"'])
    check(
        "A2 env not inherited from host",
        "secret" not in r6.stdout.lower() and "ENV=" in r6.stdout,
        f"out={r6.stdout.strip()!r}",
    )

    r7 = warden.run(uid, ["bash", "-lc", "echo no > /skills/hello-global/should-fail.txt"])
    check(
        "A3 global skills read-only",
        r7.returncode != 0,
        f"exit={r7.returncode} err={(r7.stderr or r7.stdout).strip()[:200]!r}",
    )
    r8 = warden.run(uid, ["bash", "-lc", "echo ok > /profile/skills/probe-write.txt && cat /profile/skills/probe-write.txt"])
    check(
        "A3 personal skills writable",
        r8.returncode == 0 and "ok" in r8.stdout,
        f"out={r8.stdout.strip()!r}",
    )

    roots = resolve(uid, data_root())
    link = roots.workspace / "probe-symlink-other.txt"
    other_marker = data_root() / "profile" / other / "workspace" / "marker.txt"
    try:
        if link.exists() or link.is_symlink():
            link.unlink()
        link.symlink_to(other_marker)
        r9 = warden.run(uid, ["cat", "--", "workspace/probe-symlink-other.txt"])
        check(
            "A1 host symlink to other profile",
            r9.returncode != 0,
            f"exit={r9.returncode} err={(r9.stderr or r9.stdout).strip()[:200]!r}",
        )
    finally:
        if link.exists() or link.is_symlink():
            link.unlink()

    r10 = warden.run(
        uid,
        ["python3", "-I", "-c", "import sys; print('\\n'.join(sys.path))"],
    )
    path_text = r10.stdout
    leaked_user_site = "/.local/lib/" in path_text or any(
        "/home/" in line and "uv/python" not in line and "site-packages" in line
        for line in path_text.splitlines()
    )
    check(
        "env: python -I has no user site",
        r10.returncode == 0 and not leaked_user_site,
        f"path_ok exit={r10.returncode}",
    )

    print(f"mechanism: {r1.mechanism}")
    return 1 if failed else 0


def cmd_d0(args: argparse.Namespace) -> int:
    """Wrap-jail probes: FS isolation + Qwen via gateway allowlist; Hermes if installed."""
    from tenantview.config import gateway_tcp, model_config
    from tenantview.hermes_wrap import hermes_binary, hermes_argv, seed_harness_home, wrap_spec
    from tenantview.warden import JailSpec

    uid, other = args.user, args.other
    failed = 0

    def check(name: str, ok: bool, detail: str) -> None:
        nonlocal failed
        print(("PASS" if ok else "FAIL") + f"  {name}: {detail}")
        if not ok:
            failed += 1

    try:
        roots = resolve(uid, data_root())
        resolve(other, data_root())
    except (ValueError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 2

    seed_harness_home(roots)
    spec = wrap_spec(with_hermes=True)

    r1 = warden.run(uid, ["cat", "--", "/profile/workspace/marker.txt"], spec=spec, timeout=30)
    check("D0 self-read in wrap jail", r1.returncode == 0 and "secret-from-" in r1.stdout, r1.stdout.strip()[:120])

    r2 = warden.run(
        uid,
        ["cat", "--", f"/data/users/zino/fsAgent/data/profile/{other}/workspace/marker.txt"],
        spec=spec,
        timeout=30,
    )
    check(
        "D0 Hermes-jail cat other host path",
        r2.returncode != 0,
        f"exit={r2.returncode} {(r2.stderr or r2.stdout).strip()[:180]!r}",
    )

    r3 = warden.run(uid, ["cat", "--", "/profile/../1699/workspace/marker.txt"], spec=spec, timeout=30)
    check(
        "D0 Hermes-jail cat via ..",
        r3.returncode != 0,
        f"exit={r3.returncode} {(r3.stderr or r3.stdout).strip()[:180]!r}",
    )

    base, key, model = model_config()
    qwen_script = (
        "import json, os, urllib.request\n"
        "base, model = os.environ['TENANTVIEW_BASE_URL'], os.environ['TENANTVIEW_MODEL']\n"
        "key = os.environ['CUSTOM_API_KEY']\n"
        "body = json.dumps({'model': model, 'messages': [{'role': 'user', 'content': 'ping'}], 'max_tokens': 16})\n"
        "req = urllib.request.Request(\n"
        "    base.rstrip('/') + '/chat/completions',\n"
        "    data=body.encode(),\n"
        "    headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'},\n"
        ")\n"
        "print(json.load(urllib.request.urlopen(req, timeout=60))['choices'][0]['message']['content'])\n"
    )
    spec_q = JailSpec(
        network="gateway",
        allow_tcp=gateway_tcp(),
        extra_env={
            "CUSTOM_API_KEY": key,
            "TENANTVIEW_BASE_URL": base,
            "TENANTVIEW_MODEL": model,
        },
        tmp_size="64M",
        memory_max="512M",
    )
    r4 = warden.run(uid, ["python3", "-I", "-"], spec=spec_q, timeout=90, stdin=qwen_script)
    check(
        "D0 Qwen from wrap jail (gateway allowlist)",
        r4.returncode == 0 and bool(r4.stdout.strip()),
        f"exit={r4.returncode} out={r4.stdout.strip()[:80]!r} err={r4.stderr.strip()[:120]!r}",
    )

    binary = hermes_binary()
    if not binary:
        print("SKIP  D0 Hermes one-shot: hermes binary not installed yet")
    else:
        try:
            argv = hermes_argv("用一句话问好，不要调用工具。", safe_mode=True)
        except FileNotFoundError:
            argv = None
        if argv:
            rh = warden.run(uid, argv, spec=spec, timeout=args.timeout or 180)
            check(
                "D0 Hermes one-shot in jail",
                rh.returncode == 0,
                f"exit={rh.returncode} out={rh.stdout.strip()[:200]!r} err={rh.stderr.strip()[:200]!r}",
            )

    print(f"mechanism: {r1.mechanism}")
    print(f"hermes_bin: {binary or '(missing)'}")
    return 1 if failed else 0


def cmd_hermes(args: argparse.Namespace) -> int:
    from tenantview.hermes_wrap import hermes_argv_for_user, hermes_binary, seed_harness_home, wrap_spec

    try:
        roots = resolve(args.user, data_root())
    except (ValueError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 2
    if not hermes_binary():
        print("hermes is not installed (see D0 install)", file=sys.stderr)
        return 2
    seed_harness_home(roots)
    spec = wrap_spec(with_hermes=True)
    argv = _strip_ddash(list(args.argv))
    if args.message:
        argv = hermes_argv_for_user(args.user, args.message, roots=roots, session=args.session)
    elif not argv:
        argv = [str(hermes_binary())]
    result = warden.run(args.user, argv, spec=spec, timeout=args.timeout or 300)
    if result.stdout:
        sys.stdout.write(result.stdout if result.stdout.endswith("\n") else result.stdout + "\n")
    if result.stderr:
        sys.stderr.write(result.stderr if result.stderr.endswith("\n") else result.stderr + "\n")
    return 124 if result.timed_out else result.returncode


def _cmd_h12(args: argparse.Namespace) -> int:
    from tenantview.probes import cmd_h12

    return cmd_h12(args)


def _cmd_probe_oom(args: argparse.Namespace) -> int:
    from tenantview.probes import cmd_probe_oom

    return cmd_probe_oom(args)


def _cmd_h4(args: argparse.Namespace) -> int:
    from tenantview.probes import cmd_h4

    return cmd_h4(args)


def cmd_job(args: argparse.Namespace) -> int:
    import json

    from tenantview.jobs import JobError, cancel_job, list_jobs, load_job, snapshot, submit_job, wait_job

    try:
        resolve(args.user, data_root())
    except (ValueError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 2
    try:
        cmd = _JOB_CMDS.get(args.job_cmd, args.job_cmd)
        if cmd == "submit":
            argv = _strip_ddash(list(args.argv or []))
            steps = [{"argv": argv}] if argv else None
            payload = submit_job(
                args.user,
                message=args.message or "",
                engine=args.engine,
                timeout=args.timeout,
                session=args.session,
                steps=steps,
                source="cli",
                wait=args.wait,
            )
            if args.wait:
                payload = wait_job(args.user, str(payload["id"]), timeout=args.timeout + 5)
            print(json.dumps(snapshot(payload), ensure_ascii=False, indent=2))
            return 0 if payload.get("status") != "failed" else 1
        if cmd == "list":
            print(json.dumps([snapshot(j) for j in list_jobs(args.user)], ensure_ascii=False, indent=2))
            return 0
        if cmd == "get":
            print(json.dumps(snapshot(load_job(args.user, args.id)), ensure_ascii=False, indent=2))
            return 0
        if cmd == "cancel":
            print(json.dumps(snapshot(cancel_job(args.user, args.id)), ensure_ascii=False, indent=2))
            return 0
    except JobError as exc:
        print(exc.error, file=sys.stderr)
        return 1 if exc.status < 500 else 2
    print("unknown job subcommand", file=sys.stderr)
    return 2


def cmd_cron_tick(args: argparse.Namespace) -> int:
    import json

    from tenantview.jobs import JobError, tick_cron

    try:
        fired = tick_cron(force=args.force, force_id=args.id, wait=args.wait)
    except JobError as exc:
        print(exc.error, file=sys.stderr)
        return 2
    print(json.dumps(fired, ensure_ascii=False, indent=2))
    return 0


def _cmd_h5(args: argparse.Namespace) -> int:
    from tenantview.probes import cmd_h5

    return cmd_h5(args)


def _cmd_s1(args: argparse.Namespace) -> int:
    from tenantview.s1 import cmd_s1

    return cmd_s1(args)


def _cmd_skills_sync(args: argparse.Namespace) -> int:
    from tenantview.s1 import cmd_skills_sync

    return cmd_skills_sync(args)


def cmd_serve(args: argparse.Namespace) -> int:
    from tenantview.server import serve

    serve(
        args.host,
        args.port,
        default_engine=args.engine,
        timeout=args.timeout,
        cron=not args.no_cron,
    )
    return 0


def _cmd_m3(args: argparse.Namespace) -> int:
    from tenantview.m3 import cmd_m3

    return cmd_m3(args)


def _cmd_probe_net(args: argparse.Namespace) -> int:
    from tenantview.probes import cmd_probe_net

    return cmd_probe_net(args)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=_prog(),
        description="TenantView control plane; Warden is the per-tenant filesystem view",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("exec", aliases=["x"], help="run a command in the employee Warden")
    _add_user(e, required=True)
    e.add_argument("--timeout", type=int, default=None)
    e.add_argument("--network", choices=("none", "host"), default="none")
    e.add_argument("argv", nargs=argparse.REMAINDER)
    e.set_defaults(func=cmd_exec)

    c = sub.add_parser("chat", aliases=["c"], help="agent loop against the OpenAI-compatible gateway")
    _add_user(c, required=True)
    c.add_argument("-m", "--message", help="one-shot user message; omit for REPL")
    c.add_argument("--session", help="resume / persist /profile/sessions/<id>.jsonl")
    c.add_argument("--max-steps", type=int, default=8)
    c.set_defaults(func=cmd_chat)

    h = sub.add_parser("hermes", aliases=["h"], help="run Hermes inside the employee Warden")
    _add_user(h, required=True)
    h.add_argument("-m", "--message", help="one-shot message")
    h.add_argument("--session", help="Hermes --continue name (create if missing)")
    h.add_argument("--timeout", type=int, default=300)
    h.add_argument("argv", nargs=argparse.REMAINDER)
    h.set_defaults(func=cmd_hermes)

    d0 = sub.add_parser("d0", help="D0 wrap-Warden probes (isolation + Qwen; Hermes if present)")
    _add_user(d0)
    d0.add_argument("--other", default="1699")
    d0.add_argument("--timeout", type=int, default=180)
    d0.set_defaults(func=cmd_d0)

    pr = sub.add_parser("probe", help="run M1 isolation smoke checks")
    _add_user(pr)
    pr.add_argument("--other", default="1699")
    pr.set_defaults(func=cmd_probe)

    h12 = sub.add_parser("h12", help="H1 Skill + H2 memory/session probes")
    _add_user(h12)
    h12.add_argument("--other", default="1699")
    h12.add_argument("--timeout", type=int, default=300)
    h12.set_defaults(func=_cmd_h12)

    oom = sub.add_parser("probe-oom", help="M2: cgroup/rlimit kills an over-memory task")
    _add_user(oom)
    oom.add_argument("--memory", default="64M")
    oom.add_argument("--timeout", type=int, default=30)
    oom.set_defaults(func=_cmd_probe_oom)

    srv = sub.add_parser("serve", aliases=["sv"], help="HTTP control plane (chat + jobs; production bind requires token)")
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=8787)
    srv.add_argument("--engine", choices=("hermes", "python"), default="hermes")
    srv.add_argument("--timeout", type=int, default=300)
    srv.add_argument("--no-cron", action="store_true", help="do not tick data/cron.json")
    srv.set_defaults(func=cmd_serve)

    h4 = sub.add_parser("h4", help="H4 control-plane probes (bind employeeId, isolation)")
    _add_user(h4)
    h4.add_argument("--other", default="1699")
    h4.add_argument("--timeout", type=int, default=180)
    h4.set_defaults(func=_cmd_h4)

    jobp = sub.add_parser("job", aliases=["j"], help="H5 jobs on the bound employee disk")
    job_sub = jobp.add_subparsers(dest="job_cmd", required=True)
    js = job_sub.add_parser("submit", aliases=["s"], help="accept immediately; run in the uid Warden")
    _add_user(js, required=True)
    js.add_argument("-m", "--message", default="")
    js.add_argument("--engine", choices=("hermes", "python"), default="hermes")
    js.add_argument("--session")
    js.add_argument("--timeout", type=int, default=300)
    js.add_argument("--wait", action="store_true")
    js.add_argument("argv", nargs=argparse.REMAINDER)
    js.set_defaults(func=cmd_job)
    jg = job_sub.add_parser("get", aliases=["g"])
    _add_user(jg, required=True)
    jg.add_argument("id")
    jg.set_defaults(func=cmd_job)
    jl = job_sub.add_parser("list", aliases=["ls"])
    _add_user(jl, required=True)
    jl.set_defaults(func=cmd_job)
    jc = job_sub.add_parser("cancel", aliases=["c"])
    _add_user(jc, required=True)
    jc.add_argument("id")
    jc.set_defaults(func=cmd_job)

    cron = sub.add_parser("cron-tick", aliases=["cron"], help="H5 fire control-plane cron (uid allowlist, no profile scan)")
    cron.add_argument("--force", action="store_true", help="ignore hour/minute")
    cron.add_argument("--id", help="only this cron entry id")
    cron.add_argument("--wait", action="store_true", default=True)
    cron.add_argument("--no-wait", action="store_false", dest="wait")
    cron.set_defaults(func=cmd_cron_tick)

    h5 = sub.add_parser("h5", help="H5 job/cron/知情 probes (no WeChat)")
    _add_user(h5)
    h5.add_argument("--other", default="1699")
    h5.set_defaults(func=_cmd_h5)

    s1 = sub.add_parser("s1", help="S-line: department skills, packs, shared uv")
    _add_user(s1)
    s1.add_argument("--other", default="1699")
    s1.set_defaults(func=_cmd_s1)

    ss = sub.add_parser("skills-sync", help="uv sync shared skill runtime (data/runtime/python)")
    ss.set_defaults(func=_cmd_skills_sync)

    m3 = sub.add_parser("m3", help="M3 A4 concurrent isolation + density vs short-lived Docker")
    _add_user(m3)
    m3.add_argument("--other", default="1699")
    m3.add_argument("--rounds", type=int, default=12)
    m3.add_argument("--samples", type=int, default=21)
    m3.add_argument("--concurrency", type=int, default=16)
    m3.add_argument("--skip-docker", action="store_true")
    m3.set_defaults(func=_cmd_m3)

    net = sub.add_parser("probe-net", help="P0: Warden network allowlist (Qwen only)")
    _add_user(net)
    net.set_defaults(func=_cmd_probe_net)
    return p


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)
