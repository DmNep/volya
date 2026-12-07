"""Слэш-команды. Строка, начинающаяся с /, обрабатывается здесь, а не уходит в модель.

Имя разрешается так: алиас из config.toml -> встроенный алиас -> точное имя -> однозначный префикс.
"""
from __future__ import annotations

import os
import re

REGISTRY = {}       # имя -> (функция, краткое описание)
BUILTIN_ALIASES = {"exit": "quit", "q": "quit", "h": "help", "?": "help"}
NAME_RE = re.compile(r"^[\w?-]+$")


class Quit(Exception):
    """Команда просит завершить программу."""


def command(name, summary):
    def deco(fn):
        REGISTRY[name] = (fn, summary)
        return fn
    return deco


def check_aliases(aliases):
    """Оставляет рабочие алиасы из конфига, для остальных возвращает предупреждения."""
    good, warnings = {}, []
    for key, value in aliases.items():
        target = value.split(None, 1)[0] if value.split() else ""
        if not NAME_RE.match(key):
            warnings.append(f"алиас {key!r}: недопустимое имя")
        elif key in REGISTRY:
            warnings.append(f"алиас {key!r} перекрывает настоящую команду, пропущен")
        elif target not in REGISTRY:
            warnings.append(f"алиас {key!r} -> {value!r}: нет команды {target!r} (алиас на алиас не поддерживается)")
        else:
            good[key] = value
    return good, warnings


def resolve(word, aliases):
    """-> (имя команды, лишние аргументы, ошибка). Ошибка пустая, если разобрано."""
    word = word.lower()
    if word in aliases:
        parts = aliases[word].split(None, 1)
        return parts[0], parts[1] if len(parts) > 1 else "", ""
    if word in BUILTIN_ALIASES:
        return BUILTIN_ALIASES[word], "", ""
    if word in REGISTRY:
        return word, "", ""
    found = sorted(n for n in REGISTRY if n.startswith(word))
    if len(found) == 1:
        return found[0], "", ""
    if len(found) > 1:
        return "", "", f"/{word}: подходит несколько команд: " + ", ".join("/" + n for n in found)
    return "", "", f"неизвестная команда /{word} (список: /help)"


def candidates(prefix, aliases):
    """Имена для Tab-дополнения."""
    names = set(REGISTRY) | set(BUILTIN_ALIASES) | set(aliases)
    return sorted(n for n in names if n.startswith(prefix.lower()))


def is_command(text):
    """Строка вида `/имя ...`; пути вроде /etc/hosts командами не считаются."""
    if len(text) < 2 or text[0] != "/" or text[1].isspace():
        return False
    return bool(NAME_RE.match(text[1:].split(None, 1)[0]))


def dispatch(app, text):
    """Выполняет команду. Бросает Quit для выхода."""
    body = text[1:].strip()
    word, _, rest = body.partition(" ")
    name, extra, error = resolve(word, app.aliases)
    if error:
        app.console.line(error)
        return
    args = (extra + " " + rest).strip() if extra else rest.strip()
    REGISTRY[name][0](app, args)


# --- команды ------------------------------------------------------------

@command("quit", "выйти (сессия уже сохранена)")
def _quit(app, args):
    raise Quit


@command("help", "список команд")
def _help(app, args):
    c = app.console
    for name in sorted(REGISTRY):
        c.line(f"  /{name:<8} {REGISTRY[name][1]}")
    shown = {**{k: v for k, v in BUILTIN_ALIASES.items()}, **app.aliases}
    if shown:
        c.line("  алиасы: " + ", ".join(f"/{k} = /{v}" for k, v in sorted(shown.items())))
    c.line("  Shift+Enter - новая строка, Enter - отправить, \"\"\" - блок текста, Tab - дополнить команду")


@command("model", "показать или сменить модель/бэкенд: /model [бэкенд | id модели]")
def _model(app, args):
    app.set_model(args)


@command("meter", "подробный счётчик контекста, токенов и стоимости")
def _meter(app, args):
    a = app.agent
    r = a.last_reply
    speed = f" | последний ответ {r.tokens_out / r.latency_s:.1f} ток/с" if r and r.latency_s else ""
    app.console.line(a.meter().strip() + f"\n[сообщений в истории: {len(a.messages)} | сессия: {a.session.name}{speed}]")


@command("clear", "очистить историю диалога")
def _clear(app, args):
    app.agent.clear()
    app.console.line("[история очищена]")


@command("cwd", "показать или сменить рабочую папку: /cwd [путь]")
def _cwd(app, args):
    if args:
        try:
            os.chdir(os.path.expanduser(args.strip('"')))
        except OSError as e:
            app.console.line(f"[ошибка] {e}")
            return
    app.console.line(os.getcwd())
    if args:
        app.agent.follow_cwd()


def warn_other_folder(console, meta):
    if meta.get("cwd") and os.path.normcase(meta["cwd"]) != os.path.normcase(os.getcwd()):
        console.line(f"[создана в папке {meta['cwd']}, сейчас вы в {os.getcwd()}; перейти: /cwd]")


# --- сессии, откат, контекст, навыки ------------------------------------

def _age(mtime):
    import time
    d = max(0, int(time.time() - mtime))
    for size, unit in ((86400, "д"), (3600, "ч"), (60, "мин")):
        if d >= size:
            return f"{d // size} {unit} назад"
    return "только что"


@command("session", "список сессий или переход: /session [номер | имя]")
def _session(app, args):
    from .session import Session
    c, a = app.console, app.agent
    sessions = Session.all()
    if not args:
        if not sessions:
            c.line("сохранённых сессий нет")
        for i, s in enumerate(sessions[:15], 1):
            try:
                info = s.info()
            except OSError:
                continue
            mark = "*" if s.name == a.session.name else " "
            c.line(f" {mark}{i:>2}. {info['name']:<20} {info['messages']:>4} сообщ.  {_age(info['mtime']):<14} "
                   f"{info['model'][:24]:<24} {info['preview']}")
        return
    target = None
    if args.isdigit() and 1 <= int(args) <= len(sessions):
        target = sessions[int(args) - 1]
    else:
        wanted = Session.named(args)
        if wanted.exists():
            target = wanted
    if target is None:
        c.line(f"нет сессии {args!r} (список: /session)")
        return
    meta = a.open_session(target)
    c.line(f"[сессия {target.name}: {len(a.messages)} сообщений]")
    warn_other_folder(c, meta)


@command("new", "начать новую сессию: /new [имя]")
def _new(app, args):
    try:
        app.agent.new_session(args or None)
    except FileExistsError as e:
        app.console.line(f"[ошибка] {e}")
        return
    app.console.line(f"[новая сессия {app.agent.session.name}]")


@command("fork", "скопировать текущую сессию и работать в копии: /fork [имя]")
def _fork(app, args):
    try:
        child = app.agent.fork_session(args or None)
    except FileExistsError as e:
        app.console.line(f"[ошибка] {e}")
        return
    app.console.line(f"[копия {child.name}: {len(app.agent.messages)} сообщений]")


@command("undo", "откатить последний ход: файлы и историю (нужен флаг --undo)")
def _undo(app, args):
    from .shadow import ShadowError
    try:
        text, created, changed = app.agent.undo_turn()
    except ShadowError as e:
        app.console.line(f"[ошибка] {e}")
        return
    app.console.line(f"[откат: удалено новых файлов {created}, восстановлено изменённых {changed}]")
    if text:
        app.console.line("запрос был: " + " ".join(text.split())[:200])


@command("compact", "попросить модель сделать резюме и сбросить контекст (reset)")
def _compact(app, args):
    from .loop import COMPACT_PROMPT
    before = len(app.agent.messages)
    app.agent.ask(COMPACT_PROMPT)
    app.console.line(app.agent.meter())
    if len(app.agent.messages) >= before + 2 and not any(
            b.get("type") == "tool_use" and b.get("name") == "reset"
            for m in app.agent.messages[before:] if m["role"] == "assistant" and isinstance(m["content"], list)
            for b in m["content"]):
        app.console.line("[модель не вызвала reset; история не сжата]")


@command("trace", "где лежат трассировка и файл сессии")
def _trace(app, args):
    from . import trace
    a = app.agent
    app.console.line(f"трассировка: {trace.path_for(a.session.name)}")
    app.console.line(f"сессия:      {a.session.path}")


@command("probe", "проверить подключённый сервер: инструменты, кириллица, usage, окно, скорость")
def _probe(app, args):
    from . import probe
    probe.run(app.agent.backend, app.console.line)


@command("skills", "список навыков (markdown-инструкции для модели)")
def _skills(app, args):
    from . import skills
    found = skills.find(os.getcwd())
    if not found:
        app.console.line("навыков нет. Положите .md в ~/.volya/skills/ или .volya/skills/ проекта")
    for s in found:
        app.console.line(f"  {s.name:<18} {s.description[:70]}  [{'проект' if s.project else 'общий'}] {s.path}")
