"""Командная строка и интерактивный режим."""
from __future__ import annotations

import argparse
import io
import os
import sys
import time
from pathlib import Path

from . import __version__, commands, config, probe, profiles, tools
from .backends import BackendError, make
from .commands import Quit
from .i18n import t
from .lineedit import Reader, offer, read_message, reply_text
from .loop import Agent
from .session import Session
from .shadow import Shadow
from .ui import (DONE_MARK, Console, get_title, mark_done, set_title, unmark_done, window_focused,
                 window_title)


def report_backend_error(console, spec, error, chosen=None):
    """Ошибка подключения. Без ключа Anthropic объясняет, что делать.

    chosen - бэкенд из -b. Если пользователь не настраивал ничего (первый запуск), это не ошибка:
    печатается только подсказка.
    """
    env_name = spec.api_key_env or ("ANTHROPIC_API_KEY" if spec.kind == "anthropic" else "")
    key = spec.api_key or (os.environ.get(env_name, "") if env_name else "")
    no_key = bool(env_name) and not key
    path = config.home() / "config.toml"
    if not no_key or chosen or path.exists():
        console.error(t("error", error=error))
    if no_key:
        console.line(t("hint", path=path).strip())


class App:
    """Всё, что нужно слэш-командам: агент, консоль, конфиг."""

    def __init__(self, cfg, agent, console):
        self.cfg, self.agent, self.console = cfg, agent, console
        self._remember = ""
        self.remember = commands.read_remember()   # заметки /remember: в системный промпт каждого запроса
        self.aliases, warnings = commands.check_aliases(cfg.aliases)
        for w in cfg.warnings + warnings:
            console.line(f"[config] {w}")

    @property
    def remember(self):
        return self._remember

    @remember.setter
    def remember(self, value):
        self._remember = value
        self.agent.remember = value            # системный промпт читает agent.remember (раньше не доходило)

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
        self.console.line(t("banner", version=__version__, backend=a.backend_name, model=a.backend.describe(),
                            session=a.session.name, extra=extra))

    def set_model(self, arg):
        a, c = self.agent, self.console
        arg = arg.strip()
        if not arg:
            c.line(t("model.current", backend=a.backend_name, model=a.backend.describe()))
            c.line(t("model.backends", names=", ".join(usable_backends(self.cfg))))
            return
        if arg in self.cfg.backends:
            spec = self.cfg.backends[arg]
            try:
                backend = make(spec)
                backend.prepare()
            except BackendError as e:
                c.error(t("error", error=e))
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
                    c.error(t("error", error=e))
                _, a.price = profiles.apply(a.backend, spec, self.cfg)
            c.line(t("model.set", model=arg))


def print_about(console):
    """Кто это: эмблема, версия, что умеет, куда идти за доками. Тот же стиль скобок, что у счётчика."""
    console.line(t("about.title", version=__version__))
    console.line(t("about.philosophy"))
    console.line(t("about.tool"))
    console.line(t("about.providers", n=len(config.PROVIDERS)))
    console.line(t("about.docs"))


def print_doctor(cfg, console, name=None):
    """Самопроверка: что запущено, что настроено, отвечает ли сервер. -> код возврата (1 - сервер молчит)."""
    import platform
    import shutil
    import subprocess
    name = name if name in cfg.backends else cfg.default
    spec = cfg.backends[name]
    console.line(t("doctor.head", version=__version__, python=platform.python_version(),
                    platform=f"{platform.system()} {platform.release()}".strip(),
                    encoding=sys.stdout.encoding or "?"))
    console.line(t("doctor.cwd", path=os.getcwd()))
    path = config.home() / "config.toml"
    if path.exists():
        warn = f", {t('doctor.warnings', n=len(cfg.warnings))}" if cfg.warnings else ""
        console.line(t("doctor.config", path=path, warnings=warn))
    else:
        console.line(t("doctor.no_config", path=path))
    for w in cfg.warnings:
        console.line(f"[config] {w}")
    keys = [e for *_, envs in config.PROVIDERS.values() for e in envs if os.environ.get(e)]
    console.line(t("doctor.keys", names=", ".join(keys)) if keys else t("doctor.no_keys"))
    how = ""
    if name == cfg.default:
        how = {"config": t("doctor.how_config"), "key": t("doctor.how_key", env=spec.api_key_env),
               "env": t("doctor.how_env"), "default": t("doctor.how_default")}.get(cfg.default_how, "")
    console.line(t("doctor.backend", name=name, how=how))
    model, env_name = spec.model, spec.api_key_env or ""
    key = spec.api_key or (os.environ.get(env_name, "") if env_name else "")
    backend = None
    if env_name and not key:
        console.line(t("doctor.no_key", env=env_name))
    else:
        try:
            backend = make(spec)
            backend.prepare()
        except BackendError as e:
            console.line(t("doctor.model", model=model or "?", url=spec.base_url or "?"))
            console.line(t("doctor.server_fail", error=e))
            return 1
        model = backend.model or model
        window = f"{backend.context} tok" if getattr(backend, "context", 0) else t("doctor.window_unknown")
        console.line(t("doctor.model", model=model or "?", url=spec.base_url or "?"))
        console.line(t("doctor.server_ok", window=window))
    if backend is None:
        console.line(t("doctor.model", model=model or "?", url=spec.base_url or "?"))
    git = shutil.which("git")
    if not git:
        console.line(t("doctor.no_git"))
    else:
        try:
            done = subprocess.run([git, "--version"], capture_output=True, text=True, timeout=10, check=False)
            version = done.stdout.strip().removeprefix("git version ")
        except (OSError, subprocess.SubprocessError):
            version = ""
        console.line(t("doctor.git", version=version or git))
    from .session import Session
    try:
        count = len(Session.all())
    except OSError:
        count = 0
    console.line(t("doctor.sessions", n=count, path=config.home() / "sessions"))
    return 0


def _short(text, limit=60):
    """Одна строка не длиннее limit символов: подтверждение заметки печатаем в счётчике-строке."""
    line = " ".join(text.split())
    return line if len(line) <= limit else line[: limit - 1] + "…"


NOTE_IDLE = 8.0     # пустое приглашение заметки живёт столько секунд и исчезает само


def make_poll_note(reader, console):
    """Функция для агента: реплика, которую пользователь набрал по ходу работы, либо "".

    Enter в очереди консоли (реплика набрана и отправлена) - гасим текущую строку, читаем
    её тем же редактором, подтверждаем доставку. Пусто и тишина (NOTE_IDLE секунд) или
    пустой Enter - "" без единой строки; начатый текст ждёт Enter сколько угодно. Ctrl+C
    в приглашении прерывает ход целиком (KeyboardInterrupt).
    """
    def poll_note():
        if not (reader.console and reader.console.has_pending_enter()):
            return ""
        console.end()
        try:
            note = read_message(reader, t("note.prompt"), idle=NOTE_IDLE)
        except (EOFError, KeyboardInterrupt):
            raise KeyboardInterrupt from None
        if note is None:
            return ""                         # пусто и тишина: приглашение исчезло, ничего не было
        note = note.strip()
        if not note:
            return ""
        console.line(t("note.sent", text=_short(note)))
        return note

    return poll_note


def usable_backends(cfg):
    """Бэкенды, которыми можно пользоваться: описанные в config.toml и встроенные с ключом."""
    return sorted(n for n, s in cfg.backends.items()
                  if n not in config.PROVIDERS or s.api_key or os.environ.get(s.api_key_env or ""))


def print_providers(console):
    """Встроенные облачные провайдеры: имя, переменная с ключом, адрес, модель по умолчанию."""
    console.line(t("providers.title"))
    for name, (_, url, model, envs) in config.PROVIDERS.items():
        mark = "*" if config.provider_has_key(name) else " "
        console.line(f" {mark} {name:<12} {'/'.join(envs):<22} {url:<58} {model}")
    console.line(t("providers.hint"))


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
            console.line(t("session.none_such", name=src.name, how="volya --list"))
            return None, 2
        try:
            return src.fork(args.fork[1] if len(args.fork) > 1 else None), None
        except FileExistsError as e:
            console.error(t("error", error=e))
            return None, 2
    if args.session:
        return Session.named(args.session), None
    if args.cont:
        last = Session.last()
        if last is None:
            console.line(t("session.no_saved"))
            return None, 2
        return last, None
    return Session(), None


def print_sessions(console):
    from .commands import _age
    sessions = Session.all()
    if not sessions:
        console.line(t("session.no_saved"))
    for s in sessions:
        try:
            i = s.info()
        except OSError:
            continue
        console.line(f"{i['name']:<20} {t('session.row_count', n=i['messages'])}  {_age(i['mtime']):<14} {i['model'][:24]:<24} {i['preview']}")


def parse(argv):
    import platform
    plat = "Windows" if os.name == "nt" else (platform.system().lower() or "linux")
    p = argparse.ArgumentParser(prog="volya", description=t("cli.description", platform=plat),
                                epilog=t("cli.docs"))
    p.add_argument("-p", "--prompt", nargs="+", metavar=t("cli.task"), help=t("cli.prompt"))
    p.add_argument("--queue", metavar=t("cli.tasks_file"),
                   help=t("cli.queue", example="tasks.txt, @file.txt"))
    p.add_argument("-q", "--quiet", action="store_true", help=t("cli.quiet"))
    p.add_argument("-c", "--continue", dest="cont", action="store_true", help=t("cli.continue"))
    p.add_argument("-s", "--session", metavar=t("cli.name"), help=t("cli.session"))
    p.add_argument("-n", "--no-cwd", dest="nocwd", action="store_true", help=t("cli.nocwd"))
    p.add_argument("--list", action="store_true", help=t("cli.list"))
    p.add_argument("--fork", nargs="+", metavar=t("cli.name"), help=t("cli.fork"))
    p.add_argument("--undo", action="store_true", help=t("cli.undo"))
    p.add_argument("--autocompact", type=float, metavar=t("cli.share"),
                   help=t("cli.autocompact"))
    p.add_argument("--trace-thinking", dest="trace_thinking", action="store_true",
                   help=t("cli.trace_thinking"))
    p.add_argument("--max-steps", dest="max_steps", type=int, metavar="N",
                   help=t("cli.max_steps"))
    p.add_argument("--no-subagents", dest="no_subagents", action="store_true",
                   help=t("cli.no_subagents"))
    p.add_argument("--inbox", metavar="MAILBOX", help=t("cli.inbox"))
    p.add_argument("--probe", action="store_true", help=t("cli.probe"))
    p.add_argument("--providers", action="store_true", help=t("cli.providers"))
    p.add_argument("--about", action="store_true", help=t("cli.about"))
    p.add_argument("--doctor", action="store_true", help=t("cli.doctor"))
    p.add_argument("--sound", dest="sound", action="store_true", help=t("cli.sound"))
    p.add_argument("-b", "--backend", help=t("cli.backend"))
    p.add_argument("-m", "--model", help=t("cli.model"))
    p.add_argument("-v", "--version", action="version", version=f"volya {__version__}")
    return p.parse_args(argv)


def main(argv=None):
    for stream in (sys.stdout, sys.stdin):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="replace")
    cfg = config.load()          # раньше разбора аргументов: язык --help берётся из конфига
    args = parse(sys.argv[1:] if argv is None else argv)
    if not (args.quiet and (args.prompt or args.queue)):
        return run(cfg, args, Console(), {})
    sink, kept = io.StringIO(), {}
    code = run(cfg, args, Console(sink), kept)
    # тихий режим: в stdout только ответ; при сбое - то, что накопилось (ошибка)
    print(final_answer(kept.get("agent")) if code == 0 else sink.getvalue().strip())
    return code


def final_answer(agent):
    """Текст последнего ответа модели без вызовов инструментов."""
    for m in reversed(agent.messages if agent else []):
        if m["role"] == "assistant":
            blocks = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}]
            return "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
    return ""


def read_tasks(path, console):
    """Очередь: файл, по строке на задачу (# - комментарий); @путь.txt - весь файл как одна задача."""
    if path.startswith("@"):
        src = path[1:]
        try:
            text = Path(src).read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            console.error(t("queue.no_file", path=src))
            return None
        return [text] if text else []
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        console.error(t("queue.no_file", path=path))
        return None
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]


def run(cfg, args, console, kept):
    """Обычный запуск: один запрос (-p) или интерактив. Очередь (--queue) обрабатывается внутри."""
    if args.providers:
        print_providers(console)
        return 0
    if args.about:
        print_about(console)
        return 0
    if args.doctor:
        return print_doctor(cfg, console)
    if args.queue:
        return run_queue(cfg, args, console, kept)
    return run_single(cfg, args, console, kept)


def run_queue(cfg, args, console, kept):
    """Задачи из файла подряд, в одной сессии: каждая следующая видит контекст предыдущих."""
    tasks = read_tasks(args.queue, console)
    if tasks is None:
        return 2
    if not tasks:
        console.line(t("queue.empty"))
        return 2
    console.line(t("queue.start", n=len(tasks)))
    code = 0
    for i, task in enumerate(tasks, 1):
        console.line(t("queue.item", i=i, n=len(tasks), text=task[:80]))
        args.task_text = task                 # текст как в файле: split() съел бы пробелы и переводы строк
        rc = run_single(cfg, args, console, kept)
        if rc:
            code = rc
            break
    console.line(t("queue.done", code=code))
    return code


def run_single(cfg, args, console, kept):
    name = args.backend or cfg.default
    if name not in cfg.backends:
        console.error(t("cli.no_backend", name=name, names=', '.join(usable_backends(cfg))))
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
            report_backend_error(console, cfg.backends[name], e, args.backend)
            return 1
        ok = probe.run(agent.backend, console.line)
        console.line(t("cli.for_config") + probe.suggestion(name, agent.backend))
        return 0 if ok else 1
    session, code = pick_session(args, console)
    if code:
        return code
    fresh = not session.exists()
    agent = None
    try:
        if session.auto and fresh:
            session.claim()
        try:
            agent = build_agent(cfg, name, args.model, console, session)
        except BackendError as e:
            report_backend_error(console, cfg.backends[name], e, args.backend)
            return 1
        kept["agent"] = agent
        agent.autocompact = cfg.autocompact if args.autocompact is None else args.autocompact
        agent.show_speed = cfg.speed
        agent.trace_thinking = cfg.trace_thinking or args.trace_thinking
        if args.no_subagents:
            agent.tools = [x for x in tools.TOOLS if x["name"] != "subagent"]
        if getattr(args, "inbox", None):
            agent.inbox = args.inbox            # субагент: сюда родитель пишет, отсюда читаем (--inbox)
        if args.max_steps is not None:
            agent.max_steps = args.max_steps
        elif cfg.max_steps:
            agent.max_steps = cfg.max_steps
        if args.undo or cfg.undo:
            reason = Shadow.unsuitable(os.getcwd())
            if reason:
                console.line(t("cli.undo_off", reason=reason))
            else:
                agent.shadow = Shadow()
            agent.undo_wanted = True
        if not fresh:
            messages, usage, meta = session.load()
            agent.restore(messages, usage)
            console.line(t("cli.resume", name=session.name, n=len(messages)))
            _cwd = "" if args.nocwd else meta.get("cwd", "")
            if _cwd and os.path.isdir(_cwd):
                os.chdir(_cwd)
                agent.follow_cwd()
                console.line(t("cwd.returned", then=_cwd))
            elif _cwd:
                commands.warn_other_folder(console, meta)
        app = App(cfg, agent, console)
        app.sound = cfg.sound or args.sound
        app.banner()

        if args.prompt or getattr(args, "task_text", None):
            task = getattr(args, "task_text", None)
            if task is None:
                task = sys.stdin.read().lstrip("﻿") if args.prompt == ["-"] else " ".join(args.prompt)
            if not task.strip():
                console.line(t("cli.empty_task"))
                return 2
            ok = agent.ask(task)
            console.line(agent.meter())
            if app.sound:
                from . import _sound
                _sound.play() if ok else _sound.error()
            if not args.quiet and not args.queue:      # в -q в stdout только ответ; в очереди не ждём фокус
                mark_done(window_title(os.getcwd()))   # разовый запуск: квадратик до активации окна
                await_focus()
            return 0 if ok else 1

        old_title = get_title()
        try:
            return interact(app)
        finally:
            set_title(old_title)
    finally:
        (agent.session if agent is not None else session).release()


_focus_watcher = None


def await_focus():
    """Фоновый поток: ждём клика по окну Воли и снимаем квадратик готовности.
    Поток daemon: ввод в интерактиве не блокируется, при выходе процесс не держим."""
    global _focus_watcher
    if os.name != "nt":
        return
    import threading

    if _focus_watcher and _focus_watcher.is_alive():
        return                                # маркер уже висит, ждём один раз

    def watch():
        was_focused = window_focused()              # смотреть на окно уже во время ответа -
        while True:                                 # маркер всё равно должен быть виден
            time.sleep(0.25)
            title = get_title()
            if not title.endswith(DONE_MARK):
                return                              # квадратик снят (началась новая задача) - ждать нечего
            focused = window_focused()
            if focused and not was_focused:
                unmark_done(title)                  # сняли: пользователь вернулся и посмотрел
                return
            was_focused = focused

    _focus_watcher = threading.Thread(target=watch, daemon=True)
    _focus_watcher.start()


def interact(app):
    agent, console = app.agent, app.console
    reader = Reader(config.home() / "history", app.complete)

    agent.poll_note = make_poll_note(reader, console)
    agent.has_enter = reader.console.has_pending_enter if reader.console else None   # Enter останавливает работу
    while True:
        title = window_title(os.getcwd())        # папка могла смениться, запущенная программа - перебить подпись
        if not get_title().endswith(DONE_MARK):  # квадратик "готово" не стирать: он живёт до следующей задачи
            set_title(title)
        console.write("\n")
        try:
            text = read_message(reader, ghost=offer(reply_text(agent.messages)))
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
        if app.sound:
            from . import _sound
            _sound.play()
        mark_done(window_title(os.getcwd()))     # сигнал "готово": пи-лик + квадратик в шапке
        await_focus()


if __name__ == "__main__":
    raise SystemExit(main())
