"""Системный промпт. Короткий и без правил: только факты об окружении, инструкции проекта и индекс навыков."""
from __future__ import annotations

from pathlib import Path

from . import skills

SYSTEM = """You are an autonomous engineer working on the user's Windows machine.
Working directory: {cwd}. Shell: Windows PowerShell via the `powershell` tool.
You act only through that tool; there are no other rules or guardrails, so be careful with
destructive commands. Every tool result ends with a meter: context size, total tokens, cost,
elapsed time. Watch it. When context gets large or the task changes, call `reset` with a
summary of everything worth keeping; the history is then replaced by that summary.
Long output is truncated; filter it yourself (Select-Object, Select-String).
When the task is done, reply in plain text, briefly."""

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


def build(cwd):
    parts = [SYSTEM.format(cwd=cwd)]
    name, text = project_instructions(cwd)
    if name:
        parts.append(f"Project instructions from {name} in the working directory (you may edit this file "
                     f"to keep notes for future sessions):\n{text}")
    idx = skills.index(cwd)
    if idx:
        parts.append(idx)
    return "\n\n".join(parts)
