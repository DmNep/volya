"""busy(): спиннер долгой работы в заголовке окна + мигание, если свёрнуто.

Спиннер встаёт ПОСЛЕ названия: "Volya - harness" -> "Volya - harness ⠋".
Пока идёт работа, меняется только последний символ - заголовок не прыгает.
Чужой спиннер (фрейм до или после названия) срезается на входе.
Использование:  with busy():   ...долгая работа...
"""
import ctypes
import threading
from ctypes import wintypes as w

_frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32


class _FLASHWINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("hwnd", w.HWND), ("dwFlags", w.DWORD),
                ("uCount", w.UINT), ("dwTimeout", w.DWORD)]


FLASHW_ALL = 3
FLASHW_STOP = 0


def _flash(hwnd, flags):
    fi = _FLASHWINFO()
    fi.cbSize = ctypes.sizeof(_FLASHWINFO)
    fi.hwnd = hwnd
    fi.dwFlags = flags
    user32.FlashWindowEx(ctypes.byref(fi))


class busy:
    """Контекст-менеджер: спиннер после названия + мигание окна."""

    def __init__(self, speed=0.15):
        self.speed = speed
        self._stop = threading.Event()
        self._th = None

    def __enter__(self):
        buf = ctypes.create_unicode_buffer(512)
        if kernel32.GetConsoleTitleW(buf, 512):
            self._title = buf.value.strip(_frames + " ")   # чужой спиннер - с обеих сторон
        else:
            self._title = ""
        self._hwnd = kernel32.GetConsoleWindow()
        self._th = threading.Thread(target=self._spin, daemon=True)
        self._th.start()
        return self

    def _spin(self):
        if self._hwnd:
            _flash(self._hwnd, FLASHW_ALL)   # мигать, если окно свёрнуто/не в фокусе
        i = 0
        while not self._stop.is_set():
            if self._title:
                kernel32.SetConsoleTitleW(f"{self._title} {_frames[i % len(_frames)]}")
            i += 1
            self._stop.wait(self.speed)
        if self._hwnd:
            _flash(self._hwnd, FLASHW_STOP)
        if self._title:
            kernel32.SetConsoleTitleW(self._title)

    def __exit__(self, *exc):
        self._stop.set()
        if self._th:
            self._th.join(timeout=1.0)
        return False
