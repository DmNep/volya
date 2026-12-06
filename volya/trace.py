"""Трассировка: каждый вызов модели и инструмента строкой JSONL в ~/.volya/trace/<сессия>.jsonl.

Пишется всегда, никуда не отправляется. Сбой записи не мешает работе.
"""
from __future__ import annotations

import json
import time

from . import config


def path_for(session_name):
    return config.home() / "trace" / f"{session_name}.jsonl"


def write(session_name, kind, **fields):
    event = {"t": kind, "ts": time.strftime("%Y-%m-%d %H:%M:%S"), **fields}
    try:
        path = path_for(session_name)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError:
        pass
