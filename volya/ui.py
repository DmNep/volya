"""Вывод в консоль: поток текста, приглушённые размышления, строки."""
from __future__ import annotations

import os
import sys

DIM = "\033[2m"
RESET = "\033[0m"


def get_title():
    """Заголовок окна консоли ("" вне Windows или без консоли)."""
    if os.name != "nt":
        return ""
    import ctypes
    buf = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetConsoleTitleW(buf, len(buf))
    return buf.value


def set_title(text):
    """Подпись окна: видна в заголовке, на вкладке и на панели задач."""
    if os.name == "nt" and text:
        import ctypes
        ctypes.windll.kernel32.SetConsoleTitleW(text)


def window_title(cwd):
    return "Volya - " + (os.path.basename(os.path.normpath(cwd)) or cwd)


class Console:
    def __init__(self, out=None):
        self.out = out or sys.stdout
        self.color = bool(getattr(self.out, "isatty", lambda: False)())
        self._thinking = False
        self._open = False      # в потоке есть незавершённая строка

    def write(self, s):
        self.out.write(s)
        self.out.flush()

    def thinking(self, s):
        if not self._thinking:
            self._thinking = True
            if self.color:
                self.write(DIM)
        self._open = True
        self.write(s)

    def text(self, s):
        if self._thinking:
            self._thinking = False
            self.write((RESET if self.color else "") + "\n")
        self._open = True
        self.write(s)

    def end(self):
        """Закрыть поток ответа модели (перевод строки, сброс цвета)."""
        if self._thinking and self.color:
            self.write(RESET)
        if self._open:
            self.write("\n")
        self._thinking = self._open = False

    def line(self, s=""):
        self.write(s + "\n")
