"""Запуск PowerShell: дерево процессов под Job Object, фоновые задачи с логом."""
from __future__ import annotations

import ctypes
import itertools
import subprocess
import time
import uuid
from ctypes import wintypes as w

from . import config
from .spin import busy

# UTF-8 на выходе, без индикаторов прогресса, stdin закрыт (интерактивные команды не вешают агента)
PREFIX = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
          "$OutputEncoding=New-Object Text.UTF8Encoding $false; "      # иначе pipe в программу даёт ??????
          "$ProgressPreference='SilentlyContinue'; ")

CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000


class Job:
    """Job Object Windows: TerminateJobObject убивает процесс и всех его потомков, даже отсоединившихся.

    Флага KILL_ON_JOB_CLOSE нет сознательно: команда вроде `Start-Process app` после нормального
    завершения должна оставлять запущенное приложение жить. Убиваем только по таймауту и Ctrl+C.
    """

    def __init__(self):
        k = self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = w.HANDLE
        k.CreateJobObjectW.argtypes = [w.LPVOID, w.LPCWSTR]
        k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        k.TerminateJobObject.argtypes = [w.HANDLE, w.UINT]
        k.CloseHandle.argtypes = [w.HANDLE]
        self.handle = k.CreateJobObjectW(None, None)
        if not self.handle:
            raise OSError("CreateJobObject failed")

    def assign(self, popen):
        return bool(self.k.AssignProcessToJobObject(self.handle, int(popen._handle)))

    def terminate(self):
        self.k.TerminateJobObject(self.handle, 1)

    def close(self):
        if self.handle:
            self.k.CloseHandle(self.handle)
            self.handle = None


def kill_tree(popen, job=None):
    """Убить процесс со всеми потомками: через Job Object, иначе через taskkill /T."""
    if job is not None:
        job.terminate()
    else:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(popen.pid)], capture_output=True)
    try:
        popen.kill()
    except OSError:
        pass


def _new_job(popen):
    try:
        job = Job()
    except (OSError, AttributeError):
        return None
    if not job.assign(popen):
        job.close()
        return None
    return job


def run_powershell(command, timeout=120, cwd=None, exe="powershell", cancel=None):
    """Возвращает вывод (stdout и stderr вместе) и строку [exit N] либо сообщение о таймауте.

    cancel() -> True: пользователь нажал клавишу - дерево процессов убивается, отдаём что успело выйти.
    """
    try:
        p = subprocess.Popen([exe, "-NoProfile", "-NonInteractive", "-Command", PREFIX + command],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=cwd)
    except FileNotFoundError:
        return f"[error: {exe} not found]"
    job = _new_job(p)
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
                        kill_tree(p, job)
                        data, _ = p.communicate()
                        data = data.decode("utf-8", "replace").rstrip("\r\n")
                        return data + "\n[interrupted by user]" if data else "[interrupted by user]"
                    if left <= 0:
                        kill_tree(p, job)
                        data, _ = p.communicate()
                        data = data.decode("utf-8", "replace").rstrip("\r\n")
                        msg = f"[timeout after {timeout}s, command and its child processes killed]"
                        return data + "\n" + msg if data else msg
        except BaseException:           # Ctrl+C и прочее: не оставляем процессы-сироты
            kill_tree(p, job)
            p.communicate()
            raise
        out = data.decode("utf-8", "replace").rstrip("\r\n")
        return (out + f"\n[exit {p.returncode}]") if out else f"[exit {p.returncode}]"
    finally:
        if spin:
            spin.unfreeze()
            spin.__exit__(None, None, None)
        if job is not None:
            job.close()


_counter = itertools.count(1)


def start_background(command, cwd=None, exe="powershell"):
    """Запускает команду отдельным процессом, вывод идёт в лог. Возвращает текст для модели."""
    jobs = config.home() / "jobs"
    jobs.mkdir(parents=True, exist_ok=True)
    jid = f"{time.strftime('%H%M%S')}-{next(_counter)}-{uuid.uuid4().hex[:4]}"
    log = jobs / f"{jid}.log"
    with open(log, "wb") as f:
        try:
            p = subprocess.Popen([exe, "-NoProfile", "-NonInteractive", "-Command", PREFIX + command],
                                 stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=cwd,
                                 creationflags=CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW)
        except FileNotFoundError:
            return f"[error: {exe} not found]"
    return (f"[background job started: id={jid} pid={p.pid}]\n"
            f"log: {log}\n"
            f"read:  Get-Content -Tail 50 '{log}'\n"
            f"alive: Get-Process -Id {p.pid} -ErrorAction SilentlyContinue\n"
            f"stop:  taskkill /T /F /PID {p.pid}")


def is_alive(pid):
    """Жив ли процесс (для тестов и диагностики)."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = w.HANDLE
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    k.CloseHandle.argtypes = [w.HANDLE]
    h = k.OpenProcess(0x1000, False, pid)           # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = w.DWORD()
    k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return code.value == 259                         # STILL_ACTIVE
