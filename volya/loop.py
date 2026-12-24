"""Ядро: цикл «модель -> инструменты -> модель»."""
from __future__ import annotations

import os
import re
import threading
import time

from .i18n import t
from . import compact, images, prompt, tools, trace
from .backends import BackendError, ContextOverflow
from .session import Session
from .spin import busy
from .shadow import Shadow, ShadowError, branch_of

THINKING_TRACE_MAX = 20000          # предел размышлений в trace (chars)
INTERRUPTED = "[interrupted: volya stopped before this command finished]"
# клавиша нажата во время работы: ход не обрывается, модель просто должна продолжить с того же места
RESUMED = "[interrupted by user; continue from where you stopped]"


class Agent:
    def __init__(self, backend, console, session, price=(0.0, 0.0), backend_name=""):
        self.backend = backend
        self.backend_name = backend_name
        self.console = console
        self.session = session
        self.price = price
        self.messages = []
        self.usage = {"in": 0, "out": 0, "ctx": 0}
        self.reply_at = None                  # старт текущего ответа модели; None — ответ уже закончен
        self.reply_s = 0.0                    # длительность последнего ответа, вместе с его командами
        self.retry_delays = (1, 2, 4, 8)      # пауза перед каждым повтором временной ошибки
        self.sleep = time.sleep
        self.shadow = None                    # Shadow при включённом откате (--undo)
        self.autocompact = 0.0                # доля окна для просьбы сделать reset: 0 - выключено (по умолчанию), None - авто
        self.undo_wanted = False
        self._refused_summary = False
        self._save_failed = False
        self._compact_asked = False
        self.poll_note = None                 # функция: заметка пользователя посреди хода или "" (интерактивный режим)
        self.has_enter = None                 # функция: пользователь отправил реплику (Enter в консоли)
        self._halt = threading.Event()        # Enter нажат: остановить стрим модели и её команду
        self._watch_stop = threading.Event()  # сторож ввода закончил работу
        self.max_steps = 0                   # предел обращений к модели за ход (0 - без предела; нужен эвалам)
        self.tools = None                    # набор инструментов модели (None - tools.TOOLS); субагенту subagent не выдают
        self.inbox = ""                      # ящик этого агента, если он субагент (--inbox); иначе письма детей
        self.trace_thinking = False          # писать размышления модели в trace (--trace-thinking)
        self.last_reply = None
        self.show_speed = False           # speed = true: в счётчике скорость чтения и генерации

    # --- состояние -------------------------------------------------------
    def meter(self):
        u = self.usage
        cost = (u["in"] * self.price[0] + u["out"] * self.price[1]) / 1e6
        money = f" | ${cost:.3f}" if cost > 0 else ""      # нулевую сумму (локальная модель) не показываем
        mx = self.context_max
        ctx = f"{u['ctx']}/{mx} tok {u['ctx'] * 100 // mx}%" if mx else f"{u['ctx']} tok"
        spent = time.time() - self.reply_at if self.reply_at is not None else self.reply_s
        rates = self.rates() if self.show_speed else ""
        return (f"\n[context {ctx} | total in {u['in']} out {u['out']}"
                f"{money}{rates} | {int(spent)}s]")

    def rates(self):
        """Скорости последнего ответа. Пусто, если их нет совсем: сервер не прислал, а оценить не по чему."""
        reply = self.last_reply
        if reply is None:
            return ""
        parts = []
        approx = "~" if reply.tps_estimated else ""      # оценка по времени, а не замер сервера
        if reply.prompt_tps:
            parts.append(t("meter.read", tps=reply.prompt_tps, approx=approx))
        if reply.decode_tps:
            parts.append(t("meter.gen", tps=reply.decode_tps, approx=approx))
        return (" | " + " ".join(parts)) if parts else ""

    @property
    def context_max(self):
        return int(getattr(self.backend, "context", 0) or 0)

    def context_ratio(self):
        mx = self.context_max
        return self.usage["ctx"] / mx if mx else 0.0

    def threshold(self):
        """Порог сжатия. Авто: оставить место под ответ, но не раньше половины окна и не позже 80%."""
        if self.autocompact is not None:
            return self.autocompact
        window = self.context_max
        if not window:
            return 0.0
        return max(0.5, min(0.8, 1 - int(getattr(self.backend, "max_tokens", 8192)) / window))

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
        try:
            self.session.sync(self.messages, self.usage,
                              {"backend": self.backend_name, "model": getattr(self.backend, "model", "")})
            self._save_failed = False
        except OSError as e:
            if not self._save_failed:             # одно сообщение, а не на каждый шаг
                self._save_failed = True
                self.console.line(t("session.not_saved", error=e))

    # --- сессии -----------------------------------------------------------
    def _reset_state(self):
        self.messages = []
        self.usage.update({"in": 0, "out": 0, "ctx": 0})
        self._compact_asked = False
        self.reply_at = None
        self.reply_s = 0.0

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
        if not session.auto and session.exists():
            raise FileExistsError(t("session.exists", name=session.name))
        if session.auto:
            session.claim()
        self.save()
        self._reset_state()
        self.session = session
        self.save()

    def fork_session(self, name=None):
        """Копия текущего состояния в новую сессию, дальше работаем в копии."""
        child = Session(name)
        if not child.auto and child.exists():
            raise FileExistsError(t("session.exists", name=child.name))
        if child.auto:
            child.claim()
        self.save()
        parent, self.session = self.session, child
        try:
            child.sync(self.messages, dict(self.usage),
                       {"backend": self.backend_name, "model": getattr(self.backend, "model", ""),
                        "forked_from": parent.name})
        except OSError as e:
            self.console.line(t("session.not_saved", error=e))
        return child

    # --- откат хода -------------------------------------------------------
    def undo_turn(self):
        """Вернуть файлы и историю к состоянию до последнего хода. -> (текст запроса, создано, изменено)."""
        if self.shadow is None:
            raise ShadowError(t("undo.disabled"))
        self.shadow.bind(self.session.name)
        n, created, changed = self.shadow.restore_last()
        entry = self.shadow.last
        if entry["history"] is not None:
            self.messages = entry["history"]      # верно и после reset внутри откаченного хода
        else:
            del self.messages[n:]
        self.usage["ctx"] = entry["ctx"]
        self.save()
        return entry["text"], created, changed

    def last_answer(self):
        """Текст последнего ответа модели (text-блоки); пустая строка, если ход был только инструментами."""
        for m in reversed(self.messages):
            if m["role"] != "assistant":
                continue
            c = m["content"]
            if isinstance(c, str):
                return c
            if isinstance(c, list):
                return "\n\n".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
            return ""
        return ""

    def rename_session(self, raw):
        """Переименовать текущую сессию. -> (старое имя, новое)."""
        from .session import clean_name
        new = clean_name(raw)
        if not new:
            raise ValueError(t("session.bad_name"))
        old = self.session.name
        if new == old:
            return old, new
        if Session(new).exists() or trace.path_for(new).exists():
            raise FileExistsError(t("session.exists", name=new))
        if self.shadow is not None:
            self.shadow.bind(old)
            if branch_of(old) != branch_of(new) and self.shadow._ref(f"refs/heads/{branch_of(new)}"):
                raise FileExistsError(t("session.exists", name=new))
        self.session.rename_files(new)
        if self.shadow is not None:
            self.shadow.rename(old, new)
        return old, new

    def follow_cwd(self):
        """Рабочая папка сменилась: откат должен смотреть в неё же."""
        self.undo_wanted = self.undo_wanted or self.shadow is not None
        if not self.undo_wanted:
            return
        reason = Shadow.unsuitable(os.getcwd())
        if reason:
            self.shadow = None
            self.console.line(t("undo.turned_off", reason=reason))
        elif self.shadow is None or self.shadow.workdir != Shadow().workdir:
            self.shadow = Shadow()
            self.console.line(t("undo.follows"))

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
        self.session.claim()
        if self.shadow is not None:
            try:
                self.shadow.bind(self.session.name)
                self.shadow.snapshot(len(self.messages), list(self.messages), self.usage["ctx"], text)
            except ShadowError as e:
                self.console.line(t("undo.turned_off", reason=e))
                self.shadow = None
        pending, self.pending_image = getattr(self, "pending_image", None), None
        if pending and os.path.isfile(pending):
            if len(text.strip()) < 20:            # сам по себе путь - не задача, это картинка
                text = (text.strip() + " " if text.strip() else "") + 'смотри "' + pending + '"'
            elif pending not in text:             # текст уже содержит путь - файл не потеряется
                text += ' "' + pending + '"'
        self.messages.append({"role": "user", "content": text})
        self.save()                       # запрос попадает в журнал сразу, до обращения к модели
        if getattr(self.backend, "vision", False):
            for line in images.warnings(text):
                self.console.line(line)
        self._halt.clear()
        self._watch_stop.clear()
        watcher = threading.Thread(target=self._watch_keys, daemon=True) if self.has_enter else None
        if watcher is not None:
            watcher.start()
        spin = busy()          # крутиться в заголовке, пока идёт весь ход: запрос к модели и её команды
        spin.__enter__()
        try:
            try:
                self._turn()
                return True
            except KeyboardInterrupt:
                self.console.end()
                self.console.line(t("turn.interrupted"))
            except ContextOverflow as e:
                self.console.end()
                self.console.line(t("turn.overflow", error=e))
            except BackendError as e:
                self.console.end()
                self.console.error(t("error", error=e))
            self.repair()
            self.save()
            return False
        finally:
            self._watch_stop.set()
            if watcher is not None:
                watcher.join(timeout=1.0)
            spin.__exit__(None, None, None)
            self._finish_reply()

    def _hint_if_full(self):
        """Ход закончился ответом, а окно почти заполнено: подсказываем пользователю про /compact."""
        if self.threshold() and self.context_ratio() >= self.threshold():
            self.console.line(t("turn.full", percent=int(self.context_ratio() * 100)))

    def trace(self, kind, **fields):
        trace.write(self.session.name, kind, **fields)

    def _finish_reply(self):
        """Зафиксировать длительность ответа: ожидание у приглашения в счётчик больше не идёт."""
        if self.reply_at is not None:
            self.reply_s = time.time() - self.reply_at
            self.reply_at = None

    def _stream(self, history=None):
        """Один вызов модели с повторами при временных ошибках (сеть, 429, 5xx, обрыв потока)."""
        self.reply_at = time.time()       # каждый ответ со своего нуля, повторы и команды этого ответа входят в срок
        c = self.console
        delays = list(self.retry_delays)
        total = len(delays)
        while True:
            thoughts = []
            try:
                reply = self.backend.stream(prompt.build(os.getcwd(), getattr(self, "remember", "")),
                                            self.messages if history is None else history,
                                            self.tools if self.tools is not None else tools.TOOLS,
                                            on_text=c.text, cancel=self._halt.is_set,
                                            on_thinking=lambda s: (thoughts.append(s), c.thinking(s)))
                self.last_reply = reply
                if thoughts and self.trace_thinking:
                    self.trace("thinking", text=("".join(thoughts))[:THINKING_TRACE_MAX])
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
                c.line(t("turn.retry", n=total - len(delays), total=total, wait=wait, error=e))
                self.sleep(wait)

    def _recover(self):
        """Запрос не влез: модель пишет резюме по урезанной копии. Тот же большой запрос повторно не шлём."""
        c = self.console
        c.end()
        c.line(t("turn.compacting"))
        for level in compact.LEVELS:
            copy = compact.shrink(self.messages, level) + [{"role": "user", "content": compact.OVERFLOW_PROMPT}]
            try:
                reply = self._stream(copy)
            except ContextOverflow as e:
                error = e
                continue
            c.end()
            self.usage["in"] += reply.tokens_in
            self.usage["out"] += reply.tokens_out
            summary = next((b["input"].get("summary") for b in reply.blocks
                            if b["type"] == "tool_use" and b["name"] == "reset"), None)
            summary = summary or "".join(b.get("text", "") for b in reply.blocks if b["type"] == "text")
            if not isinstance(summary, str) or not summary.strip() or \
                    (level != compact.LEVELS[-1] and compact.damaged(summary, self.messages)):
                error = ContextOverflow(t("turn.no_summary"))
                continue
            self._reset_to(summary, compact.last_step(self.messages))
            self.usage["ctx"] = 0
            self.save()
            return
        raise error

    def _reset_to(self, summary, steps, notes=()):
        self._compact_asked = self._refused_summary = False
        self.messages = [compact.summary_message(summary, compact.last_request(self.messages), steps, notes)]

    def _watch_keys(self):
        """Пока идёт ход: набранная реплика с Enter останавливает модель и её команду (ход не обрывается).

        Пока пользователь только печатает (или думает), модель работает дальше: вскидывается
        она лишь тогда, когда реплика отправлена.
        """
        while not self._watch_stop.is_set():
            if self.has_enter is not None and self.has_enter():
                self._halt.set()
            time.sleep(0.05)

    def _add_user_text(self, text):
        """Реплика пользователя без нарушения чередования ролей: к последнему user, если он уже последний."""
        last = self.messages[-1] if self.messages else None
        if last and last["role"] == "user":
            if isinstance(last["content"], str):
                self.messages[-1] = {**last, "content": last["content"] + "\n\n" + text}
            else:
                last["content"].append({"type": "text", "text": text})
            return
        self.messages.append({"role": "user", "content": [{"type": "text", "text": text}]})

    def _resume(self, results=None):
        """Пользователь остановил работу клавишей: спросить, что он хотел сказать, и продолжить с того же места.

        results - результаты инструментов этого шага, к которым добавить реплику; None - оборван ответ модели.
        """
        note = self.poll_note() if self.poll_note else ""
        self._halt.clear()                    # это была заметка; следующая клавиша снова остановит работу
        if note:
            self.trace("note", text=note[:2000])
            text = f"{note}\n{RESUMED}"
        else:
            text = RESUMED
            self.console.line(t("note.resumed"))
        if results is not None:
            results.append({"type": "text", "text": text})
            self.messages.append({"role": "user", "content": results})
        else:
            self._add_user_text(text)
        self.save()

    def _mail(self):
        """Письма, адресованные этому агенту. Пустой ящик - пустая строка, лишних токенов нет."""
        try:
            from . import subagents
            return subagents.mail_for(self)
        except OSError:
            return ""

    def _run_tool(self, b):
        """Выполняет один вызов инструмента. Любая ошибка становится текстом для модели. -> (текст, резюме для reset)."""
        c = self.console
        args = b.get("input") or {}
        try:
            if b["name"] == "reset":
                summary = args.get("summary")
                if isinstance(summary, str) and summary.strip():
                    broken = compact.damaged(summary, self.messages[:-1])
                    if broken and not self._refused_summary:      # отказываем один раз, пока история цела
                        self._refused_summary = True
                        c.line(t("turn.damaged", words=', '.join(broken)))
                        out = ("[error: reset refused, the summary has damaged words: " + ", ".join(broken)
                               + ". Take the exact words from the history or files and call reset again.]")
                        c.error(out)
                        return out, None
                    c.line("· reset context")
                    return "ok", summary
                out = "[error: reset needs a non-empty string argument `summary`]"
                c.error(out)
                return out, None
            if b["name"] == tools.TOOL_NAME:
                if isinstance(args.get("command"), str):
                    c.work("$ " + args["command"] + ("   [background]" if args.get("background") else ""))
                started = time.time()
                out = tools.run_command(args, cancel=self._halt.is_set)
                code = re.search(r"\[exit (-?\d+)\]\s*$", out)
                self.trace("tool", command=str(args.get("command"))[:2000], seconds=round(time.time() - started, 2),
                           exit=int(code.group(1)) if code else None, out_chars=len(out),
                           truncated="...[truncated " in out, background=args.get("background") is True)
                if out.startswith("[error"):
                    c.error(out)          # сбой находится глазом в прокрутке
                else:
                    c.result(out)
                return out, None
            if b["name"] == "subagent":
                from . import subagents
                c.line("$ subagent " + str(args.get("action", "")) + (": " + str(args.get("task", ""))[:80]
                       if args.get("action") == "start" else ""))
                out = subagents.run(args, cwd=os.getcwd(), parent=self.session.name)
                self.trace("tool", command=f"subagent {args.get('action', '')}", out_chars=len(out))
                (c.error if out.startswith("[error") else c.line)(out)
                return out, None
            out = f"[error: unknown tool {b['name']}]"
            c.error(out)
            return out, None
        except Exception as e:  # noqa: BLE001  инструмент не должен ронять агента
            out = f"[error: {type(e).__name__}: {e}]"
            c.error(out)
            return out, None

    def _turn(self):
        c = self.console
        steps = 0
        empty_left = int(getattr(self.backend, "retry_empty", 0) or 0)
        recoveries = 0
        while True:
            if self.max_steps and steps >= self.max_steps:
                c.line(t("turn.stopped", steps=steps))
                self.save()
                return
            steps += 1
            try:
                reply = self._stream()
            except ContextOverflow:
                if recoveries >= 2 or len(self.messages) < 2:    # сжимать нечего или сжатие не помогает
                    raise
                recoveries += 1
                self._recover()
                continue
            c.end()
            self.usage["in"] += reply.tokens_in
            self.usage["out"] += reply.tokens_out
            self.usage["ctx"] = reply.tokens_in + reply.tokens_out
            if reply.interrupted:            # клавиша нажата посреди ответа: в историю - что успело прийти
                if reply.blocks:
                    self.messages.append({"role": "assistant", "content": reply.blocks})
                self._resume()
                continue
            if not reply.blocks:
                if empty_left > 0:
                    empty_left -= 1
                    c.line(t("turn.empty_retry"))
                    continue
                c.line(t("turn.empty"))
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
                    mail = self._mail()
                    if mail:                      # письма доставляет харнесс: модель не ходит в ящик
                        out += "\n" + mail
                    results.append({"type": "tool_result", "tool_use_id": b["id"], "content": out + self.meter()})
                    if self._halt.is_set():
                        break                 # клавиша нажата: остальные вызовы этого ответа не запускаем
            except KeyboardInterrupt:
                # модель должна знать, что команда была прервана, а не пропала бесследно
                for b in calls[len(results):]:
                    results.append({"type": "tool_result", "tool_use_id": b["id"],
                                    "content": "[interrupted by user]" + self.meter()})
                self.messages.append({"role": "user", "content": results})
                self.save()
                raise
            if self._halt.is_set() and len(results) < len(calls):
                for b in calls[len(results):]:
                    results.append({"type": "tool_result", "tool_use_id": b["id"],
                                    "content": "[interrupted by user]" + self.meter()})
            if not results:
                self._hint_if_full()
                self.save()
                return
            if self._halt.is_set():           # остановлено клавишей посреди инструментов: спросить и продолжить
                self._resume(results)
                continue
            full = self.threshold()
            # счётчик сервера не знает о только что полученном выводе: оцениваем его (3 символа на токен)
            fresh = max(0, sum(len(r.get("content") or r.get("text") or "") for r in results) - 1000) // 3
            filled = self.context_ratio() + (fresh / self.context_max if self.context_max else 0)
            if reset_to is None and full and not self._compact_asked and filled >= full:
                self._compact_asked = True
                results[-1]["content"] += (f"\n[volya: context is {min(99, int(filled * 100))}% full. "
                                           "Call `reset` now with a summary of everything worth keeping.]")
                full = 0.0                                  # дать модели ход на reset
            note = self.poll_note() if self.poll_note else ""
            self._halt.clear()                  # набранное в приглашении - это заметка, а не остановка
            if note:                            # пользователь поправил модель по ходу работы: это его реплика в диалоге
                self.trace("note", text=note[:2000])
                # отдельный блок, а не хвост вывода команды: модель читает его как слова пользователя
                results.append({"type": "text", "text": note})
            if reset_to is not None:
                # вывод команд из того же ответа и прошлый шаг переживают reset дословно
                kept = compact.last_step(self.messages[:-1]) + compact.steps_of(reply.blocks, results, 6000)
                self._reset_to(reset_to, kept, notes=[note] if note else ())
            else:
                self.messages.append({"role": "user", "content": results})
                if full and filled >= max(0.9, full + 0.1):
                    self.messages = compact.trim_old(self.messages)     # модель не послушалась, окно почти полно
            self.save()
