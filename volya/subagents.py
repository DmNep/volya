"""Субагенты: отдельный volya в фоне с своей сессией. Реестр живых в ~/.volya/subagents/alive.json."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
from pathlib import Path
import time

from .i18n import t
from .trace import write as trace_write
from . import config
from .session import Session

if os.name == "nt":
    import ctypes
    from ctypes import wintypes as w

MAX_LIVE = 3            # сколько субагентов живо одновременно
MAX_TASK = 16000        # предел длины задачи, символов
TASK_FILE_MAX = 65536   # файл задачи больше - отказ
TAIL_LINES = 30         # строк хвоста лога в wait
MAX_MSG = 4000          # предел длины одного сообщения, символов

HELP = """\
subagent - run another volya as a background worker with its own session.

Actions:
  start  task="<task>" [cwd=<folder>] [backend=<name>] [name=<session name>]
         Start the task in the background. Returns [id=.. pid=.. log=.. ..] at once.
         The subagent gets only the task text and the VOLYA.md of its folder;
         it has no subagent tool of its own.
  send   id=<n>  text="<message>"   Send a message to a running subagent's inbox;
                                 the subagent sees it on its next wait/list output.
  wait   id=<n>         Wait for one subagent: progress of a running one, or the final
                        answer plus usage of a finished one.
  list                 Table of live subagents: id, state, running time, task.
  help                 This guide.

Notes:
- A subagent knows only what the task says. Give paths, the goal and what counts as done.
- Ask for a short final answer: everything else stays in the session and trace files.
- Files are shared: give tasks that do not overlap, or separate folders.
- At most {max_live} subagents at once; the task is at most {max_task} characters.
- A long task goes into a file; then task="Read <path> and do what it says."
- wait on a running subagent shows its progress, not the answer; wait again later.
- send lets the parent steer a running subagent; messages are read once and gone.
- The final answer of a finished subagent: the last reply of its session.
- The full log of the run: the log path given at start (tail it).
- A subagent started for you cannot start subagents of its own.
""".replace("{max_live}", str(MAX_LIVE)).replace("{max_task}", str(MAX_TASK))


def _dir():
    d = config.home() / "subagents"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _reg_path():
    return _dir() / "alive.json"


def _load():
    reg = _read()
    dirty = False
    for e in list(reg.values()):
        if isinstance(e, dict) and e.get("pid") and not _alive(e["pid"]):
            reg.pop(e["id"], None)
            fin = reg.get("finished", [])[-100:] + [e]
            reg["finished"] = fin
            dirty = True
    if dirty:
        _save(reg)
    return reg


def _read():
    try:
        data = json.loads(_reg_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(reg):
    tmp = _reg_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, _reg_path())


def _next_id(reg):
    n = 1
    while str(n) in reg:
        n += 1
    return str(n)


# --- жив ли процесс, код выхода ---------------------------------------------

if os.name == "nt":
    def _alive(pid):
        """Жив ли процесс по pid (для тестов и wait)."""
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = w.HANDLE
        k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        k.GetExitCodeProcess.argtypes = [w.DWORD, ctypes.POINTER(w.DWORD)]
        k.CloseHandle.argtypes = [w.HANDLE]
        h = k.OpenProcess(0x1000, False, int(pid))     # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = w.DWORD()
        k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return code.value == 259                       # STILL_ACTIVE
else:
    def _alive(pid):
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True


def _age(seconds):
    d = max(0, int(seconds))
    if d >= 60:
        return f"{d // 60}m{d % 60:02d}s"
    return f"{d}s"


def _tail(path, lines=TAIL_LINES):
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace").rstrip("\r\n")
    except OSError:
        return ""
    rows = text.splitlines()[-lines:]
    return "\n".join(rows)


def _final_answer(session_name):
    """Последний ответ модели субагента из его журнала. "" если сессии нет."""
    try:
        messages, _, _ = Session.named(session_name).load()
    except OSError:
        return ""
    for m in reversed(messages):
        if m.get("role") != "assistant":
            continue
        blocks = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}]
        text = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
        if text:
            return text
    return ""


def _session_usage(session_name):
    try:
        _, usage, _ = Session.named(session_name).load()
    except OSError:
        return None
    return usage or None


def _inbox_path(entry):
    return _dir() / f"{entry.get('session', '?')}.inbox"


def _send(entry, text):
    """Дописать сообщение в inbox субагента (по одному на строку). -> None."""
    path = _inbox_path(entry)
    with open(path, "a", encoding="utf-8") as f:
        f.write(text + "\n")


def _drain_inbox(entry):
    """Прочитать inbox целиком и удалить: список строк (пусто - файлов нет)."""
    path = _inbox_path(entry)
    try:
        rows = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    try:
        path.unlink()
    except OSError:
        pass
    return [r for r in rows if r.strip()]


def _quote(command):
    if os.name == "nt":
        # powershell -Command съедает парные кавычки; в пути python.exe пробелов нет
        if " " not in command:
            return command
        return chr(34) + command.replace(chr(34), chr(92) + chr(34)) + chr(34)
    return shlex.quote(command)


def _volya_command():
    """Команда перезапуска этой же Воли (тесты подменяют)."""
    import sys
    return _quote(sys.executable or "python") + " " + _quote("-m volya")


def _spawn(task, cwd, backend, session_name):
    """Запуск volya отдельным процессом. -> (popen, log_path)."""
    log = _dir() / f"{session_name}.log"
    import sys
    cmd = [sys.executable or "python", "-m", "volya", "-s", session_name,
           "--no-subagents", "-q", "-p", task]
    if backend:
        cmd[5:5] = ["-b", backend]
    with open(log, "wb") as f:
        if os.name == "nt":
            p = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, cwd=cwd,
                                 creationflags=0x08000000)  # CREATE_NO_WINDOW
        else:
            p = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, cwd=cwd,
                                 start_new_session=True)
    return p, log


# --- действия -----------------------------------------------------------------

def start(args, cwd=None):
    """Новый субагент. Текст для модели."""
    task = args.get("task")
    if not isinstance(task, str) or not task.strip():
        return t("subagent.need_task")
    task = task.strip()
    if len(task) > MAX_TASK:
        return t("subagent.task_too_long", n=MAX_TASK)
    name = str(args.get("name") or "").strip()
    reg = _load()
    live = [e for e in reg.values() if isinstance(e, dict) and e.get("pid")]
    if len(live) >= MAX_LIVE:
        return t("subagent.limit", n=MAX_LIVE)
    if name and any(e.get("session") == name for e in reg.values() if isinstance(e, dict)):
        return t("subagent.name_taken", name=name)
    work = args.get("cwd") or cwd
    if work and not os.path.isdir(str(work)):
        return t("subagent.no_cwd", path=str(work))
    session = Session.named(name) if name else Session()
    session.claim()
    popen, log = _spawn(task, str(work) if work else None, args.get("backend"), session.name)
    sid = _next_id(reg)
    reg[sid] = {"id": sid, "pid": popen.pid, "session": session.name,
                "log": str(log), "started": time.time(), "task": task[:2000]}
    _save(reg)
    return t("subagent.started", sid=sid, pid=popen.pid, log=log)


def send(args):
    """Сообщение в inbox живого субагента. Текст для модели."""
    sid = str(args.get("id") or "").strip()
    text = args.get("text")
    if not isinstance(text, str) or not text.strip():
        return t("subagent.need_text")
    text = text.strip()
    if len(text) > MAX_MSG:
        return t("subagent.text_too_long", n=MAX_MSG)
    reg = _load()
    entry = reg.get(sid) or next((e for e in reg.values() if isinstance(e, dict) and e.get("session") == sid), None)
    if entry is None:
        return t("subagent.no_such", id=sid or "?")
    if not (entry.get("pid") and _alive(entry["pid"])):
        return t("subagent.no_such", id=sid)      # мёртвым писать некуда
    _send(entry, text)
    return t("subagent.sent", sid=entry.get("id") or sid)


def wait(args):
    """Ход одного субагента: прогресс живого или финальный ответ завершившегося."""
    sid = str(args.get("id") or "").strip()
    reg = _load()
    entry = reg.get(sid) or next((e for e in reg.values() if isinstance(e, dict) and e.get("session") == sid), None)
    if entry is None:
        entry = next((e for e in reg.get("finished", []) if e.get("session") == sid
                      or str(e.get("id")) == sid), None)
    if entry is None:
        return t("subagent.no_such", id=sid or "?")
    sid = entry.get("id") or sid
    started = entry.get("started") or 0
    msgs = _drain_inbox(entry)
    mail = t("subagent.inbox", msgs="\n".join(t("subagent.mail_from", text=m) for m in msgs)) if msgs else ""
    if entry.get("pid") and _alive(entry["pid"]):
        return mail + t("subagent.running", sid=sid, age=_age(time.time() - started),
                        tail=_tail(entry.get("log", "")) or t("subagent.no_log"))
    usage = _session_usage(entry["session"])
    answer = _final_answer(entry["session"])
    return mail + t("subagent.finished", sid=sid, answer=answer or t("subagent.no_answer"),
                     usage=_fmt_usage(usage))


def list_live():
    """Таблица живых субагентов."""
    reg = _load()
    rows = [e for e in reg.values() if isinstance(e, dict) and e.get("pid")]
    if not rows:
        return t("subagent.none")
    out = [t("subagent.header")]
    for e in rows:
        state = t("subagent.state.running") if _alive(e["pid"]) else t("subagent.state.dead")
        out.append(f"id={e.get('id','?')} pid={e['pid']} {state} {_age(time.time() - (e.get('started') or 0))}"
                   f" {e.get('task', '')[:60]}")
    return "\n".join(out)


def _fmt_usage(usage):
    if not usage:
        return t("subagent.no_usage")
    return t("subagent.usage", tin=usage.get("in", 0), tout=usage.get("out", 0))


def run(args, cwd=None):
    """Диспетчер действий инструмента subagent. -> текст для модели."""
    action = str(args.get("action") or "help").strip().lower()
    if action == "start":
        out = start(args, cwd=cwd)
        trace_write("subagents", "start", action="start", ok="pid=" in out, task=str(args.get("task", ""))[:200])
    elif action == "send":
        out = send(args)
    elif action == "wait":
        out = wait(args)
    elif action == "list":
        out = list_live()
    elif action == "help":
        out = HELP
    else:
        out = t("subagent.unknown", action=action)
    return out
