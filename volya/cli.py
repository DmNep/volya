"""Командная строка и интерактивный режим."""
from __future__ import annotations

import argparse
import os
import sys

from . import __version__, commands, config
from .backends import BackendError, make
from .commands import Quit
from .lineedit import Reader, read_message
from .loop import Agent
from .session import Session
from .ui import Console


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
        self.console.line(f"[{a.backend_name}: {a.backend.describe()}]")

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
            a.set_backend(backend, arg, spec.price)
            self.banner()
        else:
            a.backend.model = arg
            c.line(f"[модель: {arg}]")


def build_agent(cfg, name, model_override, console, session):
    spec = cfg.backends[name]
    if model_override:
        spec.model = model_override
    backend = make(spec)
    backend.prepare()
    return Agent(backend, console, session, spec.price, name)


def parse(argv):
    p = argparse.ArgumentParser(prog="volya", description="Volya: минимальный агент без запретов для Windows.")
    p.add_argument("-p", "--prompt", nargs="+", metavar="ЗАДАЧА", help="выполнить одну задачу и выйти")
    p.add_argument("-c", "--continue", dest="cont", action="store_true", help="продолжить последнюю сессию")
    p.add_argument("-b", "--backend", help="имя бэкенда из config.toml")
    p.add_argument("-m", "--model", help="id модели")
    p.add_argument("--version", action="version", version=f"volya {__version__}")
    return p.parse_args(argv)


def main(argv=None):
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not sys.stdin.isatty():
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    args = parse(sys.argv[1:] if argv is None else argv)
    console = Console()
    cfg = config.load()
    name = args.backend or cfg.default
    if name not in cfg.backends:
        console.line(f"нет бэкенда {name!r}; есть: {', '.join(sorted(cfg.backends))}")
        return 2
    session = Session.last() if args.cont else None
    if args.cont and session is None:
        console.line("нет сохранённых сессий")
        return 2
    try:
        agent = build_agent(cfg, name, args.model, console, session or Session())
    except BackendError as e:
        console.line(f"[ошибка] {e}")
        return 1
    if session:
        messages, usage = session.load()
        agent.restore(messages, usage)
        console.line(f"[продолжаю {session.name}: {len(messages)} сообщений]")
    app = App(cfg, agent, console)
    app.banner()

    if args.prompt:
        ok = agent.ask(" ".join(args.prompt))
        console.line(agent.meter())
        return 0 if ok else 1

    reader = Reader(config.home() / "history", app.complete)
    while True:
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
