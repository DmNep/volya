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


def run_shell(command, timeout=120, cwd=None, cancel=None):
    """Возвращает вывод (stdout и stderr вместе) и строку [exit N] либо сообщение о таймауте.

    cancel() -> True: пользователь нажал клавишу - дерево процессов убивается, отдаём что успело выйти.
    """
    try:
        p = _popen(command, timeout, cwd, subprocess.PIPE)
    except FileNotFoundError:
        return "[error: shell not found]"
    spin = busy()
    if spin:
        spin.__enter__()
    if spin:
        spin.freeze()
    try:
        deadline = time.monotonic() + timeout
        try:
            while True:
                left = deadline - time.monotonic()
                try:
                    data, _ = p.communicate(timeout=min(0.2, max(left, 0.01)))
                    break
                except subprocess.TimeoutExpired:
                    if cancel is not None and cancel():
                        _kill_tree(p)
                        data, _ = p.communicate()
                        data = data.decode("utf-8", "replace").rstrip("\r\n")
                        return data + "\n[interrupted by user]" if data else "[interrupted by user]"
                    if left <= 0:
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
            spin.unfreeze()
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
