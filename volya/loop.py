"""Ядро: цикл «модель -> инструменты -> модель»."""
from __future__ import annotations

import os
import time

from . import prompt, tools
from .backends import BackendError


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

    # --- состояние -------------------------------------------------------
    def meter(self):
        u = self.usage
        cost = (u["in"] * self.price[0] + u["out"] * self.price[1]) / 1e6
        money = f" | ${cost:.3f}" if cost > 0 else ""      # нулевую сумму (локальная модель) не показываем
        return (f"\n[context {u['ctx']} tok | total in {u['in']} out {u['out']}"
                f"{money} | {int(time.time() - self.t0)}s]")

    def set_backend(self, backend, name, price):
        self.backend, self.backend_name, self.price = backend, name, price

    def restore(self, messages, usage):
        self.messages = messages
        self.usage.update(usage)

    def clear(self):
        self.messages = []
        self.usage["ctx"] = 0
        self.save()

    def save(self):
        self.session.save(self.messages, self.usage,
                          {"backend": self.backend_name, "model": getattr(self.backend, "model", "")})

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
        self.messages.append({"role": "user", "content": text})
        try:
            self._turn()
            return True
        except KeyboardInterrupt:
            self.console.end()
            self.console.line("[прервано]")
        except BackendError as e:
            self.console.end()
            self.console.line(f"[ошибка] {e}")
        self.repair()
        self.save()
        return False

    def _turn(self):
        c = self.console
        while True:
            reply = self.backend.stream(prompt.build(os.getcwd()), self.messages, tools.TOOLS,
                                        on_text=c.text, on_thinking=c.thinking)
            c.end()
            self.usage["in"] += reply.tokens_in
            self.usage["out"] += reply.tokens_out
            self.usage["ctx"] = reply.tokens_in + reply.tokens_out
            if not reply.blocks:
                c.line("[пустой ответ модели]")
                self.save()
                return
            self.messages.append({"role": "assistant", "content": reply.blocks})
            results, reset_to = [], None
            for b in reply.blocks:
                if b["type"] != "tool_use":
                    continue
                args = b.get("input") or {}
                if b["name"] == "reset":
                    summary = args.get("summary")
                    if isinstance(summary, str) and summary.strip():
                        reset_to = summary
                        out = "ok"
                        c.line("· reset context")
                    else:
                        out = "[error: reset needs a non-empty string argument `summary`]"
                elif b["name"] == "powershell":
                    if isinstance(args.get("command"), str):
                        c.line("$ " + args["command"])
                    out = tools.run_command(args)
                    c.line(out)
                else:
                    out = f"[error: unknown tool {b['name']}]"
                results.append({"type": "tool_result", "tool_use_id": b["id"], "content": out + self.meter()})
            if not results:
                self.save()
                return
            if reset_to is not None:
                self.messages = [{"role": "user", "content": "Summary of prior work:\n" + reset_to
                                  + "\n\nContinue the task."}]
            else:
                self.messages.append({"role": "user", "content": results})
            self.save()
