"""busy(): спиннер долгой работы в заголовке окна + мигание, если свёрнуто.

В покое перед названием стоит пустая брайлевская ячейка «⠀» - плейсхолдер
фиксированной ширины. Когда работа идёт, ячейка заменяется кадром спиннера,
поэтому заголовок никогда не прыгает.
Использование:  with busy():   ...долгая работа...
"""
import ctypes
import threading
import time
from ctypes import wintypes as w

_frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
BLANK = "\u2800"                      # пустая ячейка Брайля: плейсхолдер

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32


def rest_title(title):
    """Название без кадра спиннера или плейсхолдера: "Volya - harness"."""
    if title[:1] in _frames or title[:1] == BLANK:
        title = title[2:]              # кадр/плейсхолдер + пробел
    return title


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
    """Контекст-менеджер: спиннер на месте плейсхолдера + мигание окна."""

    def __init__(self, speed=0.15):
        self.speed = speed
        self._stop = threading.Event()
        self._th = None

    def __enter__(self):
        buf = ctypes.create_unicode_buffer(512)
        if kernel32.GetConsoleTitleW(buf, 512):
            title = buf.value
            if title[:1] in _frames or title[:1] == BLANK:
                title = title[2:]          # след предыдущего спиннера/плейсхолдера
            self._title = title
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
                kernel32.SetConsoleTitleW(f"{_frames[i % len(_frames)]} {self._title}")
            i += 1
            self._stop.wait(self.speed)
        if self._hwnd:
            _flash(self._hwnd, FLASHW_STOP)
        if self._title:
            kernel32.SetConsoleTitleW(f"{BLANK} {self._title}")

    def __exit__(self, *exc):
        self._stop.set()
        if self._th:
            self._th.join(timeout=1.0)
        return False
