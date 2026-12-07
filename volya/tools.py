"""Инструменты модели: powershell и reset. Больше инструментов нет и не будет."""
from __future__ import annotations

import time
import uuid

from . import config, winproc

MAX_OUT = 20000  # символов вывода команды, которые видит модель

TOOLS = [
    {"name": "powershell",
     "description": ("Run a PowerShell command in the working directory. Returns combined stdout/stderr and exit code. "
                     "Output over 20000 chars is cut (head and tail) and the full text is saved to a file whose path "
                     "is shown (UTF-8: read it with Get-Content -Encoding UTF8). Use background=true for servers and other long-running processes: the command "
                     "starts detached, output goes to a log file, and you get its path and pid."),
     "input_schema": {"type": "object", "properties": {
         "command": {"type": "string"},
         "timeout": {"type": "integer", "description": "seconds, default 120; on timeout the whole process tree is killed"},
         "background": {"type": "boolean", "description": "start detached and return immediately"}},
         "required": ["command"]}},
    {"name": "reset",
     "description": ("Replace the whole conversation history with a summary you write. Use to free context. "
                     "Write it in the user's language; copy names, paths and identifiers exactly."),
     "input_schema": {"type": "object", "properties": {"summary": {"type": "string"}},
                      "required": ["summary"]}},
]


def limit_output(out, limit=MAX_OUT, save=True):
    """Усекает вывод до начала и конца; полный текст при save=True сохраняется в ~/.volya/out/."""
    if len(out) <= limit:
        return out
    path = None
    if save:
        try:
            d = config.home() / "out"
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.txt"
            path.write_text(out, encoding="utf-8")
        except OSError:
            path = None
    h = limit // 2
    note = f"...[truncated {len(out) - limit} chars" + (f"; full output saved to {path}" if path else "") + "]..."
    return out[:h] + "\n" + note + "\n" + out[-h:]


def run_command(args, cwd=None):
    """Выполняет вызов powershell. Ошибки аргументов возвращаются как текст для модели."""
    command = args.get("command")
    if not isinstance(command, str) or not command.strip():
        raw = args.get("_invalid_json")
        hint = f" (raw arguments: {raw})" if raw else ""
        return "[error: tool call needs a string argument `command`" + hint + "]"
    if args.get("background") is True:
        return winproc.start_background(command, cwd=cwd)
    timeout = args.get("timeout", 120)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        timeout = 120
    return limit_output(winproc.run_powershell(command, timeout=timeout, cwd=cwd))
