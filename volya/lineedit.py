"""Строчный редактор ввода для консоли Windows.

Shift+Enter (а также Ctrl+J, Alt+Enter) вставляет новую строку, Enter отправляет.
Вставка из буфера целиком попадает в сообщение: если сразу после Enter в очереди ввода
есть другие нажатия, это вставка, и Enter считается переводом строки.

Логика (Buffer, apply_key, render) не зависит от ОС и покрыта тестами; ctypes-часть
(ConsoleReader) читает события консоли через ReadConsoleInputW, где у нажатия есть состояние Shift.
Если stdin не консоль (конвейер, -p) или система не Windows, работает обычный input().
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from math import ceil
from pathlib import Path

PROMPT = "> "
CONT = "· "

# результаты apply_key
SUBMIT, EOF, HINT = "submit", "eof", "hint"

# коды клавиш и флаги состояния
VK_BACK, VK_TAB, VK_RETURN, VK_ESCAPE = 0x08, 0x09, 0x0D, 0x1B
VK_END, VK_HOME, VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN, VK_DELETE = 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2E
SHIFT, LCTRL, RCTRL, LALT, RALT = 0x10, 0x08, 0x04, 0x02, 0x01
CTRL, ALT = LCTRL | RCTRL, LALT | RALT
# Shift, Ctrl, Alt, Caps, Win, NumLock, ScrollLock: сами по себе не текст, а мисклик по ним -
# не повод открывать приглашение заметки
_MOD_KEYS = (0x10, 0x11, 0x12, 0x14, 0x5B, 0x5C, 0x90, 0x91)
TIMEOUT = object()          # read_key: за отведённое время нажатий не было


GHOST = "\x1b[90m"   # серое предложение в пустой строке ввода
RESET = "\x1b[0m"
_OFFER_MAX = 72
_LEAD = re.compile(r"^(?:[-*]|\d+[.)])\s+")
# первое слово — действие, которое пользователь мог бы отправить. Вопрос и готовый результат сюда не входят.
_EN = frozenset("start continue run open show fix add check commit write read test build stop rename undo retry".split())
_IMPERATIVE = frozenset("""
продолжай продолжи продолжите запусти запустите открой откройте покажи покажите
сделай сделайте напиши напишите проверь проверьте добавь добавьте убери уберите
исправь исправьте начни начните собери соберите поставь поставьте скачай скачайте
найди найдите удали удалите включи включите выключи выключите посмотри посмотрите
объясни объясните сравни сравните отправь отправьте повтори повторите верни верните
откати откатите
""".split())


def cell_width(s):
    w = 0
    for ch in s:
        if unicodedata.combining(ch):
            continue
        w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return w


def clip_width(s, width):
    """Обрезать строку по ширине ячеек. Хвост, который не влез, заменяется на многоточие."""
    if width <= 0 or not s:
        return ""
    if cell_width(s) <= width:
        return s
    ell = "…"
    limit = width - cell_width(ell)
    if limit <= 0:
        return ell if cell_width(ell) <= width else ""
    out, w = [], 0
    for ch in s:
        cw = cell_width(ch)
        if w + cw > limit:
            break
        out.append(ch)
        w += cw
    return "".join(out) + ell


def reply_text(messages):
    """Текст последнего ответа модели. Вызовы инструментов не считаются."""
    for m in reversed(messages or []):
        if m.get("role") != "assistant":
            continue
        content = m.get("content")
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            text = "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
        else:
            continue
        if text.strip():
            return text
    return ""


def _last_phrase(text):
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    line = _LEAD.sub("", lines[-1]).strip()
    chunks = [c.strip() for c in re.split(r"(?<=[.!?])\s+", line) if c.strip()]
    phrase = chunks[-1] if chunks else line
    phrase = phrase.strip(" \t\"'«»“”")
    if phrase.endswith((".", "!")):
        phrase = phrase[:-1].rstrip()
    return phrase


def _is_action(phrase):
    words = phrase.split()
    if not words:
        return False
    first = words[0].strip(".,;:").lower().replace("ё", "е")
    if first in {"давай", "давайте", "lets", "let's"}:
        return len(words) > 1 and _is_action(" ".join(words[1:]))
    if first in _EN or first in _IMPERATIVE:
        return True
    # перед «ть» гласная: «начать», «открыть». «скорость» и «часть» так не кончаются
    return bool(re.fullmatch(r"[а-я-]+(?:[аеиоуыэюя]ть|ти|чь|ться)", first))


def _choice(text):
    """Первый пункт списка в конце ответа: модель предлагает, что делать дальше."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    items, seen = [], False
    for ln in reversed(lines):
        m = re.match(r"^\d+[.)]\s+(.*\S)", ln)
        if m:
            seen = True
            items.append(m.group(1).strip().rstrip("."))
        elif seen:
            break
    items.reverse()
    for item in items:
        if item.lower().startswith(("что-то другое", "something else")):
            continue
        head = re.split(r"\s+[—–-]\s+", item, maxsplit=1)[0].strip().rstrip(".")
        return head or item
    return ""


def offer(text):
    """Короткая фраза в конце ответа, которую можно подставить в строку ввода.

    Пустая строка, если конец ответа — вопрос, пояснение или уже готовый результат.
    Список вариантов в конце важнее: берётся первый конкретный пункт.
    """
    phrase = _last_phrase(text)
    if phrase and "?" not in phrase and not phrase.endswith(":") and 2 <= len(phrase) <= _OFFER_MAX:
        if phrase.startswith("/") or _is_action(phrase):
            return phrase
    choice = _choice(text)
    if choice and "?" not in choice and 2 <= len(choice) <= _OFFER_MAX:
        return choice
    return ""


# --- буфер ---------------------------------------------------------------

class Buffer:
    def __init__(self, text=""):
        self.text = text
        self.pos = len(text)

    def set(self, text):
        self.text, self.pos = text, len(text)

    def insert(self, s):
        self.text = self.text[:self.pos] + s + self.text[self.pos:]
        self.pos += len(s)

    def backspace(self):
        if self.pos:
            self.text = self.text[:self.pos - 1] + self.text[self.pos:]
            self.pos -= 1

    def delete(self):
        self.text = self.text[:self.pos] + self.text[self.pos + 1:]

    def line_start(self):
        return self.text.rfind("\n", 0, self.pos) + 1

    def line_end(self):
        e = self.text.find("\n", self.pos)
        return len(self.text) if e < 0 else e

    def home(self):
        self.pos = self.line_start()

    def end(self):
        self.pos = self.line_end()

    def left(self):
        self.pos = max(0, self.pos - 1)

    def right(self):
        self.pos = min(len(self.text), self.pos + 1)

    def up(self):
        start = self.line_start()
        if start == 0:
            return False
        col = self.pos - start
        prev_start = self.text.rfind("\n", 0, start - 1) + 1
        self.pos = prev_start + min(col, start - 1 - prev_start)
        return True

    def down(self):
        e = self.text.find("\n", self.pos)
        if e < 0:
            return False
        col = self.pos - self.line_start()
        nxt = e + 1
        nxt_end = self.text.find("\n", nxt)
        nxt_end = len(self.text) if nxt_end < 0 else nxt_end
        self.pos = nxt + min(col, nxt_end - nxt)
        return True

    def _word_left_index(self):
        i = self.pos
        while i > 0 and self.text[i - 1].isspace():
            i -= 1
        while i > 0 and not self.text[i - 1].isspace():
            i -= 1
        return i

    def word_left(self):
        self.pos = self._word_left_index()

    def word_right(self):
        i, n = self.pos, len(self.text)
        while i < n and self.text[i].isspace():
            i += 1
        while i < n and not self.text[i].isspace():
            i += 1
        self.pos = i

    def kill_word_back(self):
        i = self._word_left_index()
        self.text = self.text[:i] + self.text[self.pos:]
        self.pos = i

    def kill_to_line_start(self):
        i = self.line_start()
        if i == self.pos and i > 0:     # уже в начале строки: убрать перевод строки перед ней
            i -= 1
        self.text = self.text[:i] + self.text[self.pos:]
        self.pos = i

    def kill_to_line_end(self):
        e = self.line_end()
        if e == self.pos and e < len(self.text):
            e += 1
        self.text = self.text[:self.pos] + self.text[e:]


# --- история ---------------------------------------------------------------

class History:
    LIMIT = 1000

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.items = []
        self.idx = None
        self.draft = ""
        if self.path and self.path.exists():
            for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    self.items.append(json.loads(line))
                except ValueError:
                    continue

    def add(self, text):
        self.idx = None
        if not text.strip() or (self.items and self.items[-1] == text):
            return
        self.items.append(text)
        self.items = self.items[-self.LIMIT:]
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text("\n".join(json.dumps(i, ensure_ascii=False) for i in self.items) + "\n",
                                     encoding="utf-8")
            except OSError:
                pass

    def prev(self, current):
        if not self.items:
            return None
        if self.idx is None:
            self.draft, self.idx = current, len(self.items)
        if self.idx == 0:
            return None
        self.idx -= 1
        return self.items[self.idx]

    def next(self):
        if self.idx is None:
            return None
        self.idx += 1
        if self.idx >= len(self.items):
            self.idx = None
            return self.draft
        return self.items[self.idx]


# --- клавиши -------------------------------------------------------------

@dataclass
class Key:
    vk: int = 0
    ch: str = ""
    state: int = 0


class Editor:
    def __init__(self, history=None, completer=None, ghost=""):
        self.buf = Buffer()
        self.history = history or History()
        self.completer = completer          # (префикс без «/») -> список имён
        self.hint = []                      # кандидаты для подсказки при Tab
        self.ghost = ghost or ""           # серое предложение; в буфер попадает только по Tab


def _printable(ch):
    return len(ch) > 0 and ch >= " " and ch != "\x7f"


def line_submitted(pairs):
    """Есть ли в потоке нажатий (vk, символ) набранный текст с Enter на конце.

    Пустой Enter и одни пробелы не в счёт: это не отправленная реплика, и останавливать
    работу из-за него незачем.
    """
    text = ""
    for vk, ch in pairs:
        if vk == VK_RETURN or ch in ("\r", "\n"):
            if text.strip():
                return True
            text = ""
        elif vk == VK_BACK:
            text = text[:-1]
        elif _printable(ch):
            text += ch
    return False


def apply_key(ed, key, paste=False):
    """Применяет нажатие к редактору. Возвращает SUBMIT, EOF, HINT или None."""
    b, vk, ch = ed.buf, key.vk, key.ch
    ctrl = bool(key.state & CTRL) and not (key.state & RALT and key.state & LCTRL)   # AltGr - не Ctrl
    shift, alt = bool(key.state & SHIFT), bool(key.state & ALT)

    if vk == VK_RETURN or ch in ("\r", "\n"):
        if paste or shift or alt or ctrl or ch == "\n":
            b.insert("\n")
            return None
        return SUBMIT
    if vk == VK_BACK:
        b.kill_word_back() if ctrl else b.backspace()
        return None
    if vk == VK_DELETE:
        b.delete()
        return None
    if vk == VK_LEFT:
        b.word_left() if ctrl else b.left()
        return None
    if vk == VK_RIGHT:
        b.word_right() if ctrl else b.right()
        return None
    if vk == VK_HOME:
        b.home()
        return None
    if vk == VK_END:
        b.end()
        return None
    if vk == VK_UP:
        if not b.up():
            old = ed.history.prev(b.text)
            if old is not None:
                b.set(old)
        return None
    if vk == VK_DOWN:
        if not b.down():
            new = ed.history.next()
            if new is not None:
                b.set(new)
        return None
    if vk == VK_TAB or ch == "\t":
        if paste:
            b.insert("    ")
            return None
        if ed.ghost and not b.text:
            b.set(ed.ghost)                 # принять серое предложение: оно становится обычным текстом
            return None
        return _complete(ed)
    if vk == VK_ESCAPE:
        return None
    if _printable(ch):
        b.insert(ch)
        return None
    # управляющие символы Ctrl+буква
    if ch == "\x03":                                    # Ctrl+C
        if b.text:
            b.set("")
            return None
        return EOF
    if ch == "\x04":                                    # Ctrl+D
        if not b.text:
            return EOF
        b.delete()
    elif ch == "\x01":
        b.home()
    elif ch == "\x05":
        b.end()
    elif ch == "\x0b":
        b.kill_to_line_end()
    elif ch == "\x15":
        b.kill_to_line_start()
    elif ch in ("\x17", "\x7f"):
        b.kill_word_back()
    return None


def _complete(ed):
    b = ed.buf
    before = b.text[:b.pos]
    if not (ed.completer and before.startswith("/") and " " not in before and "\n" not in before):
        b.insert("    ")
        return None
    names = ed.completer(before[1:])
    if not names:
        return None
    if len(names) == 1:
        b.text = "/" + names[0] + " " + b.text[b.pos:]
        b.pos = len(names[0]) + 2
        return None
    common = os.path.commonprefix(names)
    if len(common) > len(before) - 1:
        b.text = "/" + common + b.text[b.pos:]
        b.pos = len(common) + 1
        return None
    ed.hint = names
    return HINT


# --- отрисовка -----------------------------------------------------------

def render(text, pos, cols, prev_row=0, prompt=PROMPT, ghost=""):
    """Строка ANSI-последовательностей для перерисовки блока ввода.

    prev_row - строка блока (от его верха), на которой стоит курсор терминала сейчас.
    ghost рисуется серым только в пустой строке и в ширину окна не переносится.
    Возвращает (последовательность, новая строка курсора, всего строк блока).
    """
    cols = max(cols, 4)
    lines = text.split("\n")
    prefixes = [prompt if i == 0 else CONT for i in range(len(lines))]
    out = []
    if prev_row:
        out.append(f"\x1b[{prev_row}A")
    out.append("\r\x1b[J")
    rows = []
    for i, line in enumerate(lines):
        shown = line.replace("\t", "    ")
        gray = ""
        if ghost and text == "" and i == 0:
            gray = clip_width(ghost, cols - cell_width(prefixes[i]))
        out.append(prefixes[i] + shown)
        if gray:
            out.append(GHOST + gray + RESET)
        rows.append(max(1, ceil(cell_width(prefixes[i] + shown + gray) / cols)))
        if i < len(lines) - 1:
            out.append("\r\n")
    total = sum(rows)
    end_row = total - 1
    # положение курсора
    before = text[:pos].split("\n")
    li = len(before) - 1
    wp = cell_width(prefixes[li] + before[-1].replace("\t", "    "))
    row_in, col = divmod(wp, cols)
    if col == 0 and wp > 0 and len(before[-1]) == len(lines[li]):
        row_in, col = wp // cols - 1, cols - 1      # курсор после ровно заполненной строки
    target = sum(rows[:li]) + row_in
    if end_row > target:
        out.append(f"\x1b[{end_row - target}A")
    elif target > end_row:
        out.append(f"\x1b[{target - end_row}B")
    out.append(f"\x1b[{col + 1}G")
    return "".join(out), target, total


# --- консоль Windows -----------------------------------------------------

class ConsoleReader:
    """Чтение событий консоли через ReadConsoleInputW."""

    KEY_EVENT = 0x0001

    def __init__(self):
        import ctypes
        from ctypes import wintypes as w
        self.ct = ctypes
        k = self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class KEY(ctypes.Structure):
            _fields_ = [("bKeyDown", w.BOOL), ("wRepeatCount", w.WORD), ("wVirtualKeyCode", w.WORD),
                        ("wVirtualScanCode", w.WORD), ("uChar", w.WCHAR), ("dwControlKeyState", w.DWORD)]

        class EVENT(ctypes.Union):
            _fields_ = [("Key", KEY), ("pad", ctypes.c_char * 16)]

        class RECORD(ctypes.Structure):
            _fields_ = [("EventType", w.WORD), ("Event", EVENT)]

        self.KEY, self.RECORD = KEY, RECORD
        k.GetStdHandle.restype = w.HANDLE
        k.GetConsoleMode.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
        k.SetConsoleMode.argtypes = [w.HANDLE, w.DWORD]
        self.hin, self.hout = k.GetStdHandle(-10), k.GetStdHandle(-11)
        k.ReadConsoleInputW.argtypes = [w.HANDLE, ctypes.POINTER(RECORD), w.DWORD, ctypes.POINTER(w.DWORD)]
        k.PeekConsoleInputW.argtypes = [w.HANDLE, ctypes.POINTER(RECORD), w.DWORD, ctypes.POINTER(w.DWORD)]
        k.WriteConsoleInputW.argtypes = [w.HANDLE, ctypes.POINTER(RECORD), w.DWORD, ctypes.POINTER(w.DWORD)]
        k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
        k.WaitForSingleObject.restype = w.DWORD
        self._saved = None
        self._queue = []

    @classmethod
    def available(cls):
        if os.name != "nt" or not (sys.stdin.isatty() and sys.stdout.isatty()):
            return False
        try:
            r = cls()
            mode = r.ct.c_ulong()
            return bool(r.k32.GetConsoleMode(r.hin, r.ct.byref(mode))) and \
                bool(r.k32.GetConsoleMode(r.hout, r.ct.byref(mode)))
        except (OSError, AttributeError, ImportError):
            return False

    def __enter__(self):
        ct = self.ct
        mi, mo = ct.c_ulong(), ct.c_ulong()
        self.k32.GetConsoleMode(self.hin, ct.byref(mi))
        self.k32.GetConsoleMode(self.hout, ct.byref(mo))
        self._saved = (mi.value, mo.value)
        self.k32.SetConsoleMode(self.hin, 0)                       # без эха, построчного режима и Ctrl+C-сигнала
        self.k32.SetConsoleMode(self.hout, mo.value | 0x0004 | 0x0001)   # VT-последовательности
        return self

    def __exit__(self, *exc):
        if self._saved:
            self.k32.SetConsoleMode(self.hin, self._saved[0])
            self.k32.SetConsoleMode(self.hout, self._saved[1])

    def _key_from(self, rec):
        k = rec.Event.Key
        return Key(k.wVirtualKeyCode, k.uChar if k.uChar != "\x00" else "", k.dwControlKeyState), k.wRepeatCount

    def read_key(self, timeout=None):
        """Следующее нажатие (только нажатие, не отпускание).

        Без timeout ждёт сколько угодно; с timeout возвращает TIMEOUT, если за это время
        нажатий не было.
        """
        if self._queue:
            return self._queue.pop(0)
        ct = self.ct
        rec, n = self.RECORD(), ct.c_ulong()
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            if deadline is not None:
                left = int(max(0.0, deadline - time.monotonic()) * 1000)
                if self.k32.WaitForSingleObject(self.hin, left) != 0:      # WAIT_OBJECT_0: ввода нет
                    return TIMEOUT
            self.k32.ReadConsoleInputW(self.hin, ct.byref(rec), 1, ct.byref(n))
            if rec.EventType != self.KEY_EVENT or not rec.Event.Key.bKeyDown:
                continue
            key, repeat = self._key_from(rec)
            if not key.ch and key.vk in _MOD_KEYS:                          # только модификаторы
                continue
            if "\ud800" <= key.ch <= "\udbff":              # суррогатная пара: ждём вторую половину
                low = self.read_key()
                key = Key(key.vk, (key.ch + low.ch).encode("utf-16", "surrogatepass").decode("utf-16"), key.state)
            self._queue.extend([key] * (max(repeat, 1) - 1))
            return key

    def has_pending_enter(self):
        """В очереди набран текст и нажат Enter (пустой Enter не в счёт)."""
        if self._queue:
            return line_submitted((k.vk, k.ch) for k in self._queue)
        ct = self.ct
        cap = 512                              # очереди в 64 записи не хватает длинной строке
        arr, n = (self.RECORD * cap)(), ct.c_ulong()
        if not self.k32.PeekConsoleInputW(self.hin, arr, cap, ct.byref(n)):
            return False
        pairs = [(arr[i].Event.Key.wVirtualKeyCode, arr[i].Event.Key.uChar)
                 for i in range(min(n.value, cap))
                 if arr[i].EventType == self.KEY_EVENT and arr[i].Event.Key.bKeyDown]
        return line_submitted(pairs)

    def has_pending_keydown(self):
        """Есть ли в очереди нажатие, которое стоит считать вводом (модификаторы не в счёт)."""
        if self._queue:
            return True
        ct = self.ct
        arr, n = (self.RECORD * 64)(), ct.c_ulong()
        if not self.k32.PeekConsoleInputW(self.hin, arr, 64, ct.byref(n)):
            return False
        for i in range(n.value):
            ev = arr[i]
            if ev.EventType != self.KEY_EVENT or not ev.Event.Key.bKeyDown:
                continue
            if not ev.Event.Key.uChar and ev.Event.Key.wVirtualKeyCode in _MOD_KEYS:
                continue                        # Shift/Ctrl/Alt/Win: мисклик, а не текст
            return True
        return False

    def inject(self, keys):
        """Кладёт нажатия в очередь ввода консоли (для самопроверки)."""
        ct = self.ct
        recs = (self.RECORD * (len(keys) * 2))()
        i = 0
        for key in keys:
            for down in (1, 0):
                r = recs[i]
                r.EventType = self.KEY_EVENT
                r.Event.Key.bKeyDown = down
                r.Event.Key.wRepeatCount = 1
                r.Event.Key.wVirtualKeyCode = key.vk
                r.Event.Key.uChar = key.ch or "\x00"
                r.Event.Key.dwControlKeyState = key.state
                i += 1
        written = ct.c_ulong()
        self.k32.WriteConsoleInputW(self.hin, recs, i, ct.byref(written))


# --- консоль POSIX (Linux/macOS): termios raw + разбор escape-последовательностей ---

class PosixReader:
    """Чтение клавиш через termios (raw-режим) и разбор ANSI-последовательностей.

    Даёт те же Key(vk, ch, state), что ConsoleReader на Windows: apply_key и render не знают об ОС.
    """

    _SEQ = {                       # последовательность -> vk
        "\x1b[A": VK_UP, "\x1b[B": VK_DOWN, "\x1b[C": VK_RIGHT, "\x1b[D": VK_LEFT,
        "\x1b[H": VK_HOME, "\x1b[F": VK_END, "\x1b[1~": VK_HOME, "\x1b[4~": VK_END,
        "\x1b[7~": VK_HOME, "\x1b[8~": VK_END,
        "\x1bOH": VK_HOME, "\x1bOF": VK_END,
        "\x1b[3~": VK_DELETE,
        "\x1b[Z": VK_TAB,         # Shift+Tab
    }
    _CSI_CTRL = {                  # \x1b[1;5D и прочие Ctrl+стрелки/Ctrl+буквы
        "5A": VK_UP, "5B": VK_DOWN, "5C": VK_RIGHT, "5D": VK_LEFT,
        "5H": VK_HOME, "5F": VK_END,
    }

    def __init__(self):
        import termios
        import tty
        self._termios, self._tty = termios, tty
        self._fd = sys.stdin.fileno()
        self._saved = None
        self._pending = b""

    @classmethod
    def available(cls):
        if os.name == "nt" or not (sys.stdin.isatty() and sys.stdout.isatty()):
            return False
        try:
            import termios, tty  # noqa: F401
            return True
        except ImportError:
            return False

    def __enter__(self):
        self._saved = self._termios.tcgetattr(self._fd)
        self._tty.setraw(self._fd)
        return self

    def __exit__(self, *exc):
        if self._saved is not None:
            self._termios.tcsetattr(self._fd, self._termios.TCSADRAIN, self._saved)

    def _read1(self):
        return os.read(self._fd, 1)

    def _read_seq(self, first):
        """Дочитывает escape-последовательность после первого \x1b."""
        seq = first
        while True:
            ch = self._read1()
            if not ch:
                break
            seq += ch
            if len(seq) > 1 and seq[-1:] in b"~ABCDFHZ":     # финальный символ CSI
                break
            if seq[-1:] not in b";0123456789[":      # не продолжаем: что-то другое
                break
        return seq

    def read_key(self, timeout=None):
        if timeout is not None:
            import select
            ready = select.select([self._fd], [], [], timeout)[0]
            if not ready:
                return TIMEOUT
        raw = self._read1()
        if not raw:
            raise EOFError
        if raw == b"\x1b":
            seq = self._read_seq(raw)
            if seq == b"\x1b":
                return Key(VK_ESCAPE, "", 0)
            vk = self._SEQ.get(seq.decode("utf-8", "replace"))
            if vk:
                state = SHIFT if seq == b"\x1b[Z" else 0
                return Key(vk, "", state)
            if seq.startswith(b"\x1b[") and seq[-1:] in b"ABCDFH":    # \x1b[1;5C = Ctrl+right
                parts = seq[2:-1].decode("utf-8", "replace").split(";")
                vk = self._CSI_CTRL.get((parts[-1] if len(parts) > 1 else "5") + seq[-1:].decode())
                # "1;5C" -> параметр 5 + финальный C = "5C" (Ctrl+right)
                if vk:
                    return Key(vk, "", CTRL)
            return None                     # прочее (\x1bOC и т.п.): Reader.read сам пропускает None
        b = raw
        while True:                                    # добираем UTF-8-символ целиком
            try:
                ch = b.decode("utf-8")
                break
            except UnicodeDecodeError:
                nxt = self._read1()
                if not nxt:
                    ch = b.decode("utf-8", "replace")
                    break
                b += nxt
        if b == b"\r" or b == b"\n":
            return Key(VK_RETURN, "\r", 0)
        if b in (b"\x7f", b"\x08"):
            return Key(VK_BACK, "", 0)
        if b == b"\t":
            return Key(VK_TAB, "\t", 0)
        if b == b"\x03":
            return Key(0, "\x03", 0)                  # Ctrl+C
        if b == b"\x04":
            return Key(0, "\x04", 0)                  # Ctrl+D
        if b == b"\x01":
            return Key(0, "\x01", 0)                  # Ctrl+A
        if b == b"\x05":
            return Key(0, "\x05", 0)                  # Ctrl+E
        if b == b"\x0b":
            return Key(0, "\x0b", 0)                  # Ctrl+K
        if b == b"\x15":
            return Key(0, "\x15", 0)                  # Ctrl+U
        if b == b"\x17":
            return Key(0, "\x17", 0)                  # Ctrl+W
        if len(ch) == 1 and ch >= " ":
            return Key(0, ch, 0)
        return None

    def has_pending_keydown(self):
        """Есть ли ещё байты ввода (вставка буфера идёт пачкой)."""
        import select
        r, _, _ = select.select([self._fd], [], [], 0)
        return bool(r) or bool(self._pending)

    def has_pending_enter(self):
        """В строчном режиме ввод приходит только по Enter: есть байты - реплика отправлена.

        Пустую строку тут отличить нечем (байты не заглянуть, не прочитав) - на POSIX пустой
        Enter тоже считается отправкой.
        """
        return self.has_pending_keydown()


def _terminal_cols():
    try:
        return os.get_terminal_size().columns
    except OSError:
        return 80


class Reader:
    """Читает сообщение пользователя: редактор в консоли Windows или обычный input()."""

    def __init__(self, history_path=None, completer=None):
        self.history = History(history_path)
        self.completer = completer
        if ConsoleReader.available():
            self.console = ConsoleReader()
        elif PosixReader.available():
            self.console = PosixReader()
        else:
            self.console = None

    @property
    def rich(self):
        return self.console is not None

    def read(self, prompt=PROMPT, ghost="", idle=None):
        """Возвращает введённый текст; EOFError - пользователь вышел (Ctrl+C/Ctrl+D на пустой строке).

        idle - сколько секунд ждать, пока буфер пуст; None - приглашение исчезло, ничего не введено.
        Пока в буфере есть текст, ждём сколько угодно.
        """
        if not self.console:
            return input(prompt)
        ed = Editor(self.history, self.completer, ghost)
        out = sys.stdout
        with self.console as con:
            row = 0
            seq, row, total = render("", 0, _terminal_cols(), 0, prompt, ghost)
            out.write(seq)
            out.flush()
            while True:
                key = con.read_key(idle if (idle is not None and not ed.buf.text) else None)
                if key is TIMEOUT:                    # пусто и тишина: приглашение исчезает само
                    out.write("\r\x1b[2K")
                    out.flush()
                    return None
                if key is None:                       # клавиша без смысла для редактора (F1, Ctrl+Shift+...)
                    continue
                paste = con.has_pending_keydown()
                action = apply_key(ed, key, paste)
                if action == SUBMIT:
                    break
                if action == EOF:
                    out.write("\r\n")
                    out.flush()
                    raise EOFError
                if paste and action is None:
                    continue                                   # во время вставки перерисовываем только в конце
                if action == HINT:
                    below = total - 1 - row
                    out.write((f"\x1b[{below}B" if below else "") + "\r\n" + "  ".join("/" + n for n in ed.hint) + "\r\n")
                    row = 0
                seq, row, total = render(ed.buf.text, ed.buf.pos, _terminal_cols(), row, prompt, ed.ghost)
                out.write(seq)
                out.flush()
            # курсор под блок
            below = total - 1 - row
            out.write((f"\x1b[{below}B" if below else "") + "\r\n")
            out.flush()
        text = ed.buf.text
        self.history.add(text)
        return text


def read_message(reader, prompt=PROMPT, ghost="", idle=None):
    """Сообщение пользователя с поддержкой блока между тройными кавычками.

    idle - таймаут пустого приглашения (см. Reader.read); None - ничего не введено и не отправлено.
    """
    text = reader.read(prompt, ghost, idle)
    if text is None:
        return None
    stripped = text.strip()
    if not stripped.startswith('"""'):
        return text
    body = stripped[3:]
    if body.rstrip().endswith('"""'):
        return body.rstrip()[:-3].strip("\n")
    parts = [body]
    while True:
        line = reader.read(CONT)
        if line.rstrip().endswith('"""'):
            parts.append(line.rstrip()[:-3])
            break
        parts.append(line)
    return "\n".join(parts).strip("\n")
