r"""Ручная проверка редактора в НАСТОЯЩЕЙ консоли Windows (не входит в unittest).

Запуск из PowerShell / Windows Terminal:  python tests\manual_console.py
Нажатия подаются в очередь ввода консоли через WriteConsoleInputW, затем читаются настоящим Reader.
"""
import os
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from volya.lineedit import (ConsoleReader, Key, Reader, SHIFT, CTRL, VK_RETURN, VK_UP)  # noqa: E402

ENTER = Key(VK_RETURN, "\r")
SHIFT_ENTER = Key(VK_RETURN, "\r", SHIFT)


def text(s):
    return [Key(0, ch) for ch in s]


def run(name, keys, expect, reader, late=None):
    reader.console.inject(keys)
    if late:   # нажатия «через время»: так ведёт себя человек, а не вставка
        threading.Timer(0.5, reader.console.inject, [late]).start()
    try:
        got = reader.read()
    except EOFError:
        got = "<EOF>"
    ok = got == expect
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {got!r}" + ("" if ok else f"  (ожидалось {expect!r})"))
    return ok


def main():
    if not ConsoleReader.available():
        print("Не настоящая консоль: запустите из PowerShell или Windows Terminal.")
        return 2
    with tempfile.TemporaryDirectory() as d:
        r = Reader(os.path.join(d, "history"), lambda p: [n for n in ("clear", "cwd", "help") if n.startswith(p)])
        results = [
            run("Enter отправляет", text("привет, мир") + [ENTER], "привет, мир", r),
            run("Shift+Enter - новая строка", text("абзац 1") + [SHIFT_ENTER] + text("абзац 2") + [ENTER],
                "абзац 1\nабзац 2", r),
            run("Ctrl+J - новая строка", text("a") + [Key(0x4A, "\n", CTRL)] + text("b") + [ENTER], "a\nb", r),
            run("вставка: Enter внутри очереди - перевод строки", text("x") + [ENTER] + text("y") + [ENTER],
                "x\ny", r),
            run("длинная строка с переносом", text("я" * 200) + [ENTER], "я" * 200, r),
            run("история: стрелка вверх", [Key(VK_UP)] + [ENTER], "я" * 200, r),
            run("Tab дополняет команду", text("/he") + [Key(0x09, "\t")], "/help ", r, late=[ENTER]),
            run("Ctrl+C на пустой строке - выход", [Key(0x43, "\x03", CTRL)], "<EOF>", r),
        ]
    print("\nИТОГО:", "все проверки пройдены" if all(results) else "ЕСТЬ ОШИБКИ")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
