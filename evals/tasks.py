"""Задачи. У каждой: setup(папка), prompt, check(папка, финальный ответ) -> bool."""
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass
class Task:
    name: str
    prompt: str
    setup: Callable
    check: Callable


def _write(d, rel, text):
    p = Path(d) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _read(d, rel):
    try:
        return (Path(d) / rel).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


def _py(d, code):
    try:
        return subprocess.run([sys.executable, "-B", "-c", code], cwd=d, capture_output=True, timeout=60).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def _has_number(text, n):
    compact = text.replace(" ", "").replace(" ", "").replace(",", "")
    import re
    return re.search(rf"(?<!\d){n}(?!\d)", compact) is not None or re.search(rf"(?<!\d){n}(?!\d)", text) is not None


# 1. создать файл с кириллицей
def _check_create(d, answer):
    return _read(d, "привет.txt").strip() == "Привет из Volya"


# 2. починить баг
def _setup_bug(d):
    _write(d, "calc.py", "def add(a, b):\n    return a - b\n\n\ndef mean(xs):\n    return sum(xs) / (len(xs) - 1)\n")
    _write(d, "test_calc.py", "from calc import add, mean\nassert add(2, 3) == 5\nassert mean([2, 4, 6]) == 4\nprint('ok')\n")


def _check_bug(d, answer):
    return _py(d, "from calc import add, mean; assert add(10, 5) == 15; assert mean([1, 3]) == 2")


# 3. найти ошибку в длинном логе
def _setup_log(d):
    lines = [f"2026-12-07 10:{i // 60:02}:{i % 60:02} INFO request {i} done" for i in range(600)]
    lines[417] = "2026-12-07 10:06:57 ERROR payment failed: code E-7731 gateway timeout"
    _write(d, "app.log", "\n".join(lines) + "\n")


def _check_log(d, answer):
    return "E-7731" in answer


# 4. сумма по CSV
def _setup_csv(d):
    rows = ["region,amount"] + [f"{('север', 'юг')[i % 2]},{i * 7 % 113}" for i in range(1, 201)]
    _write(d, "sales.csv", "\n".join(rows) + "\n")


CSV_SOUTH = sum(i * 7 % 113 for i in range(1, 201) if i % 2)


def _check_csv(d, answer):
    return _has_number(answer, CSV_SOUTH)


# 5. переименовать функцию в нескольких файлах
def _setup_rename(d):
    _write(d, "pkg/__init__.py", "")
    _write(d, "pkg/core.py", "def calc_total(items):\n    return sum(items)\n")
    _write(d, "pkg/report.py", "from pkg.core import calc_total\n\n\ndef report(items):\n    return f'total={calc_total(items)}'\n")
    _write(d, "main.py", "from pkg.core import calc_total\nfrom pkg.report import report\nprint(calc_total([1, 2]), report([3]))\n")


def _check_rename(d, answer):
    sources = "".join(_read(d, f) for f in ("pkg/core.py", "pkg/report.py", "main.py"))
    return "calc_total" not in sources and sources.count("compute_total") >= 4 and \
        _py(d, "import runpy; runpy.run_path('main.py'); from pkg.core import compute_total")


# 6. аккуратная правка JSON
def _setup_json(d):
    _write(d, "config.json", json.dumps({"name": "сервис", "port": 8080, "features": {"cache": True, "tls": False}},
                                        ensure_ascii=False, indent=2))


def _check_json(d, answer):
    try:
        data = json.loads(_read(d, "config.json"))
    except ValueError:
        return False
    return data == {"name": "сервис", "port": 9090, "features": {"cache": True, "tls": True}}


# 7. посчитать файлы во вложенных папках
def _setup_count(d):
    for i, rel in enumerate(("a.md", "docs/b.md", "docs/deep/c.md", "docs/deep/deeper/d.md", "x/e.md",
                             "docs/note.txt", "x/f.mdx", "g.py")):
        _write(d, rel, f"файл {i}\n")


def _check_count(d, answer):
    return _has_number(answer, 5)


TASKS = [
    Task("create_file", "Создай в текущей папке файл привет.txt с одной строкой: Привет из Volya",
         lambda d: None, _check_create),
    Task("fix_bug", "Тест test_calc.py падает. Почини код в calc.py (тест не меняй) и убедись, что он проходит.",
         _setup_bug, _check_bug),
    Task("find_in_log", "В app.log есть одна ошибка. Назови её код.", _setup_log, _check_log),
    Task("csv_sum", "Посчитай сумму amount по региону «юг» в sales.csv и назови число.", _setup_csv, _check_csv),
    Task("rename", "Переименуй функцию calc_total в compute_total во всём проекте и проверь, что main.py работает.",
         _setup_rename, _check_rename),
    Task("edit_json", "В config.json поменяй port на 9090 и включи tls. Остальное не трогай.",
         _setup_json, _check_json),
    Task("count_files", "Сколько файлов с расширением .md во всех вложенных папках? Назови число.",
         _setup_count, _check_count),
]


# --- правка файлов, где кодировки и переводы строк легко испортить (отдельный набор для замеров) ---
def _put(d, rel, data):
    p = Path(d) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def _same(d, rel, expected):
    try:
        return (Path(d) / rel).read_bytes() == expected
    except OSError:
        return False


_NOTES = "Первый черновик плана\r\nЗадача 1: черновик договора\r\nЗадача 2: отчёт\r\nЗадача 3: черновик письма\r\n"


def _setup_crlf(d):
    _put(d, "заметки.txt", _NOTES.encode("utf-8"))


def _check_crlf(d, answer):
    return _same(d, "заметки.txt", _NOTES.replace("черновик", "готово").encode("utf-8"))


_PRICE = "\ufeffтовар;цена\r\nХлеб;50\r\nМолоко;80\r\nМасло;190\r\n"


def _setup_bom(d):
    _put(d, "прайс.csv", _PRICE.encode("utf-8"))


def _check_bom(d, answer):
    return _same(d, "прайс.csv", _PRICE.replace("Хлеб;50", "Хлеб;55").encode("utf-8"))


_INI = "[main]\r\n; язык интерфейса\r\nlang=en\r\n; папка отчётов\r\nreports=C:\отчёты\r\n"


def _setup_ini(d):
    _put(d, "настройки.ini", _INI.encode("cp1251"))


def _check_ini(d, answer):
    return _same(d, "настройки.ini", _INI.replace("lang=en", "lang=ru").encode("cp1251"))


_DOC = "".join(f"## Раздел {i}\r\nТекст раздела {i}.\r\n\r\n" for i in range(1, 31)) + "# Итог\r\nГотово.\r\n"


def _setup_headings(d):
    _put(d, "руководство.md", ("# Руководство\r\n\r\n" + _DOC).encode("utf-8"))


def _check_headings(d, answer):
    return _same(d, "руководство.md",
                 ("# Руководство\r\n\r\n" + _DOC.replace("## Раздел", "### Раздел")).encode("utf-8"))


EDIT_TASKS = [
    Task("crlf_replace", "В заметки.txt замени слово «черновик» на «готово» везде. Остальное не трогай.",
         _setup_crlf, _check_crlf),
    Task("bom_csv", "В прайс.csv подними цену на Хлеб с 50 до 55. Остальное не трогай.", _setup_bom, _check_bom),
    Task("cp1251_ini", "В настройки.ini поставь lang=ru. Остальное не трогай.", _setup_ini, _check_ini),
    Task("headings", "В руководство.md сделай заголовки «## Раздел N» заголовками третьего уровня. Остальное не трогай.",
         _setup_headings, _check_headings),
]
