"""Resident HTTP control plane. Orchestrator stays up; tools still jail per turn."""

from __future__ import annotations

import json
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from tenantview.control import ChatError, bind_employee, chat
from tenantview.config import data_root, getenv, is_loopback_host, serve_token
from tenantview.jobs import cancel_job, list_jobs, load_job, snapshot, submit_job

MAX_BODY = 256 * 1024


class ChatHandler(BaseHTTPRequestHandler):
    server_version = "tenantview/0.2"

    def log_message(self, fmt: str, *args: object) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _check_token(self) -> str | None:
        expected = serve_token()
        if not expected:
            return None
        auth = self.headers.get("Authorization") or ""
        if auth == f"Bearer {expected}":
            return None
        return "unauthorized"

    def _health(self) -> dict[str, Any]:
        from tenantview import __version__
        from tenantview.hermes_wrap import hermes_binary

        return {
            "ok": True,
            "version": __version__,
            "engine": getattr(self.server, "default_engine", "hermes"),
            "hermes": bool(hermes_binary()),
            "data": str(data_root()),
            "slirp4netns": bool(shutil.which("slirp4netns")),
            "tun": Path("/dev/net/tun").exists(),
            "cron": bool(getattr(self.server, "cron_enabled", False)),
        }

    def _bind(self, body: dict | None = None) -> tuple[str, str]:
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        qid = (qs.get("employeeId") or qs.get("employee_id") or [None])[0]
        body_id = None
        if body:
            body_id = body.get("employeeId") or body.get("employee_id")
        return bind_employee(
            header_id=self.headers.get("X-Employee-Id") or self.headers.get("X-Employee-ID"),
            body_id=body_id or qid,
        )

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError as exc:
            raise ChatError(400, "bad Content-Length") from exc
        if length < 0 or length > MAX_BODY:
            raise ChatError(413, "body too large")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ChatError(400, "invalid JSON") from exc
        if not isinstance(body, dict):
            raise ChatError(400, "JSON object required")
        return body

    def do_GET(self) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path in {"/health", "/healthz", "/readyz"}:
            self._send(200, self._health())
            return
        denied = self._check_token()
        if denied and path.startswith("/v1/"):
            self._send(401, {"error": denied})
            return
        try:
            if path == "/v1/jobs":
                uid, source = self._bind()
                jobs = [snapshot(j) for j in list_jobs(uid)]
                self._send(200, {"employeeId": uid, "identitySource": source, "jobs": jobs})
                return
            if path.startswith("/v1/jobs/"):
                job_id = path.split("/")[-1]
                uid, source = self._bind()
                payload = snapshot(load_job(uid, job_id))
                payload["identitySource"] = source
                self._send(200, payload)
                return
        except ChatError as exc:
            self._send(exc.status, {"error": exc.error})
            return
        except Exception as exc:
            self._send(500, {"error": f"internal: {exc}"})
            return
        self._send(404, {"error": "not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        denied = self._check_token()
        if denied:
            self._send(401, {"error": denied})
            return
        try:
            if path == "/v1/chat":
                self._post_chat()
                return
            if path == "/v1/jobs":
                self._post_job()
                return
            if path.startswith("/v1/jobs/") and path.endswith("/cancel"):
                job_id = path.split("/")[-2]
                uid, source = self._bind(self._read_json() if int(self.headers.get("Content-Length") or "0") else {})
                payload = snapshot(cancel_job(uid, job_id))
                payload["identitySource"] = source
                self._send(200, payload)
                return
        except ChatError as exc:
            self._send(exc.status, {"error": exc.error})
            return
        except Exception as exc:
            self._send(500, {"error": f"internal: {exc}"})
            return
        self._send(404, {"error": "not found"})

    def _post_chat(self) -> None:
        body = self._read_json()
        uid, source = self._bind(body)
        default_engine = getattr(self.server, "default_engine", "hermes")
        timeout = int(getattr(self.server, "timeout_s", 300))
        max_steps = body.get("maxSteps", 8)
        try:
            max_steps = int(max_steps)
        except (TypeError, ValueError):
            raise ChatError(400, "maxSteps must be int") from None
        if max_steps < 1 or max_steps > 16:
            raise ChatError(400, "maxSteps out of range")
        session = body.get("session")
        if session is not None:
            session = str(session).strip() or None
        result = chat(
            uid,
            str(body.get("message") or ""),
            session=session,
            engine=str(body.get("engine") or default_engine),
            max_steps=max_steps,
            timeout=timeout,
            identity_source=source,
        )
        self._send(200, result)

    def _post_job(self) -> None:
        body = self._read_json()
        uid, source = self._bind(body)
        session = body.get("session")
        if session is not None:
            session = str(session).strip() or None
        timeout = body.get("timeout", getattr(self.server, "timeout_s", 300))
        try:
            timeout = int(timeout)
        except (TypeError, ValueError):
            raise ChatError(400, "timeout must be int") from None
        payload = submit_job(
            uid,
            message=str(body.get("message") or ""),
            engine=str(body.get("engine") or getattr(self.server, "default_engine", "hermes")),
            timeout=timeout,
            session=session,
            steps=body.get("steps"),
            source="http",
            wait=False,
        )
        self._send(
            202,
            {
                "employeeId": uid,
                "identitySource": source,
                "job": snapshot(payload),
                "events": payload.get("events") or [],
            },
        )


def make_server(
    host: str,
    port: int,
    *,
    default_engine: str = "hermes",
    timeout: int = 300,
    cron: bool = False,
) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer((host, port), ChatHandler)
    httpd.default_engine = default_engine
    httpd.timeout_s = timeout
    httpd.cron_enabled = cron
    return httpd


def guard_public_bind(host: str) -> None:
    if is_loopback_host(host):
        return
    if not serve_token():
        raise SystemExit(f"refusing to bind {host!r} without TENANTVIEW_SERVE_TOKEN")


def _cron_loop(stop: threading.Event) -> None:
    interval = int(getenv("CRON_INTERVAL") or "30")
    interval = max(5, min(interval, 3600))
    from tenantview.jobs import tick_cron

    while not stop.wait(interval):
        try:
            fired = tick_cron(wait=False)
            if fired:
                n = sum(1 for row in fired if row.get("job"))
                print(f"tenantview cron: started {n} job(s)", file=sys.stderr)
        except Exception as exc:
            print(f"tenantview cron: {exc}", file=sys.stderr)


def serve(
    host: str,
    port: int,
    *,
    default_engine: str = "hermes",
    timeout: int = 300,
    cron: bool = True,
) -> None:
    guard_public_bind(host)
    httpd = make_server(host, port, default_engine=default_engine, timeout=timeout, cron=cron)
    bound = httpd.server_address
    print(
        f"tenantview serve http://{bound[0]}:{bound[1]}  engine={default_engine} cron={int(cron)}",
        file=sys.stderr,
    )
    stop = threading.Event()
    ticker: threading.Thread | None = None
    if cron:
        ticker = threading.Thread(target=_cron_loop, args=(stop,), daemon=True)
        ticker.start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print(file=sys.stderr)
    finally:
        stop.set()
        httpd.server_close()
