"""Сессии: журнал событий в JSONL, только дозапись (переживает kill -9).

Строки журнала:
  {"t": "meta", "cwd": ..., "backend": ..., "model": ..., "created": ...}   последняя побеждает
  {"t": "msg", "m": {...}}        сообщение истории
  {"t": "truncate", "n": N}       оставить первые N сообщений (откат, reset, clear)
  {"t": "usage", "in": .., "out": .., "ctx": ..}   последняя побеждает
Состояние = воспроизведение журнала. Оборванная последняя строка игнорируется.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from .i18n import t

from . import config

_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

_DEVICE = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)\s*(\.|$)", re.I)   # имена устройств Windows


def sessions_dir() -> Path:
    return config.home() / "sessions"


def clean_name(name):
    """Имя файла сессии: без символов, запрещённых в Windows."""
    name = _BAD.sub("_", name.strip()).strip(". ")
    if _DEVICE.match(name):
        name = "_" + name
    return name[:80]


def _auto_name():
    """Самое короткое свободное имя: s1, s2, s3."""
    taken = set()
    folder = sessions_dir()
    if folder.is_dir():
        taken = {p.stem for p in folder.glob("*.jsonl")}
    n = 1
    while f"s{n}" in taken:
        n += 1
    return f"s{n}"


def replay(lines):
    """Строки журнала -> (сообщения, usage, meta)."""
    messages, usage, meta = [], {}, {}
    for line in lines:
        try:
            ev = json.loads(line)
        except ValueError:
            continue                            # оборванная запись после падения
        t = ev.get("t")
        if t == "msg":
            messages.append(ev["m"])
        elif t == "truncate":
            del messages[ev["n"]:]
        elif t == "usage":
            usage = {k: ev[k] for k in ("in", "out", "ctx") if k in ev}
        elif t == "meta":
            meta = {k: v for k, v in ev.items() if k != "t"}
    return messages, usage, meta


def _read_lines(path):
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


class Session:
    def __init__(self, name=None):
        self.auto = not name
        self.name = clean_name(name) if name else _auto_name()
        if not self.name:
            self.auto = True
            self.name = _auto_name()
        self.path = sessions_dir() / (self.name + ".jsonl")
        self._claimed = False
        self._persisted = []        # сообщения, уже лежащие в журнале (сравниваем по идентичности)
        self._usage = None
        self._meta = None
        self._torn = False

    def exists(self):
        return self.path.exists()

    def claim(self):
        """Занять автоимя файлом. Если его уже забрали, берётся следующее."""
        if not self.auto or self._claimed:
            return self.name
        self.path.parent.mkdir(parents=True, exist_ok=True)
        while True:
            self.path = sessions_dir() / (self.name + ".jsonl")
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                self._claimed = True
                return self.name
            except FileExistsError:
                self.name = _auto_name()

    def release(self):
        """Пустая сессия, которую только что заняли и не использовали, не остаётся на диске."""
        if not (self.auto and self._claimed):
            return
        try:
            if self.path.exists() and self.path.stat().st_size == 0:
                self.path.unlink()
        except OSError:
            pass

    def rename_files(self, new):
        """Переносит журнал и трассировку. Имя уже проверено и ещё не занято."""
        from . import trace
        dest = sessions_dir() / (new + ".jsonl")
        src_t, dst_t = trace.path_for(self.name), trace.path_for(new)
        if self.path.exists() and self.path != dest:
            os.replace(self.path, dest)
        if src_t.exists() and src_t != dst_t:
            dst_t.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src_t, dst_t)
        self.name, self.path, self.auto = new, dest, False

    # --- запись -----------------------------------------------------------
    def sync(self, messages, usage, meta=None):
        """Дописывает в журнал то, что изменилось с прошлого раза."""
        events = []
        meta_now, usage_now = self._meta, self._usage
        new_meta = {**(self._meta or {}), "cwd": os.getcwd(), **(meta or {})}
        if self._meta is None or any(self._meta.get(k) != v for k, v in new_meta.items() if k != "created"):
            new_meta["created"] = (self._meta or {}).get("created") or time.strftime("%Y-%m-%d %H:%M:%S")
            events.append({"t": "meta", **new_meta})
            meta_now = new_meta
        p = 0
        while p < len(self._persisted) and p < len(messages) and self._persisted[p] is messages[p]:
            p += 1
        if p < len(self._persisted):
            events.append({"t": "truncate", "n": p})
        events += [{"t": "msg", "m": m} for m in messages[p:]]
        if usage != self._usage:
            events.append({"t": "usage", **usage})
            usage_now = dict(usage)
        if not events:
            return
        data = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(("\n" if self._torn else "") + data)
                f.flush()
        except OSError:
            self._torn = True           # могла остаться половина строки; состояние не двигаем, запишем снова
            raise
        self._torn = False
        self._meta, self._usage, self._persisted = meta_now, usage_now, list(messages)

    # --- чтение -----------------------------------------------------------
    def load(self):
        """-> (сообщения, usage, meta). Запоминает состояние журнала для последующей дозаписи."""
        messages, usage, meta = replay(_read_lines(self.path))
        self._persisted = list(messages)
        self._usage = dict(usage)
        self._meta = dict(meta) if meta else None
        return messages, usage, meta

    def info(self):
        """Краткая сводка для списка сессий."""
        messages, usage, meta = replay(_read_lines(self.path))
        preview = ""
        for m in messages:
            if m["role"] == "user" and isinstance(m["content"], str) and not m["content"].startswith("Summary of prior"):
                preview = m["content"].strip().replace("\n", " ")[:60]
                break
        return {"name": self.name, "mtime": self.path.stat().st_mtime, "messages": len(messages),
                "model": meta.get("model", ""), "backend": meta.get("backend", ""),
                "cwd": meta.get("cwd", ""), "preview": preview, "ctx": usage.get("ctx", 0)}

    def fork(self, new_name=None):
        """Новая сессия с копией текущего состояния (журнал родителя не трогается)."""
        child = Session(new_name)
        if not child.auto and child.exists():
            raise FileExistsError(t("session.exists", name=child.name))
        if child.auto:
            child.claim()
        messages, usage, meta = self.load() if self.exists() else ([], {}, {})
        meta = {k: v for k, v in meta.items() if k in ("backend", "model")}
        meta["forked_from"] = self.name
        child.sync(list(messages), usage, meta)
        return child

    # --- поиск ------------------------------------------------------------
    @classmethod
    def named(cls, name):
        s = cls(name)
        return s

    @classmethod
    def all(cls):
        """Все сессии, новые первыми."""
        files = sorted(sessions_dir().glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
        out = []
        for f in files:
            s = cls(f.stem)
            s.path = f
            out.append(s)
        return out

    @classmethod
    def last(cls):
        found = cls.all()
        return found[0] if found else None

    @classmethod
    def migrate_legacy(cls):
        """Сессии версий 0.0.1-0.2 (целый JSON) -> журнал JSONL. Старые файлы остаются на месте."""
        for f in sessions_dir().glob("*.json"):
            target = f.with_suffix(".jsonl")
            if target.exists():
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                s = cls(f.stem)
                s.sync(data["messages"], data.get("usage", {}),
                       {"backend": data.get("backend", ""), "model": data.get("model", ""),
                        "cwd": data.get("cwd", "")})
                os.utime(s.path, (f.stat().st_atime, f.stat().st_mtime))
            except (OSError, ValueError, KeyError):
                continue
