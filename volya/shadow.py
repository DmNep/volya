"""Откат хода: скрытый git-репозиторий со снимками рабочей папки перед каждым ходом.

Репозиторий лежит в ~/.volya/shadow/<хеш папки> и не затрагивает git самого проекта.
Снимок учитывает .gitignore проекта. Вне рабочей папки и игнорируемые файлы не откатываются.
Стек отката хранится рядом, отдельно для каждой сессии, и переживает перезапуск.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

from . import config

TIMEOUT = 30          # секунд на снимок; большие папки (дом, диск) под откат не подходят
DEPTH = 20            # сколько ходов можно откатить
MAX_DIRS = 20000      # в папках крупнее пустые каталоги после отката не убираются


class ShadowError(Exception):
    pass


class Shadow:
    def __init__(self, workdir=None):
        self.workdir = Path(workdir or os.getcwd()).resolve()
        digest = hashlib.sha1(str(self.workdir).lower().encode("utf-8")).hexdigest()[:12]
        self.git_dir = config.home() / "shadow" / digest
        self.session = ""
        self.stack = []     # {n, sha, text, history, ctx, dirs}
        self.last = None    # запись, откаченная последней

    # --- проверки -----------------------------------------------------------
    @staticmethod
    def unsuitable(workdir):
        """Причина, по которой откат нельзя включить в этой папке, либо ''."""
        if not shutil.which("git"):
            return "git не найден в PATH"
        p = Path(workdir).resolve()
        if p == Path(p.anchor) or p == Path.home():
            return f"{p} слишком велика для снимков (корень диска или домашняя папка)"
        return ""

    # --- стек -----------------------------------------------------------------
    def _stack_file(self):
        return self.git_dir / "volya" / f"{self.session or '_'}.json"

    def bind(self, session):
        """Перейти на стек этой сессии."""
        if session == self.session:
            return
        self.session = session
        try:
            self.stack = json.loads(self._stack_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.stack = []

    def _persist(self):
        try:
            path = self._stack_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self.stack, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass                    # откат останется только до перезапуска

    # --- git ----------------------------------------------------------------
    def _git(self, *args, check=True, timeout=TIMEOUT):
        cmd = ["git", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", "-c", "commit.gpgsign=false",
               "-c", "user.name=volya", "-c", "user.email=volya@localhost", "-c", "core.quotepath=false",
               "--git-dir", str(self.git_dir), "--work-tree", str(self.workdir), *args]
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=timeout, cwd=str(self.workdir))
        except subprocess.TimeoutExpired:
            raise ShadowError(f"git {args[0]}: превышено время ({timeout}с), папка слишком большая") from None
        if check and p.returncode != 0:
            raise ShadowError(f"git {args[0]}: {p.stderr.decode('utf-8', 'replace').strip()[:300]}")
        return p.stdout.decode("utf-8", "replace")

    def _ensure(self):
        if not (self.git_dir / "HEAD").exists():
            self.git_dir.mkdir(parents=True, exist_ok=True)
            self._git("init", "-q")

    def _dirs(self):
        """Каталоги рабочей папки (git пустые не хранит). None, если их слишком много."""
        found = []
        for root, dirs, _ in os.walk(self.workdir):
            dirs[:] = [d for d in dirs if d != ".git"]
            found += [os.path.relpath(os.path.join(root, d), self.workdir).replace("\\", "/") for d in dirs]
            if len(found) > MAX_DIRS:
                return None
        return found

    # --- снимки ---------------------------------------------------------------
    def snapshot(self, n_messages, history=None, ctx=0, text=""):
        """Снимок папки перед ходом вместе с тем, что нужно вернуть в истории."""
        self._ensure()
        self._git("add", "-A", "--ignore-errors", check=False)
        self._git("commit", "-q", "--allow-empty", "--no-verify", "-m",
                  f"turn after {n_messages} messages [{self.session}]")
        sha = self._git("rev-parse", "HEAD").strip()
        self.stack.append({"n": n_messages, "sha": sha, "history": history, "ctx": ctx, "text": text,
                           "dirs": self._dirs()})
        del self.stack[:-DEPTH]
        self._persist()
        return sha

    def _remove_new_dirs(self, added, before):
        if before is None:
            return
        for rel in added:
            for parent in Path(rel).parents:
                name = parent.as_posix()
                if name == "." or name in before:
                    break
                try:
                    (self.workdir / parent).rmdir()       # только пустые
                except OSError:
                    break

    def restore_last(self):
        """Возвращает папку к состоянию перед последним ходом. -> (n_messages, создано_удалено, изменено)."""
        if not self.stack:
            raise ShadowError("нечего откатывать")
        entry = self.stack[-1]
        sha = entry["sha"]
        later = self._git("log", "--format=%s", f"{sha}..HEAD").splitlines()
        if any(not s.endswith(f"[{self.session}]") for s in later):
            raise ShadowError("после этого хода в этой папке работала другая сессия, откат задел бы её изменения")
        self._git("add", "-A", "--ignore-errors", check=False)         # индекс = текущее состояние
        diff = ("diff", "--cached", "--no-renames", "--name-only")     # переименование = удаление + новый файл
        added = [x for x in self._git(*diff, "--diff-filter=A", sha).split("\n") if x]
        changed = [x for x in self._git(*diff, "--diff-filter=MD", sha).split("\n") if x]
        for rel in added:
            try:
                (self.workdir / rel).unlink()
            except OSError:
                pass
        self._remove_new_dirs(added, entry.get("dirs"))
        self._git("checkout", sha, "--", ".", check=bool(self._git("ls-tree", "--name-only", sha).strip()))
        # снимок остаётся в репозитории, но из стека убираем: он больше не нужен для отката
        self.last = self.stack.pop()
        self._persist()
        return entry["n"], len(added), len(changed)
