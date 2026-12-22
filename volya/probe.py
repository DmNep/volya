"""Проверка подключённого сервера на деле: годится ли модель и движок для Volya. Команды модели не выполняются."""
from __future__ import annotations

import os

from .backends import BackendError
from .i18n import t
from .tools import TOOLS

SYSTEM = "You are testing an API connection. Follow the instruction exactly and briefly."
if os.name == "nt":
    TOOL = "powershell"
    COMMAND = "Write-Output 'проверка C:\\temp\\файл'"
    EXPECTS = ("проверка", "C:\\temp\\файл")
else:
    TOOL = "bash"
    COMMAND = "echo 'проверка /tmp/файл'"
    EXPECTS = ("проверка", "/tmp/файл")


def ALL_OK(got):
    return isinstance(got, str) and all(e in got for e in EXPECTS)


def _call(backend, messages, thoughts):
    return backend.stream(SYSTEM, messages, TOOLS, on_thinking=thoughts.append)


def run(backend, out):
    """Прогоняет проверки, печатает отчёт через out(строка). -> True, если инструменты работают."""
    thoughts = []
    out(t("probe.server", model=backend.describe()))
    window = getattr(backend, "context", 0)
    out(t("probe.window", window=window or t("probe.no_window")))

    def check(ok, title, detail=""):
        out(f"  [{'ok' if ok else t('probe.no')}] {title}" + (f": {detail}" if detail else ""))
        return ok

    try:
        r = _call(backend, [{"role": "user", "content": "Reply with the single word: OK"}], thoughts)
    except BackendError as e:
        check(False, t("probe.text"), str(e)[:300])
        return False
    text = "".join(b.get("text", "") for b in r.blocks if b["type"] == "text").strip()
    check(bool(text), t("probe.text"), repr(text[:60]))
    check(not r.estimated, t("probe.usage"), t("probe.tokens", tin=r.tokens_in, tout=r.tokens_out) if not r.estimated
          else t("probe.no_usage"))

    ask = {"role": "user", "content": f"Call the {TOOL} tool with exactly this command, unchanged: {COMMAND}"}
    try:
        r = _call(backend, [ask], thoughts)
    except BackendError as e:
        check(False, t("probe.call"), str(e)[:300])
        return False
    call = next((b for b in r.blocks if b["type"] == "tool_use"), None)
    if not check(bool(call) and call["name"] == TOOL, t("probe.call"),
                 call["name"] if call else t("probe.answered_text")):
        return False
    got = call["input"].get("command")
    intact = check(isinstance(got, str) and ALL_OK(got),
                   t("probe.args"), repr(got if got is not None else call["input"])[:120])

    history = [ask, {"role": "assistant", "content": r.blocks},
               {"role": "user", "content": [{"type": "tool_result", "tool_use_id": b["id"],
                                             "content": "secret number is 4721\n[exit 0]"}
                                            for b in r.blocks if b["type"] == "tool_use"]}]
    history[2]["content"][0]["content"] += "\nNow reply with the secret number only."
    try:
        r = _call(backend, history, thoughts)
        text = "".join(b.get("text", "") for b in r.blocks if b["type"] == "text")
        used = check("4721" in text, t("probe.result"), repr(text.strip()[:60]))
        if r.tokens_out and r.latency_s:
            out(t("probe.speed", tps=r.tokens_out / r.latency_s))
    except BackendError as e:
        used = check(False, t("probe.result"), str(e)[:300])

    out(t("probe.thinking", state=t("probe.thinking_yes" if thoughts else "probe.thinking_no")))
    return intact and used


def suggestion(name, backend):
    """Готовый кусок config.toml."""
    lines = [f"[backend.{name}]", f'kind = "{backend.kind}"']
    if backend.kind == "openai":
        lines.append(f'base_url = "{backend.base_url}"')
    lines.append(f'model = "{backend.model}"')
    if getattr(backend, "reasoning_history", False):
        lines.append("reasoning_history = true")
        lines.append("think_tags = false")
        if not getattr(backend, "max_tokens", 0):
            lines.append("max_tokens = 0")
    lines.append(f"context = {backend.context}" if backend.context else t("probe.silent_window"))
    return "\n".join(lines)
