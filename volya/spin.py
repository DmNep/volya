"""busy(): спиннер долгой работы - заголовок окна (+ мигание на Windows, если свёрнуто).

Спиннер встаёт ПОСЛЕ названия: "Volya - harness" -> "Volya - harness X".
Пока идёт работа, меняется только последний символ - заголовок не прыгает.
Чужой спиннер (фрейм до или после названия) срезается на входе.
На POSIX заголовок ставится escape-последовательностью OSC 0 (ESC ] 0 ; ... BEL).
Использование:  with busy():   ...долгая работа...
"""
import os
import sys
import threading
import time

_frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

if os.name == "nt":
    import ctypes
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
else:
    user32 = kernel32 = None
    _last_title = None          # POSIX: заголовок не читаем, помним свой


def _title_get():
    if os.name == "nt":
        buf = ctypes.create_unicode_buffer(512)
        return buf.value if kernel32.GetConsoleTitleW(buf, 512) else None
    return os.environ.get("VOLYA_TITLE") or _last_title or None    # POSIX: свой заголовок


def _title_set(title):
    global _last_title
    if os.name == "nt":
        kernel32.SetConsoleTitleW(title)
    else:
        _last_title = title
        try:
            sys.stdout.write(f"\x1b]0;{title}\a")
            sys.stdout.flush()
        except Exception:
            pass


if os.name == "nt":
    class _FLASHWINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_ulong), ("hwnd", ctypes.c_void_p), ("dwFlags", ctypes.c_ulong),
                    ("uCount", ctypes.c_uint), ("dwTimeout", ctypes.c_ulong)]

    FLASHW_ALL = 3
    FLASHW_STOP = 0

    def _flash(hwnd, flags):
        fi = _FLASHWINFO()
        fi.cbSize = ctypes.sizeof(_FLASHWINFO)
        fi.hwnd = hwnd
        fi.dwFlags = flags
        user32.FlashWindowEx(ctypes.byref(fi))


class busy:
    """Контекст-менеджер: спиннер после названия (+ мигание окна на Windows)."""

    def __init__(self, speed=0.15):
        self.speed = speed
        self._stop = threading.Event()
        self._th = None

    def __enter__(self):
        title = _title_get()
        self._title = title.strip(_frames + " ") if title else ""
        self._hwnd = kernel32.GetConsoleWindow() if (os.name == "nt" and kernel32) else None
        self._th = threading.Thread(target=self._spin, daemon=True)
        self._th.start()
        return self

    def _spin(self):
        if self._hwnd:
            _flash(self._hwnd, FLASHW_ALL)   # мигать, если окно свёрнуто/не в фокусе
        i = 0
        while not self._stop.is_set():
            if self._title:
                _title_set(f"{self._title} {_frames[i % len(_frames)]}")
            i += 1
            self._stop.wait(self.speed)
        if self._hwnd:
            _flash(self._hwnd, FLASHW_STOP)
        if self._title:
            _title_set(self._title)

    def __exit__(self, *exc):
        self._stop.set()
        if self._th:
            self._th.join(timeout=1.0)
        return False
