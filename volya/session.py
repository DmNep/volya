"""Хранение сессий. В 0.3 формат станет JSONL; пока целый JSON-файл на сессию."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import config


def sessions_dir() -> Path:
    return config.home() / "sessions"


class Session:
    def __init__(self, path: Path | None = None):
        self.path = path or sessions_dir() / (time.strftime("%Y%m%d-%H%M%S") + ".json")

    @property
    def name(self):
        return self.path.stem

    def save(self, messages, usage, meta=None):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"cwd": os.getcwd(), "usage": usage, "messages": messages, **(meta or {})}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def load(self):
        data = json.loads(self.path.read_text(encoding="utf-8"))
        return data["messages"], data.get("usage", {})

    @classmethod
    def last(cls):
        files = sorted(sessions_dir().glob("*.json"))
        return cls(files[-1]) if files else None
