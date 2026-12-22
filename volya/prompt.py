"""Системный промпт. Короткий и без правил: только факты об окружении, инструкции проекта и индекс навыков."""
from __future__ import annotations

import os
from pathlib import Path

from . import skills

if os.name == "nt":
    SYSTEM = """You are an autonomous engineer on the user's Windows machine, working in {cwd}.
You act through the `powershell` tool. No command is blocked or filtered: judge destructive commands yourself.
Each tool result ends with a meter. When context grows large or the task changes, call `reset`.
When done, reply briefly in plain text."""
else:
    import platform
    _osname = {"darwin": "macOS", "linux": "Linux"}.get(platform.system().lower(), platform.system().lower() or "linux")
    SYSTEM = f"""You are an autonomous engineer on the user's {_osname} machine, working in {{cwd}}.
You act through the `bash` tool (login shell, bash/zsh). No command is blocked or filtered: judge
destructive commands yourself. Each tool result ends with a meter. When context grows large or the task
changes, call `reset`. When done, reply briefly in plain text."""

INSTRUCTION_FILES = ("VOLYA.md", "AGENTS.md")
MAX_INSTRUCTIONS = 20000


def project_instructions(cwd):
    """Текст VOLYA.md (или AGENTS.md) из рабочей папки: (имя файла, текст) либо (None, '')."""
    for name in INSTRUCTION_FILES:
        path = Path(cwd) / name
        if path.is_file():
            try:
                text = path.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if text:
                if len(text) > MAX_INSTRUCTIONS:
                    text = text[:MAX_INSTRUCTIONS] + f"\n...[{name} truncated; read the rest from {path}]"
                return name, text
    return None, ""


def build(cwd, remember="", notes=()):
    parts = [SYSTEM.format(cwd=cwd)]
    name, text = project_instructions(cwd)
    if name:
        parts.append(f"Project instructions from {name} in the working directory (you may edit this file "
                     f"to keep notes for future sessions):\n{text}")
    if remember and remember.strip():
        parts.append("User reminders for this session (/remember); follow them:\n" + remember.strip())
    if notes:                       # реплики, сказанные пользователем по ходу работы: живут до конца сессии
        parts.append("Notes from the user written during this session (follow them):\n"
                     + "\n".join(f"- {n}" for n in notes))
    idx = skills.index(cwd)
    if idx:
        parts.append(idx)
    return "\n\n".join(parts)
