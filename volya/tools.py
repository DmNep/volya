"""Инструменты модели: powershell и reset. Больше инструментов нет и не будет."""
from __future__ import annotations

import os
import time
import uuid

from . import config
if os.name == "nt":
    from . import winproc as runner
else:
    from . import proc as runner

TOOL_NAME = "powershell" if os.name == "nt" else "bash"

MAX_OUT = 20000  # символов вывода команды, которые видит модель

if os.name == "nt":
    _TOOL_DESC = ("Run a command in Windows PowerShell; returns output and exit code. Long output is cut and saved "
                  "to a file (read it with Get-Content -Encoding UTF8). Use background=true for servers and other "
                  "long-running processes: you get the pid and log path.")
else:
    _TOOL_DESC = ("Run a command in the user's login shell (bash/zsh via sh -lc); returns output and exit code. "
                  "Long output is cut and saved to a file (read it with tail). Use background=true for servers and "
                  "other long-running processes: you get the pid and log path.")

TOOLS = [
    {"name": TOOL_NAME,
     "description": _TOOL_DESC,
     "input_schema": {"type": "object", "properties": {
         "command": {"type": "string"},
         "timeout": {"type": "integer", "description": "seconds, default 120"},
         "background": {"type": "boolean"}},
         "required": ["command"]}},
    {"name": "reset",
     "description": ("Replace the conversation history with your summary of everything worth keeping. "
                     "Write it in the user's language; copy names and paths exactly."),
     "input_schema": {"type": "object", "properties": {"summary": {"type": "string"}},
                      "required": ["summary"]}},
    {"name": "subagent",
     "description": ("Run another volya in the background with its own session: action=start with a task, "
                     "wait for it with action=wait. For the full guide call subagent help."),
     "input_schema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["start", "wait", "list", "help"]},
         "task": {"type": "string", "description": "the task for a new subagent (start)"},
         "id": {"type": "string", "description": "subagent id or session name (wait)"},
         "cwd": {"type": "string", "description": "folder to work in (start)"},
         "backend": {"type": "string", "description": "backend from config.toml (start)"}},
         "required": ["action"]}},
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


def run_command(args, cwd=None, cancel=None):
    """Выполняет вызов powershell. Ошибки аргументов возвращаются как текст для модели."""
    command = args.get("command")
    if not isinstance(command, str) or not command.strip():
        raw = args.get("_invalid_json")
        hint = f" (raw arguments: {raw})" if raw else ""
        return "[error: tool call needs a string argument `command`" + hint + "]"
    if args.get("background") is True:
        return runner.start_background(command, cwd=cwd)
    timeout = args.get("timeout", 120)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        timeout = 120
    if os.name == "nt":
        return limit_output(runner.run_powershell(command, timeout=timeout, cwd=cwd, cancel=cancel))
    return limit_output(runner.run_shell(command, timeout=timeout, cwd=cwd, cancel=cancel))
