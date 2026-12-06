"""Ядро: цикл «модель -> инструменты -> модель»."""
from __future__ import annotations

import os
import re
import time

from . import prompt, tools, trace
from .backends import BackendError, ContextOverflow
from .session import Session
from .shadow import ShadowError

COMPACT_PROMPT = ("Context is getting full. Call the `reset` tool now with a summary of everything worth keeping: "
                  "the task, decisions made, current state of the work, file paths, and what remains to do.")
INTERRUPTED = "[interrupted: volya stopped before this command finished]"


class Agent:
    def __init__(self, backend, console, session, price=(0.0, 0.0), backend_name=""):
        self.backend = backend
        self.backend_name = backend_name
        self.console = console
        self.session = session
        self.price = price
        self.messages = []
        self.usage = {"in": 0, "out": 0, "ctx": 0}
        self.t0 = time.time()
        self.retry_delays = (1, 2, 4, 8)      # пауза перед каждым повтором временной ошибки
        self.sleep = time.sleep
        self.shadow = None                    # Shadow при включённом откате (--undo)
        self.autocompact = 0.0                # доля окна, после которой модель просят сделать reset (0 - выключено)
        self._compact_asked = False
        self.max_steps = 0                    # предел обращений к модели за ход (0 - без предела; нужен эвалам)
        self.last_reply = None

    # --- состояние -------------------------------------------------------
    def meter(self):
        u = self.usage
        cost = (u["in"] * self.price[0] + u["out"] * self.price[1]) / 1e6
        money = f" | ${cost:.3f}" if cost > 0 else ""      # нулевую сумму (локальная модель) не показываем
        mx = self.context_max
        ctx = f"{u['ctx']}/{mx} tok {u['ctx'] * 100 // mx}%" if mx else f"{u['ctx']} tok"
        return (f"\n[context {ctx} | total in {u['in']} out {u['out']}"
                f"{money} | {int(time.time() - self.t0)}s]")

    @property
    def context_max(self):
        return int(getattr(self.backend, "context", 0) or 0)

    def context_ratio(self):
        mx = self.context_max
        return self.usage["ctx"] / mx if mx else 0.0

    def set_backend(self, backend, name, price):
        self.backend, self.backend_name, self.price = backend, name, price

    def restore(self, messages, usage):
        """Принять историю из журнала. Команда, прерванная падением программы, закрывается результатом."""
        self.messages = messages
        self.usage.update(usage)
        last = messages[-1] if messages else None
        if last and last["role"] == "assistant" and isinstance(last["content"], list):
            calls = [b for b in last["content"] if b.get("type") == "tool_use"]
            if calls:
                messages.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": b["id"], "content": INTERRUPTED} for b in calls]})
                self.save()

    def clear(self):
        self.messages = []
        self.usage["ctx"] = 0
        self._compact_asked = False
        self.save()

    def save(self):
        self.session.sync(self.messages, self.usage,
                          {"backend": self.backend_name, "model": getattr(self.backend, "model", "")})

    # --- сессии -----------------------------------------------------------
    def _reset_state(self):
        self.messages = []
        self.usage.update({"in": 0, "out": 0, "ctx": 0})
        self._compact_asked = False
        self.t0 = time.time()
        if self.shadow is not None:
            self.shadow.stack.clear()

    def open_session(self, session):
        """Переключиться на существующую сессию. -> meta журнала."""
        self.save()
        messages, usage, meta = session.load()
        self._reset_state()
        self.session = session
        self.restore(messages, usage)
        return meta

    def new_session(self, name=None):
        session = Session(name)
        if session.exists():
            raise FileExistsError(f"сессия {session.name} уже есть")
        self.save()
        self._reset_state()
        self.session = session
        self.save()

    def fork_session(self, name=None):
        """Копия текущего состояния в новую сессию, дальше работаем в копии."""
        child = Session(name)
        if child.exists():
            raise FileExistsError(f"сессия {child.name} уже есть")
        self.save()
        child.sync(self.messages, dict(self.usage),
                   {"backend": self.backend_name, "model": getattr(self.backend, "model", ""),
                    "forked_from": self.session.name})
        self.session = child
        return child

    # --- откат хода -------------------------------------------------------
    def undo_turn(self):
        """Вернуть файлы и историю к состоянию до последнего хода. -> (текст запроса, создано, изменено)."""
        if self.shadow is None:
            raise ShadowError("откат выключен: запустите volya с флагом --undo")
        n, created, changed = self.shadow.restore_last()
        text = ""
        if n < len(self.messages) and isinstance(self.messages[n]["content"], str):
            text = self.messages[n]["content"]
        del self.messages[n:]
        self.save()
        return text, created, changed

    def repair(self):
        """После прерывания: убрать хвост, где tool_use остался без результата."""
        while self.messages:
            last = self.messages[-1]
            if last["role"] == "assistant" and isinstance(last["content"], list) and \
                    any(b.get("type") == "tool_use" for b in last["content"]):
                self.messages.pop()
            else:
                break

    # --- ход -------------------------------------------------------------
    def ask(self, text):
        """Один запрос пользователя. Возвращает False, если ход закончился ошибкой или прерыванием."""
        if self.shadow is not None:
            try:
                self.shadow.snapshot(len(self.messages))
            except ShadowError as e:
                self.console.line(f"[откат выключен: {e}]")
                self.shadow = None
        self.messages.append({"role": "user", "content": text})
        self.save()                       # запрос попадает в журнал сразу, до обращения к модели
        try:
            self._turn()
            return True
        except KeyboardInterrupt:
            self.console.end()
            self.console.line("[прервано]")
        except ContextOverflow as e:
            self.console.end()
            self.console.line(f"[контекст переполнен] {e}\n  Очистите историю: /clear (или начните с -c после ручного резюме).")
        except BackendError as e:
            self.console.end()
            self.console.line(f"[ошибка] {e}")
        self.repair()
        self.save()
        return False

    def _hint_if_full(self):
        """Ход закончился ответом, а окно почти заполнено: подсказываем пользователю про /compact."""
        if self.autocompact and self.context_ratio() >= self.autocompact:
            self.console.line(f"[контекст {int(self.context_ratio() * 100)}%: /compact освободит место]")

    def trace(self, kind, **fields):
        trace.write(self.session.name, kind, **fields)

    def _stream(self):
        """Один вызов модели с повторами при временных ошибках (сеть, 429, 5xx, обрыв потока)."""
        c = self.console
        delays = list(self.retry_delays)
        total = len(delays)
        while True:
            try:
                reply = self.backend.stream(prompt.build(os.getcwd()), self.messages, tools.TOOLS,
                                            on_text=c.text, on_thinking=c.thinking)
                self.last_reply = reply
                self.trace("model", backend=self.backend_name, model=getattr(self.backend, "model", ""),
                           tokens_in=reply.tokens_in, tokens_out=reply.tokens_out, estimated=reply.estimated,
                           seconds=round(reply.latency_s, 2), stop=reply.stop_reason,
                           tps=round(reply.tokens_out / reply.latency_s, 1) if reply.latency_s else 0)
                return reply
            except BackendError as e:
                self.trace("error", message=str(e)[:500], status=e.status,
                           retry=bool(e.retryable and delays))
                if not e.retryable or not delays:
                    raise
                wait = delays.pop(0)
                c.end()
                c.line(f"[повтор {total - len(delays)}/{total} через {wait}с: {e}]")
                self.sleep(wait)

    def _run_tool(self, b):
        """Выполняет один вызов инструмента. Любая ошибка становится текстом для модели. -> (текст, резюме для reset)."""
        c = self.console
        args = b.get("input") or {}
        try:
            if b["name"] == "reset":
                summary = args.get("summary")
                if isinstance(summary, str) and summary.strip():
                    c.line("· reset context")
                    return "ok", summary
                return "[error: reset needs a non-empty string argument `summary`]", None
            if b["name"] == "powershell":
                if isinstance(args.get("command"), str):
                    c.line("$ " + args["command"] + ("   [background]" if args.get("background") else ""))
                started = time.time()
                out = tools.run_command(args)
                code = re.search(r"\[exit (-?\d+)\]\s*$", out)
                self.trace("tool", command=str(args.get("command"))[:2000], seconds=round(time.time() - started, 2),
                           exit=int(code.group(1)) if code else None, out_chars=len(out),
                           truncated="...[truncated " in out, background=args.get("background") is True)
                c.line(out)
                return out, None
            return f"[error: unknown tool {b['name']}]", None
        except Exception as e:  # noqa: BLE001  инструмент не должен ронять агента
            return f"[error: {type(e).__name__}: {e}]", None

    def _turn(self):
        c = self.console
        steps = 0
        empty_left = int(getattr(self.backend, "retry_empty", 0) or 0)
        while True:
            if self.max_steps and steps >= self.max_steps:
                c.line(f"[остановлено: {steps} обращений к модели за ход]")
                self.save()
                return
            steps += 1
            reply = self._stream()
            c.end()
            self.usage["in"] += reply.tokens_in
            self.usage["out"] += reply.tokens_out
            self.usage["ctx"] = reply.tokens_in + reply.tokens_out
            if not reply.blocks:
                if empty_left > 0:
                    empty_left -= 1
                    c.line("[пустой ответ модели, повторяю]")
                    continue
                c.line("[пустой ответ модели]")
                self.save()
                return
            self.messages.append({"role": "assistant", "content": reply.blocks})
            self.save()                   # вызов команды записан до её запуска: переживёт падение посреди работы
            calls = [b for b in reply.blocks if b["type"] == "tool_use"]
            results, reset_to = [], None
            try:
                for b in calls:
                    out, summary = self._run_tool(b)
                    reset_to = summary if summary is not None else reset_to
                    results.append({"type": "tool_result", "tool_use_id": b["id"], "content": out + self.meter()})
            except KeyboardInterrupt:
                # модель должна знать, что команда была прервана, а не пропала бесследно
                for b in calls[len(results):]:
                    results.append({"type": "tool_result", "tool_use_id": b["id"],
                                    "content": "[interrupted by user]" + self.meter()})
                self.messages.append({"role": "user", "content": results})
                self.save()
                raise
            if not results:
                self._hint_if_full()
                self.save()
                return
            if reset_to is None and self.autocompact and results and not self._compact_asked \
                    and self.context_ratio() >= self.autocompact:
                self._compact_asked = True
                results[-1]["content"] += (f"\n[volya: context is {int(self.context_ratio() * 100)}% full. "
                                           "Call `reset` now with a summary of everything worth keeping.]")
            if reset_to is not None:
                self._compact_asked = False
                self.messages = [{"role": "user", "content": "Summary of prior work:\n" + reset_to
                                  + "\n\nContinue the task."}]
            else:
                self.messages.append({"role": "user", "content": results})
            self.save()
