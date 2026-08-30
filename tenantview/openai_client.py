from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from tenantview.config import model_config


class ModelError(RuntimeError):
    pass


def chat_completions(
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    timeout: int = 120,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        base, key, model = model_config()
    except SystemExit as exc:
        raise ModelError(str(exc) or "missing TENANTVIEW_BASE_URL or TENANTVIEW_API_KEY") from exc
    body: dict[str, Any] = {"model": model, "messages": messages}
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    if extra:
        body.update(extra)
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=data,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:800]
        raise ModelError(f"HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise ModelError(f"request failed: {exc}") from exc
    try:
        payload = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise ModelError("gateway returned non-JSON") from exc
    if "error" in payload and "choices" not in payload:
        raise ModelError(str(payload["error"]))
    return payload
