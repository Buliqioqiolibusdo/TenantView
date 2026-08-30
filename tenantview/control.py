"""Control plane: bind employee id, then dispatch into that jail. Never trust the model."""

from __future__ import annotations

import threading
from typing import Any

from tenantview.config import data_root
from tenantview.paths import resolve
from tenantview.session import load_session, save_session, session_path

ENGINES = ("hermes", "python")
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


class ChatError(Exception):
    def __init__(self, status: int, error: str) -> None:
        super().__init__(error)
        self.status = status
        self.error = error


def employee_lock(uid: str) -> threading.Lock:
    with _LOCKS_GUARD:
        lock = _LOCKS.get(uid)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[uid] = lock
        return lock


def bind_employee(*, header_id: str | None, body_id: str | None) -> tuple[str, str]:
    """Header wins. Message text is never an identity source."""
    hid = (header_id or "").strip()
    bid = (body_id or "").strip()
    if hid:
        return hid, "header"
    if bid:
        return bid, "body"
    raise ChatError(400, "missing employeeId (X-Employee-Id or JSON employeeId)")


def _normalize_engine(raw: str | None, default: str) -> str:
    engine = (raw or default).strip().lower()
    if engine not in ENGINES:
        raise ChatError(400, f"unknown engine {engine!r} (want hermes|python)")
    return engine


def _python_chat(uid: str, message: str, *, session: str | None, max_steps: int) -> str:
    from tenantview.agent import run_turn

    history = None
    sess = None
    if session:
        try:
            sess = session_path(uid, session)
        except ValueError as exc:
            raise ChatError(400, str(exc)) from exc
        history = load_session(sess) or None
    answer, messages = run_turn(uid, message, history=history, max_steps=max_steps)
    if sess:
        save_session(sess, messages)
    return answer


def _hermes_chat(uid: str, message: str, *, session: str | None, timeout: int) -> str:
    from tenantview import warden
    from tenantview.hermes_wrap import hermes_argv_for_user, hermes_binary, seed_harness_home, wrap_spec

    if not hermes_binary():
        raise ChatError(503, "hermes is not installed")
    roots = resolve(uid, data_root())
    seed_harness_home(roots)
    result = warden.run(
        uid,
        hermes_argv_for_user(uid, message, roots=roots, session=session),
        spec=wrap_spec(with_hermes=True),
        timeout=timeout,
    )
    if result.timed_out:
        raise ChatError(504, "hermes timed out")
    if result.returncode != 0:
        err = (result.stderr or result.stdout).strip().replace("\n", " ")[:300]
        raise ChatError(502, f"hermes exit {result.returncode}: {err}")
    return result.stdout.strip()


def chat(
    uid: str,
    message: str,
    *,
    session: str | None = None,
    engine: str = "hermes",
    max_steps: int = 8,
    timeout: int = 300,
    identity_source: str = "body",
) -> dict[str, Any]:
    if not message or not str(message).strip():
        raise ChatError(400, "missing message")
    engine = _normalize_engine(engine, "hermes")
    try:
        resolve(uid, data_root())
    except ValueError as exc:
        raise ChatError(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise ChatError(404, str(exc)) from exc

    with employee_lock(uid):
        if engine == "python":
            from tenantview.openai_client import ModelError

            try:
                reply = _python_chat(uid, message, session=session, max_steps=max_steps)
            except ModelError as exc:
                raise ChatError(502, f"model error: {exc}") from exc
            except SystemExit as exc:
                raise ChatError(502, f"model error: {exc}") from exc
        else:
            reply = _hermes_chat(uid, message, session=session, timeout=timeout)

    return {
        "employeeId": uid,
        "session": session,
        "engine": engine,
        "identitySource": identity_source,
        "reply": reply,
    }
