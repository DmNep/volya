"""Откат хода: скрытый git-репозиторий со снимками рабочей папки перед каждым ходом.

Репозиторий лежит в ~/.volya/shadow/<хеш папки> и не затрагивает git самого проекта.
Снимок учитывает .gitignore проекта. Вне рабочей папки и игнорируемые файлы не откатываются.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

from . import config

TIMEOUT = 30          # секунд на снимок; большие папки (дом, диск) под откат не подходят


class ShadowError(Exception):
    pass


class Shadow:
    def __init__(self, workdir=None):
        self.workdir = Path(workdir or os.getcwd()).resolve()
        digest = hashlib.sha1(str(self.workdir).lower().encode("utf-8")).hexdigest()[:12]
        self.git_dir = config.home() / "shadow" / digest
        self.stack = []     # (число сообщений до хода, sha снимка)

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

    # --- снимки ---------------------------------------------------------------
    def snapshot(self, n_messages):
        """Снимок текущего состояния папки. Запоминает, сколько сообщений было до хода."""
        self._ensure()
        self._git("add", "-A", "--ignore-errors", check=False)
        self._git("commit", "-q", "--allow-empty", "--no-verify", "-m", f"turn after {n_messages} messages")
        sha = self._git("rev-parse", "HEAD").strip()
        self.stack.append((n_messages, sha))
        return sha

    def restore_last(self):
        """Возвращает папку к состоянию перед последним ходом. -> (n_messages, создано_удалено, изменено)."""
        if not self.stack:
            raise ShadowError("нечего откатывать")
        n, sha = self.stack[-1]
        self._git("add", "-A", "--ignore-errors", check=False)         # индекс = текущее состояние
        added = [x for x in self._git("diff", "--cached", "--name-only", "--diff-filter=A", sha).split("\n") if x]
        changed = [x for x in self._git("diff", "--cached", "--name-only", "--diff-filter=MD", sha).split("\n") if x]
        for rel in added:
            try:
                (self.workdir / rel).unlink()
            except OSError:
                pass
        self._git("checkout", sha, "--", ".")
        # снимок остаётся в репозитории, но из стека убираем: он больше не нужен для отката
        self.stack.pop()
        return n, len(added), len(changed)
