"""Командная строка и интерактивный режим."""
from __future__ import annotations

import argparse
import os
import sys

from . import __version__, commands, config, probe, profiles
from .backends import BackendError, make
from .commands import Quit
from .lineedit import Reader, read_message
from .loop import Agent
from .session import Session
from .shadow import Shadow
from .ui import Console, get_title, set_title, window_title


HINT = """
Volya нужна модель. Выберите любой путь и запустите volya снова (строки для PowerShell).

Локальная модель, ключ не нужен (LM Studio, Ollama, llama.cpp и любой OpenAI-совместимый сервер):
  $env:VOLYA_BASE_URL = "http://127.0.0.1:1234/v1"     # адрес вашего сервера

Облако Anthropic, нужен ключ API (platform.claude.com):
  $env:ANTHROPIC_API_KEY = "sk-ant-..."

Переменные действуют в текущем окне. Чтобы не задавать их каждый раз, опишите бэкенд в
{path}
Пример: https://github.com/DmNep/volya/blob/master/docs/config.md"""


def report_backend_error(console, spec, error):
    """Ошибка подключения; без ключа Anthropic (обычно это первый запуск) добавляет, что делать."""
    console.line(f"[ошибка] {error}")
    key = spec.api_key or os.environ.get(spec.api_key_env or "ANTHROPIC_API_KEY", "")
    if spec.kind == "anthropic" and not key:
        console.line(HINT.format(path=config.home() / "config.toml"))


class App:
    """Всё, что нужно слэш-командам: агент, консоль, конфиг."""

    def __init__(self, cfg, agent, console):
        self.cfg, self.agent, self.console = cfg, agent, console
        self.aliases, warnings = commands.check_aliases(cfg.aliases)
        for w in cfg.warnings + warnings:
            console.line(f"[config] {w}")

    def complete(self, prefix):
        return commands.candidates(prefix, self.aliases)

    def banner(self):
        a = self.agent
        flags = []
        if a.shadow is not None:
            flags.append("undo")
        if a.threshold():
            flags.append(f"autocompact {int(a.threshold() * 100)}%")
        extra = " | " + ", ".join(flags) if flags else ""
        self.console.line(f"[{a.backend_name}: {a.backend.describe()} | сессия {a.session.name}{extra}]")

    def set_model(self, arg):
        a, c = self.agent, self.console
        arg = arg.strip()
        if not arg:
            c.line(f"текущий: {a.backend_name} ({a.backend.describe()})")
            c.line("бэкенды: " + ", ".join(sorted(self.cfg.backends)))
            return
        if arg in self.cfg.backends:
            spec = self.cfg.backends[arg]
            try:
                backend = make(spec)
                backend.prepare()
            except BackendError as e:
                c.line(f"[ошибка] {e}")
                return
            _, price = profiles.apply(backend, spec, self.cfg)
            a.set_backend(backend, arg, price)
            self.banner()
        else:
            a.backend.model = arg
            spec = self.cfg.backends.get(a.backend_name)
            if spec is not None:
                a.backend.context = spec.context          # окно прежней модели к новой не относится
                try:
                    a.backend.prepare()
                except BackendError as e:
                    c.line(f"[ошибка] {e}")
                _, a.price = profiles.apply(a.backend, spec, self.cfg)
            c.line(f"[модель: {arg}]")


def build_agent(cfg, name, model_override, console, session):
    spec = cfg.backends[name]
    if model_override:
        spec.model = model_override
    backend = make(spec)
    backend.prepare()
    _, price = profiles.apply(backend, spec, cfg)
    return Agent(backend, console, session, price, name)


def pick_session(args, console):
    """Какая сессия открывается при запуске -> (Session, код ошибки или None)."""
    if args.fork:
        src = Session.named(args.fork[0])
        if not src.exists():
            console.line(f"нет сессии {src.name!r} (список: volya --list)")
            return None, 2
        try:
            return src.fork(args.fork[1] if len(args.fork) > 1 else None), None
        except FileExistsError as e:
            console.line(f"[ошибка] {e}")
            return None, 2
    if args.session:
        return Session.named(args.session), None
    if args.cont:
        last = Session.last()
        if last is None:
            console.line("нет сохранённых сессий")
            return None, 2
        return last, None
    return Session(), None


def print_sessions(console):
    from .commands import _age
    sessions = Session.all()
    if not sessions:
        console.line("сохранённых сессий нет")
    for s in sessions:
        try:
            i = s.info()
        except OSError:
            continue
        console.line(f"{i['name']:<20} {i['messages']:>4} сообщ.  {_age(i['mtime']):<14} {i['model'][:24]:<24} {i['preview']}")


def parse(argv):
    p = argparse.ArgumentParser(prog="volya", description="Volya: минимальный агент без запретов для Windows.")
    p.add_argument("-p", "--prompt", nargs="+", metavar="ЗАДАЧА", help="выполнить одну задачу и выйти")
    p.add_argument("-c", "--continue", dest="cont", action="store_true", help="продолжить последнюю сессию")
    p.add_argument("-s", "--session", metavar="ИМЯ", help="продолжить сессию с этим именем или создать её")
    p.add_argument("--list", action="store_true", help="показать сохранённые сессии и выйти")
    p.add_argument("--fork", nargs="+", metavar="ИМЯ", help="скопировать сессию ИСТОЧНИК [НОВОЕ_ИМЯ] и работать в копии")
    p.add_argument("--undo", action="store_true", help="включить откат хода (/undo): снимок папки перед каждым ходом")
    p.add_argument("--autocompact", type=float, metavar="ДОЛЯ",
                   help="при заполнении окна на эту долю (0.8) просить модель сделать reset")
    p.add_argument("--probe", action="store_true", help="проверить сервер выбранного бэкенда и выйти")
    p.add_argument("-b", "--backend", help="имя бэкенда из config.toml")
    p.add_argument("-m", "--model", help="id модели")
    p.add_argument("-v", "--version", action="version", version=f"volya {__version__}")
    return p.parse_args(argv)


def main(argv=None):
    for stream in (sys.stdout, sys.stdin):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = parse(sys.argv[1:] if argv is None else argv)
    console = Console()
    cfg = config.load()
    name = args.backend or cfg.default
    if name not in cfg.backends:
        console.line(f"нет бэкенда {name!r}; есть: {', '.join(sorted(cfg.backends))}")
        return 2
    try:
        Session.migrate_legacy()
    except OSError:
        pass
    if args.list:
        print_sessions(console)
        return 0
    if args.probe:
        try:
            agent = build_agent(cfg, name, args.model, console, Session())
        except BackendError as e:
            report_backend_error(console, cfg.backends[name], e)
            return 1
        ok = probe.run(agent.backend, console.line)
        console.line("\nдля config.toml:\n" + probe.suggestion(name, agent.backend))
        return 0 if ok else 1
    session, code = pick_session(args, console)
    if code:
        return code
    try:
        agent = build_agent(cfg, name, args.model, console, session)
    except BackendError as e:
        report_backend_error(console, cfg.backends[name], e)
        return 1
    agent.autocompact = cfg.autocompact if args.autocompact is None else args.autocompact
    if args.undo or cfg.undo:
        reason = Shadow.unsuitable(os.getcwd())
        if reason:
            console.line(f"[откат не включён: {reason}]")
        else:
            agent.shadow = Shadow()
        agent.undo_wanted = True
    if session.exists():
        messages, usage, meta = session.load()
        agent.restore(messages, usage)
        console.line(f"[продолжаю {session.name}: {len(messages)} сообщений]")
        commands.warn_other_folder(console, meta)
    app = App(cfg, agent, console)
    app.banner()

    if args.prompt:
        ok = agent.ask(" ".join(args.prompt))
        console.line(agent.meter())
        return 0 if ok else 1

    old_title = get_title()
    try:
        return interact(app)
    finally:
        set_title(old_title)


def interact(app):
    agent, console = app.agent, app.console
    reader = Reader(config.home() / "history", app.complete)
    while True:
        set_title(window_title(os.getcwd()))     # папка могла смениться, запущенная программа - перебить подпись
        console.write("\n")
        try:
            text = read_message(reader)
        except (EOFError, KeyboardInterrupt):
            return 0
        if not text.strip():
            continue
        if commands.is_command(text.strip()):
            try:
                commands.dispatch(app, text.strip())
            except Quit:
                return 0
            continue
        agent.ask(text)
        console.line(agent.meter())


if __name__ == "__main__":
    raise SystemExit(main())
