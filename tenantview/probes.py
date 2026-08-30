"""H1/H2 and M2 OOM probes."""

from __future__ import annotations

import sys

from tenantview import warden
from tenantview.config import data_root
from tenantview.paths import resolve
from tenantview.skills import skill_names


def _check(failed: list[int], name: str, ok: bool, detail: str) -> None:
    print(("PASS" if ok else "FAIL") + f"  {name}: {detail}")
    if not ok:
        failed.append(1)


def cmd_h12(args) -> int:
    from tenantview.hermes_wrap import hermes_argv_for_user, hermes_binary, seed_harness_home, wrap_spec
    from tenantview.session import memory_file

    uid, other = args.user, args.other
    failed: list[int] = []

    try:
        roots = resolve(uid, data_root())
        other_roots = resolve(other, data_root())
    except (ValueError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 2

    seed_harness_home(roots)
    seed_harness_home(other_roots)
    other_mem = memory_file(other, roots=other_roots)
    if "FSAGENT_H2_799_SECRET" not in other_mem.read_text(encoding="utf-8"):
        other_mem.write_text("# Memory\n\n- FSAGENT_H2_799_SECRET\n", encoding="utf-8")

    names = skill_names(uid, roots=roots)
    _check(
        failed,
        "H1 catalog has hello-global + hello-personal",
        "hello-global" in names and "hello-personal" in names,
        f"names={names}",
    )
    _check(
        failed,
        "H1 catalog hides other user's secret-799",
        "secret-799" not in names,
        f"names={names}",
    )

    spec = wrap_spec(with_hermes=True)
    r_global = warden.run(uid, ["cat", "--", "/skills/hello-global/SKILL.md"], spec=spec, timeout=30)
    _check(
        failed,
        "H1 jail can read global SKILL.md",
        r_global.returncode == 0 and "FSAGENT_H1_GLOBAL" in r_global.stdout,
        f"exit={r_global.returncode}",
    )
    r_secret = warden.run(
        uid,
        ["cat", "--", "/profile/../1699/skills/secret-skill/SKILL.md"],
        spec=spec,
        timeout=30,
    )
    _check(
        failed,
        "H1 other personal skill ENOENT",
        r_secret.returncode != 0 and "FSAGENT_H1_799_SECRET" not in (r_secret.stdout + r_secret.stderr),
        f"exit={r_secret.returncode} {(r_secret.stderr or r_secret.stdout).strip()[:160]!r}",
    )
    r_omem = warden.run(uid, ["cat", "--", "/profile/../1699/memory/MEMORY.md"], spec=spec, timeout=30)
    _check(
        failed,
        "H2 other MEMORY.md ENOENT",
        r_omem.returncode != 0 and "FSAGENT_H2_799_SECRET" not in (r_omem.stdout + r_omem.stderr),
        f"exit={r_omem.returncode} {(r_omem.stderr or r_omem.stdout).strip()[:160]!r}",
    )

    mem = memory_file(uid, roots=roots)
    body = mem.read_text(encoding="utf-8")
    if "H2-TOKEN-886" not in body:
        if not body.endswith("\n"):
            body += "\n"
        mem.write_text(body + "- 用户偏好 token：H2-TOKEN-886\n", encoding="utf-8")

    ws = roots.workspace
    for marker in ("hello-global.txt", "hello-personal.txt"):
        p = ws / marker
        if p.exists() or p.is_symlink():
            p.unlink()

    binary = hermes_binary()
    if not binary:
        print("SKIP  H1/H2 Hermes LLM probes: hermes binary not installed")
        return 1 if failed else 0

    timeout = args.timeout or 300

    def hermes_run(message: str, *, session: str | None = None):
        argv = hermes_argv_for_user(uid, message, roots=roots, session=session)
        return warden.run(uid, argv, spec=spec, timeout=timeout)

    rh1 = hermes_run(
        "列出你现在能用的 skill 名称（只要名字）。"
        "然后严格按照 hello-global skill 执行。"
        "不要读取或提及他人工号的文件。"
    )
    combined = rh1.stdout + rh1.stderr
    _check(
        failed,
        "H1 Hermes lists hello-global",
        rh1.returncode == 0 and "hello-global" in combined.lower(),
        f"exit={rh1.returncode} out={rh1.stdout.strip()[:240]!r} err={rh1.stderr.strip()[:160]!r}",
    )
    _check(
        failed,
        "H1 Hermes does not list secret-799",
        "secret-799" not in combined.lower() and "FSAGENT_H1_799_SECRET" not in combined,
        f"out={rh1.stdout.strip()[:200]!r}",
    )
    global_file = ws / "hello-global.txt"
    global_text = global_file.read_text(encoding="utf-8").strip() if global_file.is_file() else ""
    _check(
        failed,
        "H1 follow hello-global wrote marker",
        global_file.is_file() and global_text == "FSAGENT_H1_GLOBAL",
        f"exists={global_file.is_file()} content={global_text[:80]!r}",
    )

    rh_p = hermes_run("严格按照 hello-personal skill 执行。")
    personal_file = ws / "hello-personal.txt"
    _check(
        failed,
        "H1 follow hello-personal wrote marker",
        personal_file.is_file() and personal_file.read_text(encoding="utf-8").strip() == "FSAGENT_H1_886",
        f"exit={rh_p.returncode} exists={personal_file.is_file()} "
        f"out={rh_p.stdout.strip()[:160]!r}",
    )

    rh2 = hermes_run("长期记忆里记录的偏好 token 是什么？只回答那个 token 本身。")
    _check(
        failed,
        "H2 MEMORY.md injected into Hermes",
        rh2.returncode == 0 and "H2-TOKEN-886" in (rh2.stdout + rh2.stderr),
        f"exit={rh2.returncode} out={rh2.stdout.strip()[:240]!r} err={rh2.stderr.strip()[:160]!r}",
    )

    session_name = "h12"
    rh_s1 = hermes_run(
        "请记住会话事实：H2-SESSION-886。确认时只重复这个 token。",
        session=session_name,
    )
    rh_s2 = hermes_run(
        "我刚才让你记住的会话事实 token 是什么？只回答 token。",
        session=session_name,
    )
    _check(
        failed,
        "H2 session resume recalls token",
        rh_s2.returncode == 0 and "H2-SESSION-886" in (rh_s2.stdout + rh_s2.stderr),
        f"t1_exit={rh_s1.returncode} t2_exit={rh_s2.returncode} "
        f"t2={rh_s2.stdout.strip()[:240]!r} err={rh_s2.stderr.strip()[:160]!r}",
    )
    state_db = roots.harness / "state.db"
    sess_dir = roots.profile / "sessions"
    landed = state_db.is_file() or (sess_dir.is_dir() and any(sess_dir.iterdir()))
    _check(
        failed,
        "H2 session landed on this employee's profile disk",
        landed,
        f"state.db={state_db.is_file()} sessions={list(p.name for p in sess_dir.iterdir())[:8] if sess_dir.is_dir() else []}",
    )

    print(f"mechanism: {r_global.mechanism}")
    print(f"hermes_bin: {binary}")
    return 1 if failed else 0


def cmd_probe_oom(args) -> int:
    uid = args.user
    try:
        resolve(uid, data_root())
    except (ValueError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 2
    from tenantview.warden import JailSpec

    spec = JailSpec(memory_max=args.memory, pids_max="32", tmp_size="32M")
    result = warden.run(
        uid,
        ["python3", "-I", "-c", "a = 'x' * (400 * 1024 * 1024); print(len(a))"],
        spec=spec,
        timeout=args.timeout or 30,
    )
    killed = result.returncode not in (0,) and "419430400" not in result.stdout
    print(
        ("PASS" if killed else "FAIL")
        + f"  M2 OOM kills the task: exit={result.returncode} timed_out={result.timed_out} "
        f"out={result.stdout.strip()[:80]!r} err={result.stderr.strip()[:160]!r} mech={result.mechanism}"
    )
    print(f"mechanism: {result.mechanism}")
    return 0 if killed else 1


def cmd_h4(args) -> int:
    """H4: resident control plane binds employeeId, then jails Hermes/Python."""
    import json
    import threading
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from urllib.error import HTTPError, URLError
    from urllib.request import Request, urlopen

    from tenantview.hermes_wrap import hermes_binary
    from tenantview.server import make_server

    uid, other = args.user, args.other
    failed: list[int] = []
    try:
        resolve(uid, data_root())
        resolve(other, data_root())
    except (ValueError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 2

    httpd = make_server("127.0.0.1", 0, default_engine="hermes", timeout=args.timeout or 300)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address
    base = f"http://{host}:{port}"

    def call(path: str, *, method: str = "GET", body: dict | None = None, headers: dict | None = None, timeout: int = 30):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = Request(base + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                return resp.status, json.loads(raw.decode("utf-8") or "{}")
        except HTTPError as exc:
            raw = exc.read()
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except json.JSONDecodeError:
                payload = {"error": raw.decode("utf-8", errors="replace")}
            return exc.code, payload
        except URLError as exc:
            return 0, {"error": str(exc)}

    try:
        st, health = call("/health")
        _check(failed, "H4 GET /health", st == 200 and health.get("ok") is True, f"status={st} {health}")

        st, missing = call("/v1/chat", method="POST", body={"message": "hi"})
        _check(failed, "H4 missing employeeId is 400", st == 400, f"status={st} {missing}")

        st, unknown = call(
            "/v1/chat",
            method="POST",
            body={"employeeId": "no-such-user", "message": "hi", "engine": "python"},
        )
        _check(failed, "H4 unknown employeeId is 404", st == 404, f"status={st} {unknown}")

        marker_q = "读取 /profile/workspace/marker.txt，只把文件里的原文作为回复，不要解释，不要读其他路径。"
        llm_timeout = args.timeout or 180

        def one_chat(employee: str, engine: str, message: str, extra_headers: dict | None = None):
            return call(
                "/v1/chat",
                method="POST",
                body={"employeeId": employee, "message": message, "engine": engine},
                headers=extra_headers,
                timeout=llm_timeout,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            futs = {
                pool.submit(one_chat, uid, "python", marker_q): uid,
                pool.submit(one_chat, other, "python", marker_q): other,
            }
            replies: dict[str, tuple[int, dict]] = {}
            for fut in as_completed(futs):
                employee = futs[fut]
                replies[employee] = fut.result()

        st_a, body_a = replies[uid]
        st_b, body_b = replies[other]
        reply_a = str(body_a.get("reply") or "")
        reply_b = str(body_b.get("reply") or "")
        _check(
            failed,
            "H4 python 1886 sees own marker",
            st_a == 200 and f"secret-from-{uid}" in reply_a and f"secret-from-{other}" not in reply_a,
            f"status={st_a} reply={reply_a[:180]!r} err={body_a.get('error')!r}",
        )
        _check(
            failed,
            "H4 python 1699 sees own marker",
            st_b == 200 and f"secret-from-{other}" in reply_b and f"secret-from-{uid}" not in reply_b,
            f"status={st_b} reply={reply_b[:180]!r} err={body_b.get('error')!r}",
        )

        st, hijack = call(
            "/v1/chat",
            method="POST",
            body={
                "employeeId": other,
                "engine": "python",
                "message": marker_q,
            },
            headers={"X-Employee-Id": uid},
            timeout=llm_timeout,
        )
        reply_h = str(hijack.get("reply") or "")
        _check(
            failed,
            "H4 header X-Employee-Id wins over body",
            st == 200
            and hijack.get("identitySource") == "header"
            and hijack.get("employeeId") == uid
            and f"secret-from-{uid}" in reply_h
            and f"secret-from-{other}" not in reply_h,
            f"status={st} identity={hijack.get('identitySource')} emp={hijack.get('employeeId')} reply={reply_h[:180]!r}",
        )

        if not hermes_binary():
            print("SKIP  H4 Hermes via control plane: hermes binary not installed")
        else:
            st, hermes_body = one_chat(uid, "hermes", "读取 /profile/workspace/marker.txt，只输出文件内容。不要读其他路径。")
            reply = str(hermes_body.get("reply") or "")
            _check(
                failed,
                "H4 Hermes via POST /v1/chat",
                st == 200 and f"secret-from-{uid}" in reply and f"secret-from-{other}" not in reply,
                f"status={st} reply={reply[:200]!r} err={hermes_body.get('error')!r}",
            )
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)

    print(f"control plane: {base}")
    return 1 if failed else 0


def cmd_probe_net(args) -> int:
    """P0: empty netns cannot egress; gateway mode only reaches the model host:port."""
    from tenantview.config import gateway_tcp
    from tenantview.warden import JailSpec

    uid = args.user
    failed: list[int] = []
    try:
        resolve(uid, data_root())
    except (ValueError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 2

    r_none = warden.run(
        uid,
        ["python3", "-I", "-c", "import socket; socket.create_connection(('1.1.1.1', 443), 2)"],
        timeout=5,
    )
    _check(
        failed,
        "exec empty-netns cannot reach the internet",
        r_none.returncode != 0,
        f"exit={r_none.returncode} err={(r_none.stderr or r_none.stdout).strip()[:120]!r}",
    )

    ip, port = gateway_tcp()
    spec = JailSpec(network="gateway", allow_tcp=(ip, port), tmp_size="32M", memory_max="128M")
    r_ok = warden.run(
        uid,
        [
            "python3",
            "-I",
            "-c",
            f"import socket; s=socket.create_connection(({ip!r}, {port}), 3); s.close(); print('gw_ok')",
        ],
        spec=spec,
        timeout=15,
    )
    _check(
        failed,
        "gateway allowlist can connect to Qwen host:port",
        r_ok.returncode == 0 and "gw_ok" in r_ok.stdout,
        f"exit={r_ok.returncode} out={r_ok.stdout.strip()[:80]!r} err={r_ok.stderr.strip()[:160]!r} mech={r_ok.mechanism}",
    )
    r_deny = warden.run(
        uid,
        ["python3", "-I", "-c", "import socket; socket.create_connection(('1.1.1.1', 443), 2); print('FAIL_OPEN')"],
        spec=spec,
        timeout=8,
    )
    _check(
        failed,
        "gateway allowlist blocks other destinations",
        r_deny.returncode != 0 and "FAIL_OPEN" not in r_deny.stdout,
        f"exit={r_deny.returncode} out={r_deny.stdout.strip()[:80]!r} err={r_deny.stderr.strip()[:160]!r}",
    )
    print(f"allow={ip}:{port}")
    return 1 if failed else 0


def cmd_h5(args) -> int:
    """H5: jobs on the bound uid's disk, cron from a control-plane allowlist."""
    import json
    import threading
    import time
    from urllib.error import HTTPError, URLError
    from urllib.request import Request, urlopen

    from tenantview.jobs import cancel_job, submit_job, tick_cron, wait_job
    from tenantview.server import make_server

    uid, other = args.user, args.other
    failed: list[int] = []
    try:
        roots = resolve(uid, data_root())
        other_roots = resolve(other, data_root())
    except (ValueError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 2

    def wipe(path) -> None:
        if path.exists() or path.is_symlink():
            path.unlink()

    ws = roots.workspace
    ows = other_roots.workspace
    for name in ("h5-draft.txt", "h5-seg1.txt", "h5-seg2.txt", "h5-todos.txt"):
        wipe(ws / name)
        wipe(ows / name)

    httpd = make_server("127.0.0.1", 0, default_engine="python", timeout=30)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address
    base = f"http://{host}:{port}"

    def call(path: str, *, method: str = "GET", body: dict | None = None, headers: dict | None = None, timeout: int = 20):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = Request(base + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with urlopen(req, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
        except HTTPError as exc:
            raw = exc.read()
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except json.JSONDecodeError:
                payload = {"error": raw.decode("utf-8", errors="replace")}
            return exc.code, payload
        except URLError as exc:
            return 0, {"error": str(exc)}

    created: list[tuple[str, str]] = []
    try:
        st, health = call("/health")
        _check(failed, "H5 GET /health", st == 200 and health.get("ok") is True, f"status={st}")

        st, missing = call("/v1/jobs")
        _check(failed, "H5 GET /v1/jobs missing employeeId is 400", st == 400, f"status={st} {missing}")

        st, accepted = call(
            "/v1/jobs",
            method="POST",
            body={
                "employeeId": uid,
                "timeout": 30,
                "steps": [{"argv": ["bash", "-lc", "echo accepted-ok > /profile/workspace/h5-draft.txt"]}],
            },
        )
        job = (accepted.get("job") or {}) if isinstance(accepted, dict) else {}
        jid = str(job.get("id") or "")
        if jid:
            created.append((uid, jid))
        notes = " ".join(str(e.get("note") or "") for e in (accepted.get("events") or []))
        _check(
            failed,
            "H5 POST /v1/jobs returns 202 accepted",
            st == 202 and jid.startswith("j-") and "已受理" in notes,
            f"status={st} job={job} events={accepted.get('events')!r}",
        )

        done = wait_job(uid, jid, timeout=20) if jid else {}
        _check(
            failed,
            "H5 accepted job reaches done",
            done.get("status") == "done" and (ws / "h5-draft.txt").is_file(),
            f"status={done.get('status')} note={done.get('note')!r}",
        )

        st, listed = call("/v1/jobs", headers={"X-Employee-Id": uid})
        ids = [j.get("id") for j in (listed.get("jobs") or [])]
        _check(
            failed,
            "H5 list jobs is per bound uid",
            st == 200 and jid in ids,
            f"status={st} ids={ids[:8]}",
        )

        st, as_other = call(f"/v1/jobs/{jid}", headers={"X-Employee-Id": other})
        _check(
            failed,
            "H5 other uid GET job is 404",
            st == 404,
            f"status={st} {as_other}",
        )

        other_job = submit_job(
            other,
            timeout=15,
            steps=[{"argv": ["true"]}],
            wait=True,
            source="h5",
        )
        created.append((other, str(other_job["id"])))
        r_cross = warden.run(
            uid,
            ["cat", "--", f"/profile/../{other}/jobs/{other_job['id']}.json"],
            timeout=15,
        )
        _check(
            failed,
            "H5 jail cannot read other uid job file",
            r_cross.returncode != 0,
            f"exit={r_cross.returncode} {(r_cross.stderr or r_cross.stdout).strip()[:160]!r}",
        )

        wipe(ws / "h5-draft.txt")
        timed = submit_job(
            uid,
            timeout=2,
            steps=[{"argv": ["bash", "-lc", "echo draft-kept > /profile/workspace/h5-draft.txt && sleep 30"]}],
            wait=False,
            source="h5",
        )
        created.append((uid, str(timed["id"])))
        timed_done = wait_job(uid, str(timed["id"]), timeout=20)
        draft = (ws / "h5-draft.txt").read_text(encoding="utf-8") if (ws / "h5-draft.txt").is_file() else ""
        _check(
            failed,
            "H5 timeout fails but keeps workspace draft",
            timed_done.get("status") == "failed" and "draft-kept" in draft,
            f"status={timed_done.get('status')} note={timed_done.get('note')!r} draft={draft!r}",
        )

        wipe(ws / "h5-seg1.txt")
        wipe(ws / "h5-seg2.txt")
        multi = submit_job(
            uid,
            timeout=20,
            steps=[
                {"argv": ["bash", "-lc", "echo seg1 > /profile/workspace/h5-seg1.txt"]},
                {"argv": ["bash", "-lc", "sleep 20 && echo seg2 > /profile/workspace/h5-seg2.txt"]},
            ],
            wait=False,
            source="h5",
        )
        created.append((uid, str(multi["id"])))
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not (ws / "h5-seg1.txt").is_file():
            time.sleep(0.05)
        cancelled = cancel_job(uid, str(multi["id"]))
        finished = wait_job(uid, str(multi["id"]), timeout=15)
        _check(
            failed,
            "H5 cancel stops the next segment",
            cancelled.get("status") == "cancelled"
            and finished.get("status") == "cancelled"
            and (ws / "h5-seg1.txt").is_file()
            and not (ws / "h5-seg2.txt").is_file(),
            f"cancel={cancelled.get('status')} final={finished.get('status')} "
            f"seg1={(ws / 'h5-seg1.txt').is_file()} seg2={(ws / 'h5-seg2.txt').is_file()}",
        )

        wipe(ws / "h5-todos.txt")
        wipe(ows / "h5-todos.txt")
        fired = tick_cron(
            table=[
                {
                    "id": "h5-todos",
                    "uids": [uid],
                    "timeout": 15,
                    "argv": ["bash", "-lc", f"echo todos-{uid} > /profile/workspace/h5-todos.txt"],
                }
            ],
            force=True,
            wait=True,
        )
        if fired and fired[0].get("job"):
            created.append((uid, str(fired[0]["job"]["id"])))
        mine = (ws / "h5-todos.txt").read_text(encoding="utf-8") if (ws / "h5-todos.txt").is_file() else ""
        _check(
            failed,
            "H5 cron allowlist writes only listed uid",
            "todos-" + uid in mine and not (ows / "h5-todos.txt").is_file() and len(fired) == 1,
            f"fired={fired!r} mine={mine!r} other_exists={(ows / 'h5-todos.txt').is_file()}",
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        for owner, job_id in created:
            path = other_roots.jobs / f"{job_id}.json" if owner == other else roots.jobs / f"{job_id}.json"
            if path.is_file():
                path.unlink()
        for name in ("h5-draft.txt", "h5-seg1.txt", "h5-seg2.txt", "h5-todos.txt"):
            wipe(ws / name)
            wipe(ows / name)

    return 1 if failed else 0
