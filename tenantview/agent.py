from __future__ import annotations

import json
import sys
from typing import Any, Callable

from tenantview.openai_client import ModelError, chat_completions
from tenantview.session import load_memory_excerpt
from tenantview.skills import format_skill_catalog
from tenantview.tools import TOOLS, dispatch

SYSTEM_PROMPT = """你是企业内部 Agent 的模型侧。当前绑定工号 {uid}。
你通过 harness 提供的工具行动；工具在按工号隔离的 jail 里执行，不是在宿主机上。

jail 内路径：
- /profile  本人工号持久目录（可写），含 workspace/ 与 skills/；shell 的 cwd 在此
- /skills   全公司公共 Skill（只读）；所属部门在 /skills/dept/<部门>/
- /runtime/python  共享 Skill 运行时（只读，不要 pip install）
其他工号的文件、未加入的部门 Skill 在本环境中不存在。不要尝试读取宿主机或他人路径。

需要读文件、列 Skill、改个人文件或执行命令时必须调用工具，不要假装已经执行。
要用某个 Skill 时，先 read_file 读它的 SKILL.md 再按步骤行动。
用户明确要求记住的内容，用 memory_write 写入 /profile/memory/MEMORY.md。
跑 Python 请用 python3 -I。跨回合只认落盘文件，不要依赖进程内变量。
"""


def build_system_prompt(uid: str) -> str:
    return (
        SYSTEM_PROMPT.format(uid=uid)
        + format_skill_catalog(uid)
        + load_memory_excerpt(uid)
    )


def _assistant_message(choice: dict[str, Any]) -> dict[str, Any]:
    msg = dict(choice.get("message") or {})
    # Drop null-only keys some gateways echo back in a way later turns reject.
    cleaned: dict[str, Any] = {"role": msg.get("role") or "assistant"}
    if msg.get("content"):
        cleaned["content"] = msg["content"]
    elif msg.get("tool_calls"):
        cleaned["content"] = None
    if msg.get("tool_calls"):
        cleaned["tool_calls"] = msg["tool_calls"]
    if msg.get("reasoning_content"):
        cleaned["reasoning_content"] = msg["reasoning_content"]
    return cleaned


def run_turn(
    uid: str,
    user_text: str,
    *,
    history: list[dict[str, Any]] | None = None,
    max_steps: int = 8,
    on_event: Callable[[str], None] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    log = on_event or (lambda _m: None)
    sys_prompt = build_system_prompt(uid)
    if history:
        messages: list[dict[str, Any]] = list(history)
        if messages and messages[0].get("role") == "system":
            messages[0] = {"role": "system", "content": sys_prompt}
        else:
            messages.insert(0, {"role": "system", "content": sys_prompt})
    else:
        messages = [{"role": "system", "content": sys_prompt}]
    messages.append({"role": "user", "content": user_text})

    final = ""
    for step in range(max_steps):
        try:
            payload = chat_completions(messages, tools=TOOLS)
        except ModelError:
            raise
        choices = payload.get("choices") or []
        if not choices:
            raise ModelError(f"empty model response: {json.dumps(payload)[:500]}")
        choice = choices[0]
        assistant = _assistant_message(choice)
        messages.append(assistant)
        tool_calls = assistant.get("tool_calls") or []
        if tool_calls:
            for call in tool_calls:
                fn = (call.get("function") or {})
                name = fn.get("name") or ""
                raw_args = fn.get("arguments") or "{}"
                log(f"[tool {step+1}] {name} {raw_args}")
                output = dispatch(uid, name, raw_args)
                log(output if len(output) < 500 else output[:500] + "\n...[truncated]")
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id") or "",
                        "name": name,
                        "content": output,
                    }
                )
            continue
        final = assistant.get("content") or ""
        break
    else:
        final = final or "(stopped: max tool steps reached)"
    return final, messages


def chat_once(uid: str, text: str, *, max_steps: int = 8) -> str:
    def emit(msg: str) -> None:
        print(msg, file=sys.stderr)

    try:
        answer, _ = run_turn(uid, text, max_steps=max_steps, on_event=emit)
    except ModelError as exc:
        raise SystemExit(f"model error: {exc}") from exc
    return answer
