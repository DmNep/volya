"""Откат хода: скрытый git-репозиторий со снимком рабочей папки перед последним ходом.

Репозиторий лежит в ~/.volya/shadow/<хеш папки> и не затрагивает git самого проекта.
У каждой сессии своя ветка с одним коммитом: имя ветки — имя сессии. Переименование
сессии переименовывает ветку и не трогает файлы проекта. Снимок учитывает .gitignore.
Вне рабочей папки и игнорируемые файлы не откатываются.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from .i18n import t

from . import config

TIMEOUT = 30          # секунд на снимок; большие папки (дом, диск) под откат не подходят
MAX_DIRS = 20000      # в папках крупнее пустые каталоги после отката не убираются
_TIP = "refs/volya/tip"
_BAD_REF = re.compile(r"[\s~^:?*\[\\]|\.\.|@\{")


class ShadowError(Exception):
    pass


def branch_of(session):
    """Имя ветки снимка. Обычные имена (s7, RadFox) остаются как есть."""
    name = session or "_"
    if _BAD_REF.search(name) or name.endswith((".lock", ".")) or name.upper() == "HEAD":
        name = _BAD_REF.sub("_", name).strip("._") or "_"
        if name.upper() == "HEAD":
            name = "_HEAD"
    return name


class Shadow:
    def __init__(self, workdir=None):
        self.workdir = Path(workdir or os.getcwd()).resolve()
        digest = hashlib.sha1(str(self.workdir).lower().encode("utf-8")).hexdigest()[:12]
        self.git_dir = config.home() / "shadow" / digest
        self.session = ""
        self.entry = None   # один снимок: {n, sha, text, history, ctx, dirs}
        self.last = None    # запись, откаченная последней

    # --- проверки -----------------------------------------------------------
    @staticmethod
    def unsuitable(workdir):
        """Причина, по которой откат нельзя включить в этой папке, либо ''."""
        if not shutil.which("git"):
            return t("undo.no_git")
        p = Path(workdir).resolve()
        if p == Path(p.anchor) or p == Path.home():
            return t("undo.too_big", path=p)
        return ""

    # --- стек -----------------------------------------------------------------
    def _stack_file(self):
        return self.git_dir / "volya" / f"{self.session or '_'}.json"

    def bind(self, session):
        """Перейти на снимок этой сессии."""
        if session == self.session:
            return
        self.session = session
        try:
            data = json.loads(self._stack_file().read_text(encoding="utf-8"))
            self.entry = data[-1] if isinstance(data, list) and data else data if isinstance(data, dict) else None
        except (OSError, ValueError):
            self.entry = None

    def _persist(self):
        try:
            path = self._stack_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self.entry, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass                    # откат останется только до перезапуска

    def _ref(self, name):
        if not (self.git_dir / "HEAD").exists():
            return ""
        return self._git("rev-parse", "-q", "--verify", name, check=False).strip()

    def _commit(self, message):
        """Коммит текущего дерева в ветку сессии, не переключая рабочую папку."""
        self._git("add", "-A", "--ignore-errors", check=False)
        tree = self._git("write-tree").strip()
        parent = self._ref(_TIP)
        args = ["commit-tree", tree]
        if parent:
            args += ["-p", parent]
        sha = self._git(*args, "-m", message).strip()
        branch = f"refs/heads/{branch_of(self.session)}"
        self._git("update-ref", _TIP, sha)
        self._git("update-ref", branch, sha)
        return sha

    def rename(self, old, new):
        """Ветка и файл снимка получают новое имя сессии. Файлы проекта не трогаются."""
        self.bind(old)
        old_b, new_b = branch_of(old), branch_of(new)
        if old_b != new_b and self._ref(f"refs/heads/{new_b}"):
            raise FileExistsError(t("session.exists", name=new))
        if old_b != new_b and self._ref(f"refs/heads/{old_b}"):
            self._git("branch", "-m", old_b, new_b)
        src = self.git_dir / "volya" / f"{old or '_'}.json"
        if src.exists():
            src.replace(self.git_dir / "volya" / f"{new or '_'}.json")
        self.session = new

    # --- git ----------------------------------------------------------------
    def _git(self, *args, check=True, timeout=TIMEOUT):
        cmd = ["git", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", "-c", "commit.gpgsign=false",
               "-c", "user.name=volya", "-c", "user.email=volya@localhost", "-c", "core.quotepath=false",
               "--git-dir", str(self.git_dir), "--work-tree", str(self.workdir), *args]
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=timeout, cwd=str(self.workdir))
        except subprocess.TimeoutExpired:
            raise ShadowError(t("undo.timeout", command=args[0], seconds=timeout)) from None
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
        """Один снимок папки перед ходом. Предыдущий снимок этой сессии заменяется."""
        self._ensure()
        sha = self._commit(f"turn after {n_messages} messages [{self.session}]")
        self.entry = {"n": n_messages, "sha": sha, "history": history, "ctx": ctx, "text": text,
                      "dirs": self._dirs()}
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
        if not self.entry:
            raise ShadowError(t("undo.nothing"))
        entry = self.entry
        sha = entry["sha"]
        if self._ref(_TIP):
            later = self._git("log", "--format=%s", f"{sha}..{_TIP}").splitlines()
            if any(not s.endswith(f"[{self.session}]") for s in later):
                raise ShadowError(t("undo.other_session"))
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
        # коммит остаётся в репозитории, но повторный /undo уже некуда откатывать
        self.last = entry
        self.entry = None
        self._persist()
        return entry["n"], len(added), len(changed)
