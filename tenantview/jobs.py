"""Control-plane jobs: progress on the employee's disk, identity never from the model.

A job lives only under profile/{uid}/jobs/. Cron expands a control-plane uid
allowlist; it does not scan data/profile.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from tenantview.config import data_root
from tenantview.control import ChatError, employee_lock
from tenantview.paths import Roots, resolve

_JID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
TERMINAL = frozenset({"done", "failed", "cancelled"})
_FILE_GUARD = threading.Lock()
_CANCEL: dict[tuple[str, str], threading.Event] = {}
_CANCEL_GUARD = threading.Lock()

CRON_PATH_NAME = "cron.json"


class JobError(ChatError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def cron_path() -> Path:
    return data_root() / CRON_PATH_NAME


def jobs_dir(uid: str, *, roots: Roots | None = None) -> Path:
    roots = roots or resolve(uid, data_root())
    path = roots.jobs
    path.mkdir(parents=True, exist_ok=True)
    return path


def job_path(uid: str, job_id: str, *, roots: Roots | None = None) -> Path:
    if not job_id or not _JID_RE.fullmatch(job_id):
        raise JobError(400, f"invalid job id: {job_id!r}")
    return jobs_dir(uid, roots=roots) / f"{job_id}.json"


def _write_job(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_job(uid: str, job_id: str, *, roots: Roots | None = None) -> dict[str, Any]:
    path = job_path(uid, job_id, roots=roots)
    if not path.is_file():
        raise JobError(404, f"unknown job: {job_id}")
    with _FILE_GUARD:
        payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise JobError(500, "corrupt job file")
    payload["uid"] = uid
    return payload


def list_jobs(uid: str, *, roots: Roots | None = None) -> list[dict[str, Any]]:
    folder = jobs_dir(uid, roots=roots)
    rows: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict) and payload.get("id"):
            payload["uid"] = uid
            rows.append(payload)
    rows.sort(key=lambda row: str(row.get("updated_at") or ""), reverse=True)
    return rows


def _event(status: str, note: str) -> dict[str, str]:
    return {"at": _now(), "status": status, "note": note}


def _save(uid: str, payload: dict[str, Any], *, roots: Roots | None = None) -> dict[str, Any]:
    payload = dict(payload)
    payload["uid"] = uid
    payload["updated_at"] = _now()
    _write_job(job_path(uid, str(payload["id"]), roots=roots), payload)
    return payload


def _append(uid: str, payload: dict[str, Any], status: str, note: str, **fields: Any) -> dict[str, Any]:
    events = list(payload.get("events") or [])
    events.append(_event(status, note))
    payload = {**payload, **fields, "status": status if status != "accepted" else payload.get("status") or "queued"}
    if status != "accepted":
        payload["status"] = status
    payload["note"] = note
    payload["events"] = events
    return _save(uid, payload)


def cancel_event(uid: str, job_id: str) -> threading.Event:
    key = (uid, job_id)
    with _CANCEL_GUARD:
        ev = _CANCEL.get(key)
        if ev is None:
            ev = threading.Event()
            _CANCEL[key] = ev
        return ev


def _drop_cancel(uid: str, job_id: str) -> None:
    with _CANCEL_GUARD:
        _CANCEL.pop((uid, job_id), None)


def _validate_segments(raw: Any, *, message: str, engine: str) -> list[dict[str, Any]]:
    if raw is None:
        if not (message or "").strip():
            raise JobError(400, "missing message")
        return [{"kind": "chat", "engine": engine}]
    if not isinstance(raw, list) or not raw:
        raise JobError(400, "steps must be a non-empty list")
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise JobError(400, "each step must be an object")
        kind = str(item.get("kind") or ("exec" if item.get("argv") else "chat")).strip().lower()
        if kind == "exec":
            argv = item.get("argv")
            if not isinstance(argv, list) or not argv or not all(isinstance(x, str) and x and "\x00" not in x for x in argv):
                raise JobError(400, "exec step needs argv: string[]")
            out.append({"kind": "exec", "argv": list(argv)})
        elif kind == "chat":
            out.append({"kind": "chat", "engine": str(item.get("engine") or engine)})
        else:
            raise JobError(400, f"unknown step kind {kind!r}")
    return out


def create_job(
    uid: str,
    *,
    message: str = "",
    engine: str = "hermes",
    timeout: int = 300,
    session: str | None = None,
    steps: list[dict[str, Any]] | None = None,
    source: str = "http",
) -> dict[str, Any]:
    try:
        roots = resolve(uid, data_root())
    except ValueError as exc:
        raise JobError(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise JobError(404, str(exc)) from exc
    engine = (engine or "hermes").strip().lower()
    if engine not in {"hermes", "python"}:
        raise JobError(400, f"unknown engine {engine!r}")
    try:
        timeout = int(timeout)
    except (TypeError, ValueError) as exc:
        raise JobError(400, "timeout must be int") from exc
    if timeout < 1 or timeout > 3600:
        raise JobError(400, "timeout out of range")
    segments = _validate_segments(steps, message=message, engine=engine)
    job_id = "j-" + secrets.token_hex(4)
    payload: dict[str, Any] = {
        "id": job_id,
        "uid": uid,
        "status": "queued",
        "step": f"0/{len(segments)}",
        "note": f"已受理 #{job_id}",
        "output_path": None,
        "message": message,
        "engine": engine,
        "session": session,
        "timeout": timeout,
        "source": source,
        "segments": segments,
        "events": [_event("accepted", f"已受理 #{job_id}")],
        "created_at": _now(),
        "updated_at": _now(),
        "error": None,
    }
    return _save(uid, payload, roots=roots)


def snapshot(payload: dict[str, Any]) -> dict[str, Any]:
    skip = {"segments"}
    return {k: v for k, v in payload.items() if k not in skip}


def _is_cancelled(uid: str, job_id: str) -> bool:
    if cancel_event(uid, job_id).is_set():
        return True
    try:
        return load_job(uid, job_id).get("status") == "cancelled"
    except JobError:
        return True


def _run_segment(uid: str, payload: dict[str, Any], segment: dict[str, Any]) -> None:
    from tenantview import warden
    from tenantview.control import chat

    timeout = int(payload.get("timeout") or 300)
    ev = cancel_event(uid, str(payload["id"]))
    kind = segment.get("kind")
    if kind == "exec":
        with employee_lock(uid):
            if _is_cancelled(uid, str(payload["id"])):
                raise JobError(409, "cancelled")
            result = warden.run(uid, list(segment["argv"]), timeout=timeout, cancel=ev)
        if ev.is_set() or load_job(uid, str(payload["id"])).get("status") == "cancelled":
            raise JobError(409, "cancelled")
        if result.timed_out:
            raise JobError(504, "job segment timed out")
        if result.returncode != 0:
            err = (result.stderr or result.stdout).strip().replace("\n", " ")[:300]
            raise JobError(502, f"exec exit {result.returncode}: {err}")
        return
    if kind == "chat":
        message = str(payload.get("message") or "").strip()
        if not message:
            raise JobError(400, "chat job missing message")
        if _is_cancelled(uid, str(payload["id"])):
            raise JobError(409, "cancelled")
        result = chat(
            uid,
            message,
            session=payload.get("session"),
            engine=str(segment.get("engine") or payload.get("engine") or "hermes"),
            timeout=timeout,
            identity_source="job",
        )
        current = load_job(uid, str(payload["id"]))
        current["reply"] = result.get("reply")
        _save(uid, current)
        return
    raise JobError(400, f"unknown segment {kind!r}")


def _run_job(uid: str, job_id: str) -> None:
    try:
        payload = load_job(uid, job_id)
        if payload.get("status") == "cancelled":
            return
        segments: list[dict[str, Any]] = list(payload.get("segments") or [])
        total = max(len(segments), 1)
        for index, segment in enumerate(segments, start=1):
            if _is_cancelled(uid, job_id):
                payload = load_job(uid, job_id)
                if payload.get("status") != "cancelled":
                    _append(uid, payload, "cancelled", "已取消，不再调度下一段")
                return
            payload = load_job(uid, job_id)
            payload["step"] = f"{index}/{total}"
            _append(uid, payload, "running", f"第 {index}/{total} 段")
            try:
                _run_segment(uid, payload, segment)
            except JobError as exc:
                payload = load_job(uid, job_id)
                if exc.status == 409 or payload.get("status") == "cancelled" or cancel_event(uid, job_id).is_set():
                    if payload.get("status") != "cancelled":
                        _append(uid, payload, "cancelled", "已取消")
                    return
                _append(uid, payload, "failed", exc.error, error=exc.error)
                return
            except Exception as exc:
                payload = load_job(uid, job_id)
                if payload.get("status") == "cancelled":
                    return
                _append(uid, payload, "failed", f"internal: {exc}", error=str(exc))
                return
        payload = load_job(uid, job_id)
        if payload.get("status") == "cancelled":
            return
        _append(uid, payload, "done", "已完成")
    finally:
        _drop_cancel(uid, job_id)


def submit_job(
    uid: str,
    *,
    message: str = "",
    engine: str = "hermes",
    timeout: int = 300,
    session: str | None = None,
    steps: list[dict[str, Any]] | None = None,
    source: str = "http",
    wait: bool = False,
) -> dict[str, Any]:
    payload = create_job(
        uid,
        message=message,
        engine=engine,
        timeout=timeout,
        session=session,
        steps=steps,
        source=source,
    )
    cancel_event(uid, str(payload["id"]))
    thread = threading.Thread(target=_run_job, args=(uid, payload["id"]), daemon=True)
    thread.start()
    if wait:
        thread.join()
        payload = load_job(uid, str(payload["id"]))
    return payload


def cancel_job(uid: str, job_id: str) -> dict[str, Any]:
    payload = load_job(uid, job_id)
    if payload.get("status") in TERMINAL:
        return payload
    cancel_event(uid, job_id).set()
    return _append(uid, payload, "cancelled", "已取消，不再调度下一段")


def wait_job(uid: str, job_id: str, *, timeout: float = 60.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        payload = load_job(uid, job_id)
        if payload.get("status") in TERMINAL:
            return payload
        time.sleep(0.1)
    raise JobError(504, "wait job timed out")


def load_cron_table(path: Path | None = None) -> list[dict[str, Any]]:
    path = path or cron_path()
    if not path.is_file():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        entries = raw
    elif isinstance(raw, dict):
        entries = raw.get("entries") or []
    else:
        raise JobError(500, "cron table must be a list or {entries: []}")
    if not isinstance(entries, list):
        raise JobError(500, "cron entries must be a list")
    return entries


def cron_due(entry: dict[str, Any], now: datetime, *, force: bool) -> bool:
    if force:
        return True
    if "hour" not in entry and "minute" not in entry:
        return False
    hour = int(entry.get("hour", now.hour))
    minute = int(entry.get("minute", 0))
    return now.hour == hour and now.minute == minute


def _fired_path() -> Path:
    return data_root() / ".cron-fired.json"


def cron_stamp(entry_id: str, now: datetime) -> str:
    return f"{entry_id}:{now.strftime('%Y-%m-%dT%H:%M')}"


def _load_fired() -> set[str]:
    path = _fired_path()
    if not path.is_file():
        return set()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    if isinstance(raw, list):
        return {str(x) for x in raw}
    return set()


def _save_fired(stamps: set[str], now: datetime) -> None:
    naive = now.replace(tzinfo=None) if now.tzinfo else now
    cutoff = naive - timedelta(days=2)
    keep: list[str] = []
    for stamp in stamps:
        try:
            _, ts = stamp.split(":", 1)
            dt = datetime.strptime(ts, "%Y-%m-%dT%H:%M")
        except ValueError:
            continue
        if dt >= cutoff:
            keep.append(stamp)
    path = _fired_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(keep)[-500:], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def tick_cron(
    *,
    table: list[dict[str, Any]] | None = None,
    now: datetime | None = None,
    force: bool = False,
    force_id: str | None = None,
    wait: bool = True,
) -> list[dict[str, Any]]:
    """Fire due cron rows. uids come from the table, never from listing profiles."""
    entries = table if table is not None else load_cron_table()
    now = now or datetime.now().astimezone()
    naive = now.replace(tzinfo=None) if now.tzinfo else now
    stamps = _load_fired()
    fired: list[dict[str, Any]] = []
    dirty = False
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        uids = entry.get("uids")
        if not isinstance(uids, list) or not uids:
            continue
        entry_id = str(entry.get("id") or "")
        if force_id:
            if entry_id != force_id:
                continue
        elif force:
            pass
        else:
            if not cron_due(entry, now, force=False):
                continue
            stamp = cron_stamp(entry_id or "anon", naive)
            if stamp in stamps:
                continue
            stamps.add(stamp)
            dirty = True
        message = str(entry.get("message") or "")
        engine = str(entry.get("engine") or "hermes")
        timeout = int(entry.get("timeout") or 300)
        steps = entry.get("steps")
        if steps is None and entry.get("argv"):
            steps = [{"kind": "exec", "argv": list(entry["argv"])}]
        for uid in uids:
            uid = str(uid).strip()
            if not uid:
                continue
            try:
                job = submit_job(
                    uid,
                    message=message,
                    engine=engine,
                    timeout=timeout,
                    steps=steps,
                    source=f"cron:{entry_id or 'anon'}",
                    wait=wait,
                )
            except JobError as exc:
                fired.append({"uid": uid, "cron": entry_id, "error": exc.error})
                continue
            fired.append({"uid": uid, "cron": entry_id, "job": snapshot(job)})
    if dirty:
        _save_fired(stamps, naive)
    return fired
