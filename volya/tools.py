"""Инструменты модели: powershell и reset. Больше инструментов нет и не будет."""
from __future__ import annotations

from . import winproc

MAX_OUT = 20000  # символов вывода команды, которые видит модель

TOOLS = [
    {"name": "powershell",
     "description": "Run a PowerShell command in the working directory. Returns combined stdout/stderr and exit code.",
     "input_schema": {"type": "object", "properties": {
         "command": {"type": "string"},
         "timeout": {"type": "integer", "description": "seconds, default 120"}},
         "required": ["command"]}},
    {"name": "reset",
     "description": "Replace the whole conversation history with a summary you write. Use to free context.",
     "input_schema": {"type": "object", "properties": {"summary": {"type": "string"}},
                      "required": ["summary"]}},
]


def limit_output(out, limit=MAX_OUT):
    if len(out) <= limit:
        return out
    h = limit // 2
    return out[:h] + f"\n...[truncated {len(out) - limit} chars]...\n" + out[-h:]


def run_command(args, cwd=None):
    """Выполняет вызов powershell. Ошибки аргументов возвращаются как текст для модели."""
    command = args.get("command")
    if not isinstance(command, str) or not command.strip():
        raw = args.get("_invalid_json")
        hint = f" (raw arguments: {raw})" if raw else ""
        return "[error: tool call needs a string argument `command`" + hint + "]"
    timeout = args.get("timeout", 120)
    if not isinstance(timeout, (int, float)) or timeout <= 0:
        timeout = 120
    return limit_output(winproc.run_powershell(command, timeout=timeout, cwd=cwd))
