"""Вывод в консоль: поток текста, приглушённые размышления, строки.

Пути Windows в ответе и в выводе команд становятся ссылками терминала (OSC 8).
Windows Terminal открывает их по Ctrl+щелчку и сам подчёркивает при наведении.
Обычный щелчок по-прежнему ставит курсор, чтобы текст можно было выделить.
"""
from __future__ import annotations

import os
import sys
from functools import lru_cache
from urllib.parse import quote

import re as _re

# Пароли и токены на экране: что под паттерном - показываем ***. Только для терминала,
# текст для модели не трогаем. Голые слова (echo Пароль) не ловим: эвристика давала бы
# ложные срабатывания; ловим явные формы: key=value, sshpass -p, Bearer, user:pass@host.
_SECRET_PATTERNS = [
    (_re.compile(r"(?i)\b(password|passwd|pwd|pass|token|secret|api[_-]?key|apikey)\b(\s*[=:]\s*)(\S+)"), r"\1\2***"),
    (_re.compile(r"(sshpass\s+-p\s+)(\S+)"), r"\1***"),
    (_re.compile(r"(Bearer\s+)(\S+)"), r"\1***"),
    (_re.compile(r"://([^:/\s]+):(\S+)@"), r"://\1:***@"),
]

_REDACT = True


def redact_enabled(on=None):
    """Флаг маскировки паролей: без аргумента - показать, с True/False - задать."""
    global _REDACT
    if on is not None:
        _REDACT = bool(on)
    return _REDACT


def redact(s):
    """Заменить известные формы паролей на *** (только для показа)."""
    if not _REDACT:
        return s
    for pat, repl in _SECRET_PATTERNS:
        s = pat.sub(repl, s)
    return s


DIM = "\033[2m"     # размышления: тот же цвет, только тише
GRAY = "\033[90m"    # запуск команды: серый, как подсказка в пустой строке
RED = "\033[31m"     # ошибки: тусклый красный
RESET = "\033[0m"
_STOP = set(" \t\r\n'\"`<>|*?,;:!?()[]{}«»")


def _name_char(ch):
    return ch not in _STOP and ch not in "\\." and ord(ch) >= 32


def _path_end(buf, start, final=False):
    """Индекс конца пути, начавшегося в start. None, если кусок ещё может вырасти."""
    if start + 3 > len(buf):
        return None
    quoted = start > 0 and buf[start - 1] in "'\"`"
    closer = buf[start - 1] if quoted else ""
    i, n = start + 3, len(buf)
    while i < n:
        ch = buf[i]
        if ch == "\\":
            i += 1
            continue
        if ch == " " and quoted:
            i += 1
            continue
        if quoted and ch == closer:
            return i
        if ch == ".":
            if i + 1 >= n:
                return i if final else None
            if _name_char(buf[i + 1]) or buf[i + 1] in ".\\":
                i += 1
                continue
            return i
        if _name_char(ch):
            i += 1
            continue
        return i
    return None


def _path_start(buf, i):
    while True:
        j = buf.find(":\\", i)
        if j < 1:
            return None
        if buf[j - 1].isascii() and buf[j - 1].isalpha() and (j == 1 or not buf[j - 2].isalnum()):
            return j - 1
        i = j + 2


def _hold_tail(s):
    """Сколько последних символов могут оказаться началом `C:\\`."""
    if not s:
        return 0
    if s[-1] in ":\\" and len(s) >= 2 and s[-2].isascii() and s[-2].isalpha() and (len(s) == 2 or not s[-3].isalnum()):
        return 2
    if s[-1].isascii() and s[-1].isalpha() and (len(s) == 1 or not s[-2].isalnum()):
        return 1
    return 0


def _worth(path):
    return any(ch not in "\\." for ch in path[3:]) and "\x1b" not in path and "\x07" not in path


def _osc(path):
    drive, _, rest = path.replace("/", "\\").partition(":")
    url = "file:///" + drive + ":" + quote(rest.replace("\\", "/"), safe="/")
    return f"\x1b]8;;{url}\x07{path}\x1b]8;;\x07"


def linkify(text, final=True):
    """Ссылки вокруг путей. При final=False хвост, который ещё может вырасти, остаётся вторым значением."""
    out, i = [], 0
    while True:
        start = _path_start(text, i)
        if start is None:
            if final:
                return "".join(out) + text[i:], ""
            hold = _hold_tail(text[i:])
            cut = len(text) - hold
            return "".join(out) + text[i:cut], text[cut:]
        end = _path_end(text, start, final)
        if end is None and not final:
            return "".join(out) + text[i:start], text[start:]
        end = len(text) if end is None else end
        path = text[start:end]
        out.append(text[i:start])
        out.append(_osc(path) if _worth(path) else path)
        i = end


class Linker:
    """Склеивает путь, разрезанный потоком ответа, и только потом печатает ссылку."""

    def __init__(self):
        self.buf = ""

    def feed(self, s):
        done, self.buf = linkify(self.buf + s, final=False)
        return done

    def flush(self):
        done, self.buf = linkify(self.buf, final=True)
        return done


DONE_MARK = "\u283f"             # все шесть точек Брайля: квадратик в конце заголовка, как кадр спиннера
DONE_MARKS = (DONE_MARK, "\u28ff")  # второй - прежний квадратик 2x4, снимаем и его


import threading

_title_lock = threading.Lock()   # SetConsoleTitleW не потокобезопасна: спиннер и watcher могут затереть друг друга


def _console_window():
    """Окно консоли этого процесса или None. Подключается к консоли, если она не наша."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.windll.kernel32
    k32.FreeConsole.restype = wintypes.BOOL
    k32.AttachConsole.restype = wintypes.BOOL
    k32.GetConsoleWindow.restype = wintypes.HWND
    hwnd = k32.GetConsoleWindow()
    if hwnd:
        return hwnd
    if k32.AttachConsole(0xFFFFFFFF):               # ATTACH_PARENT_PROCESS: окно, запустившее нас
        hwnd = k32.GetConsoleWindow()
        if hwnd:
            k32.FreeConsole()
        return hwnd
    return None


def _flash(hwnd, stop=False):
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    if not stop and window_focused():
        return                                      # окно и так в фокусе - мигать незачем

    class FLASHWINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.UINT),
                    ("uCount", wintypes.UINT), ("dwTimeout", wintypes.UINT)]
    fi = FLASHWINFO()
    fi.cbSize = ctypes.sizeof(FLASHWINFO)
    fi.hwnd = hwnd
    fi.dwFlags = 0 if stop else 3                   # FLASHW_STOP | FLASHW_ALL|FLASHW_TIMERNOFG
    user32.FlashWindowEx(ctypes.byref(fi))


def mark_done(title):
    """Готово: пи-лик уже прозвучал, теперь квадратик Брайля в шапке + мигание окна."""
    if title:
        set_title(title + " " + DONE_MARK)
    if os.name == "nt":
        try:
            _flash(_console_window())
        except Exception:
            pass


def unmark_done(title):
    """Убрать квадратик: окно посмотрели."""
    base = title
    for mark in DONE_MARKS:
        if base.endswith(" " + mark):
            base = base[: -len(mark) - 1]
            break
        if base.endswith(mark):
            base = base[: -len(mark)]
            break
    set_title(base)
    if os.name == "nt":
        try:
            _flash(_console_window(), stop=True)
        except Exception:
            pass


def _foreground():
    """(hwnd, pid, заголовок) окна на переднем плане или None."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, len(buf))
    return hwnd, pid.value, buf.value


@lru_cache(maxsize=1)
def _ancestors(pid=None):
    """PID-ы нашего процесса и всех его родителей.

    Windows Terminal держит консоль в своём процессе, поэтому окно на переднем плане
    принадлежит не нам, а терминалу-предку (WindowsTerminal.exe, OpenConsole.exe).
    Цепочка родителей у живого процесса не меняется - кэшируем.
    """
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.windll.kernel32

    class PROCESSENTRY32(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    snapshot = k32.CreateToolhelp32Snapshot(0x2, 0)          # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        return frozenset()
    parents = {}
    entry = PROCESSENTRY32()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32)
    try:
        ok = k32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            parents[entry.th32ProcessID] = entry.th32ParentProcessID
            ok = k32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snapshot)
    out, cur = set(), pid or os.getpid()
    while cur and cur not in out and len(out) < 32:
        out.add(cur)
        cur = parents.get(cur, 0)
    return frozenset(out)


def window_focused():
    """Активно ли окно Воли: консоль или окно терминала, в котором открыта наша вкладка.

    В Windows Terminal заголовок окна - это заголовок активной вкладки, поэтому своё окно
    узнаём так: перед нами окно процесса-терминала (наш предок), и в его заголовке - наш
    заголовок. Другая вкладка или другое окно того же терминала дают чужой заголовок.
    """
    if os.name != "nt":
        return False
    fg = _foreground()
    if not fg:
        return False
    hwnd = _console_window()
    if hwnd and fg[0] == hwnd:
        return True
    return bool(fg[2]) and fg[1] in _ancestors() and fg[2] == get_title()


def get_title():
    """Заголовок окна консоли; на POSIX заголовок не читается -> ""."""
    if os.name != "nt":
        return ""
    import ctypes
    buf = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetConsoleTitleW(buf, len(buf))
    return buf.value


def set_title(text):
    """Подпись окна: Windows - заголовок окна; POSIX - escape-последовательность OSC 0."""
    with _title_lock:
        if not text:
            return
        if os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW(text)
        else:
            try:
                sys.stdout.write(f"\x1b]0;{text}\a")
                sys.stdout.flush()
            except Exception:
                pass


def window_title(cwd):
    return "Volya - " + (os.path.basename(os.path.normpath(cwd)) or cwd)


class Console:
    def __init__(self, out=None):
        self.out = out or sys.stdout
        self.color = bool(getattr(self.out, "isatty", lambda: False)())
        self._thinking = False
        self._open = False      # в потоке есть незавершённая строка
        self._links = Linker()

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
        self.write(self._links.feed(s) if self.color else s)

    def end(self):
        """Закрыть поток ответа модели (перевод строки, сброс цвета)."""
        if self.color:
            tail = self._links.flush()
            if tail:
                self.write(tail)
        if self._thinking and self.color:
            self.write(RESET)
        if self._open:
            self.write("\n")
        self._thinking = self._open = False

    def line(self, s=""):
        s = redact(s)
        if self.color:
            tail = self._links.flush()
            if tail:
                self.write(tail)
            s = linkify(s)[0]
        self.write(s + "\n")

    def error(self, s=""):
        """Строка ошибки. Тусклый красным, чтобы сбой находился глазом в прокрутке."""
        if not self.color:
            self.line(s)
            return
        tail = self._links.flush()
        if tail:
            self.write(tail)
        self.write(RED + linkify(s)[0] + RESET + "\n")

    def work(self, s):
        """Строка запуска. Серая, чтобы не совпадать с приглушёнными размышлениями."""
        if not self.color:
            self.line(s)
            return
        tail = self._links.flush()
        if tail:
            self.write(tail)
        self.write(GRAY + linkify(redact(s))[0] + RESET + "\n")

    def result(self, out):
        """Вывод команды: сам текст, а [exit N] — отдельной серой строкой, чтобы не сливался."""
        import re as _re
        m = _re.search(r"\n?\[exit (-?\d+)\]\s*$", out or "")
        if not m:
            self.line(out)
            return
        body = (out or "")[:m.start()]
        if body.strip():
            self.line(body)
        tail = self._links.flush()
        if tail:
            self.write(tail)
        if self.color:
            self.write(GRAY + f"[exit {m.group(1)}]" + RESET + "\n\n")
        else:
            self.line(f"[exit {m.group(1)}]")
            self.line()
