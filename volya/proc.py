"""Запуск shell-команд на POSIX (Linux/macOS): своя process group, убийство по таймауту."""
from __future__ import annotations

import itertools
import os
import signal
import subprocess
import time
import uuid

from . import config
from .spin import busy

SPIN_AFTER = 10          # показывать спиннер, если команда дольше этого

SHELL = os.environ.get("SHELL") or "/bin/sh"


def _popen(command, timeout, cwd, stdout):
    return subprocess.Popen([SHELL, "-lc", command], stdout=stdout, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, cwd=cwd, start_new_session=True,
                            env={**os.environ, "LANG": os.environ.get("LANG", "C.UTF-8")})


def _kill_tree(p):
    """Убить всю process group: и сам shell, и всех его потомков."""
    try:
        os.killpg(os.getpgid(p.pid), signal.SIGKILL)
    except (OSError, ProcessLookupError):
        try:
            p.kill()
        except OSError:
            pass


def run_shell(command, timeout=120, cwd=None):
    """Возвращает вывод (stdout и stderr вместе) и строку [exit N] либо сообщение о таймауте."""
    try:
        p = _popen(command, timeout, cwd, subprocess.PIPE)
    except FileNotFoundError:
        return "[error: shell not found]"
    spin = busy() if timeout > SPIN_AFTER else None
    if spin:
        spin.__enter__()
    try:
        try:
            data, _ = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(p)
            data, _ = p.communicate()
            data = data.decode("utf-8", "replace").rstrip("\r\n")
            msg = f"[timeout after {timeout}s, command and its child processes killed]"
            return data + "\n" + msg if data else msg
        except BaseException:           # Ctrl+C и прочее: не оставляем процессы-сироты
            _kill_tree(p)
            p.communicate()
            raise
        out = data.decode("utf-8", "replace").rstrip("\r\n")
        return (out + f"\n[exit {p.returncode}]") if out else f"[exit {p.returncode}]"
    finally:
        if spin:
            spin.__exit__(None, None, None)


_counter = itertools.count(1)


def start_background(command, cwd=None):
    """Запускает команду отдельным процессом, вывод идёт в лог. Возвращает текст для модели."""
    jobs = config.home() / "jobs"
    jobs.mkdir(parents=True, exist_ok=True)
    jid = f"{time.strftime('%H%M%S')}-{next(_counter)}-{uuid.uuid4().hex[:4]}"
    log = jobs / f"{jid}.log"
    try:
        with open(log, "wb") as f:
            p = _popen(command, 0, cwd, f)
    except FileNotFoundError:
        return "[error: shell not found]"
    return (f"[background job started: id={jid} pid={p.pid}]\n"
            f"log: {log}\n"
            f"read:  tail -n 50 '{log}'\n"
            f"alive: ps -p {p.pid}\n"
            f"stop:  kill -- -{p.pid}")


def is_alive(pid):
    """Жив ли процесс (для тестов и диагностики)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
