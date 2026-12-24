"""Слэш-команды. Строка, начинающаяся с /, обрабатывается здесь, а не уходит в модель.

Имя разрешается так: алиас из config.toml -> встроенный алиас -> точное имя -> однозначный префикс.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from . import __version__, config, skills
from .i18n import t

REGISTRY = {}       # имя -> (функция, краткое описание)
BUILTIN_ALIASES = {"exit": "quit", "q": "quit", "h": "help", "?": "help", "co": "compact"}
NAME_RE = re.compile(r"^[\w?-]+$")


class Quit(Exception):
    """Команда просит завершить программу."""


def command(name):
    def deco(fn):
        REGISTRY[name] = (fn, "cmd." + name)      # описание переводится при показе
        return fn
    return deco


def check_aliases(aliases):
    """Оставляет рабочие алиасы из конфига, для остальных возвращает предупреждения."""
    good, warnings = {}, []
    for key, value in aliases.items():
        target = value.split(None, 1)[0] if value.split() else ""
        if not NAME_RE.match(key):
            warnings.append(t("alias.bad_name", key=key))
        elif key in REGISTRY:
            warnings.append(t("alias.shadows", key=key))
        elif target not in REGISTRY:
            warnings.append(t("alias.no_target", key=key, value=value, target=target))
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
        return "", "", t("cmd.ambiguous", word=word, names=", ".join("/" + n for n in found))
    return "", "", t("cmd.unknown", word=word)


def custom(cwd):
    """Свои команды: markdown-файлы из ~/.volya/commands/ и .volya/commands/ рабочей папки (проект побеждает)."""
    found = skills._scan(config.home() / "commands", False)
    found.update(skills._scan(Path(cwd) / ".volya" / "commands", True))
    return found


def expand(path, args):
    """Текст своей команды без шапки; аргументы - на место $ARGUMENTS, без него - в конец."""
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    text = re.sub(r"\A---\s*\n.*?\n---\s*(?:\n|\Z)", "", text, flags=re.S).strip()
    if "$ARGUMENTS" in text:
        return text.replace("$ARGUMENTS", args)
    return f"{text}\n\n{args}" if args else text


def candidates(prefix, aliases):
    """Имена для Tab-дополнения."""
    names = set(REGISTRY) | set(BUILTIN_ALIASES) | set(aliases) | set(custom(os.getcwd()))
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
    key = word.lower()
    # своя команда - только по полному имени: опечатка не должна отправить задачу модели
    if key not in app.aliases and key not in BUILTIN_ALIASES and key not in REGISTRY:
        own = custom(os.getcwd()).get(key)
        if own is not None:
            _run_custom(app, own.path, rest.strip())
            return
    name, extra, error = resolve(word, app.aliases)
    if error:
        app.console.line(error)
        return
    args = (extra + " " + rest).strip() if extra else rest.strip()
    REGISTRY[name][0](app, args)


def _run_custom(app, path, args):
    try:
        text = expand(path, args)
    except OSError as e:
        app.console.error(t("error", error=e))
        return
    if text:
        app.agent.ask(text)
        app.console.line(app.agent.meter())


# --- команды ------------------------------------------------------------

@command("quit")
def _quit(app, args):
    raise Quit


@command("help")
def _help(app, args):
    c = app.console
    for name in sorted(REGISTRY):
        c.line(f"  /{name:<8} {t(REGISTRY[name][1])}")
    shown = {**{k: v for k, v in BUILTIN_ALIASES.items()}, **app.aliases}
    if shown:
        c.line(t("help.aliases", names=", ".join(f"/{k} = /{v}" for k, v in sorted(shown.items()))))
    own = {k: v for k, v in custom(os.getcwd()).items() if k not in REGISTRY and k not in BUILTIN_ALIASES}
    if own:
        c.line(t("help.custom"))
        for key in sorted(own):
            c.line(f"  /{own[key].name:<8} {own[key].description[:70]}")
    c.line(t("help.keys"))


@command("redact")
def _redact_cmd(app, args):
    from . import ui
    a = args.strip().lower()
    if a in ("on", "yes", "1", "вкл"):
        ui.redact_enabled(True)
    elif a in ("off", "no", "0", "выкл"):
        ui.redact_enabled(False)
    elif a:
        app.console.line(t("cmd.redact.usage"))
        return
    state = t("cmd.redact.on") if ui.redact_enabled() else t("cmd.redact.off")
    app.console.line(state)


@command("version")
def _version(app, args):
    app.console.line(f"volya {__version__}")

@command("about")
def _about(app, args):
    from .cli import print_about
    print_about(app.console)

@command("doctor")
def _doctor(app, args):
    from .cli import print_doctor
    print_doctor(app.cfg, app.console, app.agent.backend_name)


@command("model")
def _model(app, args):
    app.set_model(args)


@command("effort")
def _effort(app, args):
    be = app.agent.backend
    if args:
        be.effort = "" if args.lower() == "default" else args
        # то же поле из extra перекрыло бы выбор команды
        if be.kind == "openai":
            be.extra = {k: v for k, v in be.extra.items() if k != "reasoning_effort"}
        elif "output_config" in be.extra:
            rest = {k: v for k, v in be.extra["output_config"].items() if k != "effort"}
            be.extra = {k: v for k, v in be.extra.items() if k != "output_config"}
            if rest:
                be.extra["output_config"] = rest
    sent = be.effort or (be.extra.get("reasoning_effort") if be.kind == "openai"
                         else be.extra.get("output_config", {}).get("effort"))
    key = "effort.set" if args else "effort.current"      # только что заданное сервер ещё не видел
    app.console.line(t(key, level=sent) if sent else t("effort.none"))


@command("meter")
def _meter(app, args):
    a = app.agent
    r = a.last_reply
    speed = "" if a.show_speed and a.rates() else (
        t("meter.speed", tps=r.tokens_out / r.latency_s) if r and r.latency_s else "")
    app.console.line(a.meter().strip() + "\n" + t("meter.history", n=len(a.messages), session=a.session.name, speed=speed))


@command("clear")
def _clear(app, args):
    app.agent.clear()
    app.console.line(t("clear.done"))


@command("cwd")
def _cwd(app, args):
    c = app.console
    target = args.strip().strip('"').strip() if args else ""
    if target:
        target = os.path.expandvars(os.path.expanduser(target))
        if not os.path.exists(target):
            try:                                   # папки нет - создать: /cwd в новую папку обычное дело
                os.makedirs(target, exist_ok=True)
            except OSError as e:
                c.error(t("cwd.failed", path=target, error=getattr(e, "strerror", "") or e))
                return
            c.line(t("cwd.created", path=os.path.abspath(target)))
        elif not os.path.isdir(target):
            c.error(t("cwd.not_a_dir", path=target))
            return
        try:
            os.chdir(target)
        except OSError as e:
            c.error(t("cwd.failed", path=target, error=getattr(e, "strerror", "") or e))
            return
    c.line(os.getcwd())
    if target:
        app.agent.follow_cwd()


def warn_other_folder(console, meta):
    if meta.get("cwd"):
        console.line(t("cwd.other", then=meta["cwd"]))


def enter_session_folder(app, meta):
    """Если сессия работала в существующей папке - перейти в неё."""
    cwd = meta.get("cwd", "")
    if cwd and os.path.isdir(cwd):
        os.chdir(cwd)
        app.agent.follow_cwd()
        app.console.line(t("cwd.returned", then=cwd))
        return True
    return False


# --- сессии, откат, контекст, навыки ------------------------------------

def _age(mtime):
    import time
    d = max(0, int(time.time() - mtime))
    for size, unit in ((86400, "days"), (3600, "hours"), (60, "minutes")):
        if d >= size:
            return t(f"age.{unit}", n=d // size)
    return t("age.now")


@command("session")
def _session(app, args):
    from .session import Session
    c, a = app.console, app.agent
    sessions = Session.all()
    stay = False
    if args.split()[-1:] in (["-n"], ["--no-cwd"]):
        stay = True
        args = args.rsplit(None, 1)[0]
    if not args:
        if not sessions:
            c.line(t("session.no_saved"))
        for i, s in enumerate(sessions[:15], 1):
            try:
                info = s.info()
            except OSError:
                continue
            mark = "*" if s.name == a.session.name else " "
            c.line(f" {mark}{i:>2}. {info['name']:<20} {t('session.row_count', n=info['messages'])}  {_age(info['mtime']):<14} "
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
        c.line(t("session.none_such", name=args, how="/session"))
        return
    meta = a.open_session(target)
    c.line(t("session.opened", name=target.name, n=len(a.messages)))
    if stay:
        return
    if not enter_session_folder(app, meta):
        warn_other_folder(c, meta)


@command("new")
def _new(app, args):
    try:
        app.agent.new_session(args or None)
    except FileExistsError as e:
        app.console.error(t("error", error=e))
        return
    app.console.line(t("session.new", name=app.agent.session.name))


@command("rename")
def _rename(app, args):
    from .shadow import ShadowError
    if not args.strip():
        app.console.line(t("session.current", name=app.agent.session.name))
        return
    try:
        old, new = app.agent.rename_session(args.strip())
    except (FileExistsError, OSError, ValueError, ShadowError) as e:
        app.console.error(t("error", error=e))
        return
    if old == new:
        app.console.line(t("session.current", name=new))
        return
    app.console.line(t("session.renamed", old=old, name=new))
    app.banner()


@command("fork")
def _fork(app, args):
    try:
        child = app.agent.fork_session(args or None)
    except FileExistsError as e:
        app.console.error(t("error", error=e))
        return
    app.console.line(t("session.forked", name=child.name, n=len(app.agent.messages)))


def clipboard_image(png_bytes, tries=5):
    """PNG-байты картинки из буфера обмена (CF_DIB) или None.

    Win32 отдаёт CF_DIB: 40-байтовый заголовок BITMAPINFOHEADER, потом RGB снизу вверх,
    строки выровнены по 4 байта. Разворачиваем вверх, отрезаем выравнивание, меняем BGR на RGB.
    """
    import ctypes
    import time
    u = ctypes.windll.user32
    u.GetClipboardData.restype = ctypes.c_void_p
    u.GetClipboardData.argtypes = [ctypes.c_uint]
    opened = False
    for attempt in range(max(1, tries)):
        if u.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.05 * (attempt + 1))
    if not opened:
        return None
    try:
        h = u.GetClipboardData(8)                     # CF_DIB
        if not h:
            return None
        hdr = ctypes.string_at(h, 40)
        w, hgt = ctypes.c_int.from_buffer_copy(hdr, 4), ctypes.c_int.from_buffer_copy(hdr, 8)
        if w.value <= 0 or w.value > 100_000 or hgt.value == 0 or abs(hgt.value) > 100_000:
            return None
        top_down = hgt.value < 0
        height = abs(hgt.value)
        stride = (w.value * 3 + 3) // 4 * 4
        raw = ctypes.string_at(h, 40 + stride * height)
        if len(raw) < 40 + stride * height:
            return None
        body = raw[40:]
        rows = []
        for y in range(height):
            line = body[y * stride:y * stride + w.value * 3]
            rows.append(line if top_down else bytes(reversed(line)))
        if not top_down:
            rows.reverse()                            # CF_DIB хранит строки снизу вверх
        bgr = b"".join(rows)
        rgb = bytes(v for px in range(w.value * height) for v in (bgr[px * 3 + 2], bgr[px * 3 + 1], bgr[px * 3]))
        return png_bytes(rgb, w.value, height, w.value * 3)
    except Exception:
        return None
    finally:
        u.CloseClipboard()


def copy_clipboard(text, tries=5):
    """Положить текст в буфер обмена. Windows: ctypes, без зависимостей. Иначе - False (не вышло).

    Буфер бывает занят другим процессом (или самим тестом): OpenClipboard тогда отдаёт False,
    поэтому несколько коротких попыток, а не одна.
    """
    if os.name != "nt":
        return False
    try:
        import ctypes
        import time
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        for fn in (k.GlobalAlloc, k.GlobalLock, k.GlobalUnlock):
            fn.restype = ctypes.c_void_p
        k.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        k.GlobalLock.argtypes = [ctypes.c_void_p]
        k.GlobalUnlock.argtypes = [ctypes.c_void_p]
        opened = False
        for attempt in range(max(1, tries)):
            if u.OpenClipboard(None):
                opened = True
                break
            time.sleep(0.05 * (attempt + 1))
        if not opened:
            return False
        try:
            u.EmptyClipboard()
            data = text.encode("utf-16-le") + b"\0\0"
            h = k.GlobalAlloc(0x0042, len(data))         # GMEM_MOVEABLE
            if not h:
                return False
            ptr = k.GlobalLock(h)
            ctypes.memmove(ptr, data, len(data))
            k.GlobalUnlock(h)
            u.SetClipboardData.restype = ctypes.c_void_p
            u.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
            return bool(u.SetClipboardData(13, h))      # CF_UNICODETEXT
        finally:
            u.CloseClipboard()
    except Exception:
        return False


@command("copy")
def _copy(app, args):
    text = app.agent.last_answer()
    if not text.strip():
        app.console.line(t("copy.nothing"))
        return
    if copy_clipboard(text):
        app.console.line(t("copy.done", n=len(text)))
    else:
        app.console.error(t("copy.failed"))


@command("paste")
def _paste(app, args):
    """Картинка из буфера обмена: файл сохраняется, путь уходит со следующим сообщением (vision)."""
    import time
    from .images import png_bytes
    img = clipboard_image(png_bytes) if os.name == "nt" else None
    if not img:
        app.console.error(t("paste.no_image"))
        return
    path = str(config.home() / ("clipboard-%d.png" % int(time.time())))
    with open(path, "wb") as f:
        f.write(img)
    app.agent.pending_image = path
    app.console.line(t("paste.saved", path=path))


@command("undo")
def _undo(app, args):
    from .shadow import ShadowError
    try:
        text, created, changed = app.agent.undo_turn()
    except ShadowError as e:
        app.console.error(t("error", error=e))
        return
    app.console.line(t("undo.done", created=created, changed=changed))
    if text:
        app.console.line(t("undo.request", text=" ".join(text.split())[:200]))


REMEMBER_NAME = "remember.md"
REMEMBER_MAX = 8000


def remember_paths():
    """Глобальные заметки (~/.volya/) и проектные (.volya/) в рабочей папке."""
    g = config.home() / REMEMBER_NAME
    return g, Path(os.getcwd()) / ".volya" / REMEMBER_NAME


def read_lines(path):
    """Строки файла заметок без пустых; [] если файла нет."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [ln.strip() for ln in text.splitlines() if ln.strip()]


def read_remember():
    """Всё, что помнит пользователь: глобальное + проектное, без дублей."""
    seen, out = set(), []
    for path in remember_paths():
        for line in read_lines(path):
            if line not in seen:
                seen.add(line)
                out.append(line)
    return "\n".join(out)


@command("remember")
def _remember(app, args):
    """Память между сессиями: /remember [текст] - добавить; /remember - показать всё;
    /remember g|p - показать глобальные/проектные; -/-off[/g][/p] - убрать."""
    g, p = remember_paths()
    arg = args.strip()
    c = app.console
    low = arg.lower()
    which = ""
    if low in ("-", "off", "выключить", "удалить"):
        which = "all"
    elif low.lstrip("-") in ("g", "p") and low != "-":
        which = low.lstrip("-")
    if which == "all":
        for path in (p, g):
            try:
                path.unlink()
            except OSError:
                pass
        app.remember = ""
        c.line(t("remember.cleared"))
        return
    if which == "g":
        try:
            g.unlink()
        except OSError:
            pass
        app.remember = read_remember()
        c.line(t("remember.cleared"))
        return
    if which == "p":
        try:
            p.unlink()
        except OSError:
            pass
        app.remember = read_remember()
        c.line(t("remember.cleared"))
        return
    if not arg:
        gl, pr = read_lines(g), read_lines(p)
        shown = set()
        c.line(t("remember.global_head", n=len(gl)))
        for line in gl:
            c.line("  " + line)
            shown.add(line)
        c.line(t("remember.project_head", n=len(pr)))
        for line in pr:
            if line not in shown:
                c.line("  " + line)
        c.line(t("remember.hint"))
        return
    target = p if arg.startswith(("@p ", "@п ")) else g
    if arg.startswith(("@p ", "@п ")):
        arg = arg.split(" ", 1)[1].strip()
    if arg in read_remember().splitlines():     # уже есть где-то: в этом файле или в другом
        c.line(t("remember.duplicate"))
        return
    old = read_lines(target)
    old.append(arg)
    if len("\n".join(old)) > REMEMBER_MAX:
        c.line(t("remember.too_long", n=REMEMBER_MAX))
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(old) + "\n", encoding="utf-8")
    app.remember = read_remember()
    c.line(t("remember.saved", path=str(target), n=len(arg)))
    c.line(t("remember.hint"))


@command("sound")
def _sound_cmd(app, args):
    arg = args.strip().lower()
    if arg in ("on", "1", "включить"):
        app.sound = True
        msg = t("sound.on")
    elif arg in ("off", "0", "выключить"):
        app.sound = False
        msg = t("sound.off")
    else:
        app.sound = not app.sound
        msg = t("sound.on") if app.sound else t("sound.off")
    app.console.line(msg)
    if app.sound:
        from . import _sound
        _sound.play()


@command("compact")
def _compact(app, args):
    from .compact import COMPACT_PROMPT
    before = len(app.agent.messages)
    app.agent.ask(COMPACT_PROMPT)
    app.console.line(app.agent.meter())
    if len(app.agent.messages) >= before + 2 and not any(
            b.get("type") == "tool_use" and b.get("name") == "reset"
            for m in app.agent.messages[before:] if m["role"] == "assistant" and isinstance(m["content"], list)
            for b in m["content"]):
        app.console.line(t("compact.not_called"))


@command("trace")
def _trace(app, args):
    from . import trace
    a = app.agent
    app.console.line(t("trace.trace", path=trace.path_for(a.session.name)))
    app.console.line(t("trace.session", path=a.session.path))


@command("probe")
def _probe(app, args):
    from . import probe
    probe.run(app.agent.backend, app.console.line)


@command("skills")
def _skills(app, args):
    from . import skills
    found = skills.find(os.getcwd())
    if not found:
        app.console.line(t("skills.none"))
    for s in found:
        app.console.line(f"  {s.name:<18} {s.description[:70]}  [{t('skills.project' if s.project else 'skills.global')}] {s.path}")
