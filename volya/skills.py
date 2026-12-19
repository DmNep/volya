"""Навыки: markdown-файлы с инструкциями. Модель узнаёт о них из индекса в промпте и читает сама.

Где лежат: ~/.volya/skills/ (общие) и .volya/skills/ в рабочей папке (проектные, побеждают при совпадении имён).
Формат: имя.md или имя/SKILL.md. Необязательная шапка:
    ---
    name: deploy
    description: как выкатывать сервис
    ---
Без шапки описанием служит первая содержательная строка файла.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from . import config

MAX_SKILLS = 40
MAX_WORDS = 600


@dataclass
class Skill:
    name: str
    description: str
    path: Path
    project: bool = False


def _describe(text):
    """-> (name или '', description) из шапки или первой строки."""
    name = desc = ""
    m = re.match(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", text, re.S)
    body = text
    if m:
        for line in m.group(1).splitlines():
            k, _, v = line.partition(":")
            if k.strip().lower() == "name":
                name = v.strip().strip("'\"")
            elif k.strip().lower() == "description":
                desc = v.strip().strip("'\"")
        body = text[m.end():]
    if not desc:
        for line in body.splitlines():
            line = line.strip().lstrip("#").strip()
            if line:
                desc = line
                break
    return name, desc[:160]


def _scan(directory, project):
    found = {}
    if not directory.is_dir():
        return found
    for entry in sorted(directory.iterdir(), key=lambda p: p.name.lower()):
        if entry.is_file() and entry.suffix.lower() == ".md":
            path, default = entry, entry.stem
        elif entry.is_dir() and (entry / "SKILL.md").is_file():
            path, default = entry / "SKILL.md", entry.name
        else:
            continue
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")[:4000]   # BOM ломает разбор шапки
        except OSError:
            continue
        name, desc = _describe(text)
        name = name or default
        found[name.lower()] = Skill(name, desc, path, project)
    return found


def find(cwd):
    """Все навыки; проектные перекрывают общие. Сортировка по имени."""
    skills = _scan(config.home() / "skills", False)
    skills.update(_scan(Path(cwd) / ".volya" / "skills", True))
    return [skills[k] for k in sorted(skills)]


def index(cwd):
    """Текст для системного промпта или пустая строка, если навыков нет."""
    skills = find(cwd)
    if not skills:
        return ""
    lines, words, shown = [], 0, 0
    for s in skills:
        line = f"- {s.name}: {s.description} ({s.path})"
        words += len(line.split())
        if shown >= MAX_SKILLS or words > MAX_WORDS:
            break
        lines.append(line)
        shown += 1
    head = ("Skills: markdown files with instructions. When one is relevant to the task, read it first "
            "(Get-Content -Encoding UTF8 <path>) and follow it. You can create or edit skills yourself.\n")
    tail = ""
    if shown < len(skills):
        tail = (f"\n(+{len(skills) - shown} more; list them with Get-ChildItem -Recurse "
                f"'{config.home() / 'skills'}', '{Path(cwd) / '.volya' / 'skills'}')")
    return head + "\n".join(lines) + tail
