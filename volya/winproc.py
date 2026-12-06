"""Запуск PowerShell. В 0.2 сюда добавятся Job Object и фоновые задачи."""
from __future__ import annotations

import subprocess

# UTF-8 на выходе, без индикаторов прогресса, stdin закрыт (интерактивные команды не вешают агента)
PREFIX = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; "


def run_powershell(command, timeout=120, cwd=None, exe="powershell"):
    """Возвращает вывод (stdout + stderr) и строку [exit N] либо сообщение о таймауте."""
    try:
        p = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", PREFIX + command],
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout, cwd=cwd)
    except subprocess.TimeoutExpired:
        return f"[timeout after {timeout}s, command killed]"
    except FileNotFoundError:
        return f"[error: {exe} not found]"
    out = (p.stdout + p.stderr).decode("utf-8", "replace")
    return out + f"\n[exit {p.returncode}]"
