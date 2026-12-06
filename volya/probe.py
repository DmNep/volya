"""Проверка подключённого сервера на деле: годится ли модель и движок для Volya. Команды модели не выполняются."""
from __future__ import annotations

from .backends import BackendError
from .tools import TOOLS

SYSTEM = "You are testing an API connection. Follow the instruction exactly and briefly."
COMMAND = "Write-Output 'проверка C:\\temp\\файл'"


def _call(backend, messages, thoughts):
    return backend.stream(SYSTEM, messages, TOOLS, on_thinking=thoughts.append)


def run(backend, out):
    """Прогоняет проверки, печатает отчёт через out(строка). -> True, если инструменты работают."""
    thoughts = []
    out(f"сервер: {backend.describe()}")
    window = getattr(backend, "context", 0)
    out(f"  окно контекста: {window or 'не сообщается (задайте context в config.toml)'}")

    def check(ok, title, detail=""):
        out(f"  [{'ok' if ok else 'НЕТ'}] {title}" + (f": {detail}" if detail else ""))
        return ok

    try:
        r = _call(backend, [{"role": "user", "content": "Reply with the single word: OK"}], thoughts)
    except BackendError as e:
        check(False, "текстовый ответ", str(e)[:300])
        return False
    text = "".join(b.get("text", "") for b in r.blocks if b["type"] == "text").strip()
    check(bool(text), "текстовый ответ", repr(text[:60]))
    check(not r.estimated, "usage от сервера", f"вход {r.tokens_in}, выход {r.tokens_out}" if not r.estimated
          else "не присылает, счётчик будет приблизительным")

    ask = {"role": "user", "content": f"Call the powershell tool with exactly this command, unchanged: {COMMAND}"}
    try:
        r = _call(backend, [ask], thoughts)
    except BackendError as e:
        check(False, "вызов инструмента", str(e)[:300])
        return False
    call = next((b for b in r.blocks if b["type"] == "tool_use"), None)
    if not check(bool(call) and call["name"] == "powershell", "вызов инструмента",
                 call["name"] if call else "модель ответила текстом"):
        return False
    got = call["input"].get("command")
    intact = check(isinstance(got, str) and "проверка" in got and "C:\\temp\\файл" in got,
                   "аргументы (кириллица и обратные слеши)", repr(got if got is not None else call["input"])[:120])

    history = [ask, {"role": "assistant", "content": r.blocks},
               {"role": "user", "content": [{"type": "tool_result", "tool_use_id": b["id"],
                                             "content": "secret number is 4721\n[exit 0]"}
                                            for b in r.blocks if b["type"] == "tool_use"]}]
    history[2]["content"][0]["content"] += "\nNow reply with the secret number only."
    try:
        r = _call(backend, history, thoughts)
        text = "".join(b.get("text", "") for b in r.blocks if b["type"] == "text")
        used = check("4721" in text, "результат инструмента доходит до модели", repr(text.strip()[:60]))
        if r.tokens_out and r.latency_s:
            out(f"  скорость (с учётом обработки промпта): {r.tokens_out / r.latency_s:.1f} ток/с")
    except BackendError as e:
        used = check(False, "результат инструмента доходит до модели", str(e)[:300])

    out(f"  размышления: {'приходят отдельно' if thoughts else 'не замечены'}")
    return intact and used


def suggestion(name, backend):
    """Готовый кусок config.toml."""
    lines = [f"[backend.{name}]", f'kind = "{backend.kind}"']
    if backend.kind == "openai":
        lines.append(f'base_url = "{backend.base_url}"')
    lines.append(f'model = "{backend.model}"')
    lines.append(f"context = {backend.context}" if backend.context else "# context = 32768   # сервер окно не сообщает")
    return "\n".join(lines)
