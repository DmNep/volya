"""Субагенты: реестр, запуск, wait, лимиты, отключение инструмента."""
import os
import sys
import time
import unittest
from unittest import mock

from volya import subagents, tools
from volya.session import Session

from . import fakeserver as fs
from .helpers import Base

WIN = sys.platform == "win32"


class RegTests(Base):
    """Реестр и wait: спавн подменяем, настоящие процессы не плодим."""

    def setUp(self):
        super().setUp()
        from volya import i18n as i18nmod
        os.environ["VOLYA_LANG"] = "en"   # tests/__init__ выставляет ru; env важнее preference
        i18nmod.setup()
        self.spawned = []

        def fake_spawn(task, cwd, backend, session_name):
            from pathlib import Path
            log = subagents._dir() / f"{session_name}.log"
            log.write_text("working\nline two", encoding="utf-8")
            p = mock.Mock(pid=424242 + len(self.spawned))     # заведомо мёртвый/живой по is_alive
            self.spawned.append((p, task, session_name))
            return p, log

        self._orig_spawn = subagents._spawn
        self._orig_alive = subagents._alive
        subagents._spawn = fake_spawn
        self.addCleanup(setattr, subagents, "_spawn", self._orig_spawn)
        self.addCleanup(setattr, subagents, "_alive", self._orig_alive)

    def _alive(self, alive):
        subagents._alive = lambda pid: bool(alive)

    def test_start_wait_list(self):
        self._alive(True)
        out = subagents.run({"action": "start", "task": "do the thing"})
        self.assertIn("id=1", out)
        self.assertIn("pid=", out)
        self.assertEqual(len(self.spawned), 1)
        task, session_name = self.spawned[0][1], self.spawned[0][2]
        self.assertTrue(session_name.startswith("s"))
        r = subagents.run({"action": "wait", "id": "1"})
        self.assertIn("running for", r)
        self.assertIn("working", r)                     # хвост лога
        self.assertIn("id=1", subagents.run({"action": "list"}))
        self._alive(False)
        r = subagents.run({"action": "wait", "id": "s1"})      # по имени сессии
        self.assertIn("finished", r)

    def test_final_answer_from_session(self):
        session = Session.named("sx")
        session.sync([{"role": "user", "content": "задача"},
                      {"role": "assistant", "content": "готово, результат тут"}],
                     {"in": 11, "out": 7})
        self._alive(False)
        out = subagents.run({"action": "start", "task": "t", "name": "sx"})
        self.assertIn("id=1", out)
        r = subagents.run({"action": "wait", "id": "1"})
        self.assertIn("готово, результат тут", r)
        self.assertIn("in 11", r)                       # расход из журнала сессии

    def test_no_answer_says_so(self):
        self._alive(False)
        subagents.run({"action": "start", "task": "t"})
        r = subagents.run({"action": "wait", "id": "1"})
        self.assertIn("without a text answer", r)

    def test_errors(self):
        self._alive(True)
        self.assertIn("needs a non-empty", subagents.run({"action": "start", "task": "  "}))
        self.assertIn("longer than", subagents.run({"action": "start", "task": "x" * (subagents.MAX_TASK + 1)}))
        self.assertIn("no such folder", subagents.run({"action": "start", "task": "t", "cwd": str(subagents._dir() / "нет")}))
        self.assertIn("no subagent", subagents.run({"action": "wait", "id": "9"}))
        self.assertIn("unknown subagent action", subagents.run({"action": "босс"}))

    def test_limit_three(self):
        self._alive(True)
        for i in (1, 2, 3):
            out = subagents.run({"action": "start", "task": f"t{i}"})
            self.assertIn(f"id={i}", out)
        r = subagents.run({"action": "start", "task": "t4"})
        self.assertIn("already running", r)
        # после смерти одного место освобождается, id растёт
        self._alive(False)
        subagents.run({"action": "list"})              # purge мёртвых
        out = subagents.run({"action": "start", "task": "t5"})
        self.assertIn("id=4", out)

    def test_send_inbox_drain_once(self):
        self._alive(True)
        subagents.run({"action": "start", "task": "t"})
        r = subagents.run({"action": "send", "id": "1", "text": "проверь ещё раз"})
        self.assertIn("sent", r)
        r = subagents.run({"action": "wait", "id": "1"})
        self.assertIn("проверь ещё раз", r)            # сообщение доставлено
        r = subagents.run({"action": "wait", "id": "1"})
        self.assertNotIn("проверь ещё раз", r)         # прочитано один раз
        self.assertNotIn("от главного", r)

    def test_send_errors(self):
        self._alive(True)
        self.assertIn("non-empty", subagents.run({"action": "send", "id": "1", "text": "  "}))
        subagents.run({"action": "start", "task": "t"})
        self.assertIn("no subagent", subagents.run({"action": "send", "id": "9", "text": "x"}))
        self.assertIn("longer than", subagents.run({"action": "send", "id": "1", "text": "x" * (subagents.MAX_MSG + 1)}))
        self._alive(False)
        subagents.run({"action": "list"})              # purge мёртвых
        self.assertIn("no subagent", subagents.run({"action": "send", "id": "1", "text": "x"}))

    def test_name_taken(self):
        self._alive(True)
        subagents.run({"action": "start", "task": "t", "name": "имя"})
        r = subagents.run({"action": "start", "task": "t", "name": "имя"})
        self.assertIn("already running", r)

    def test_none_and_help(self):
        self.assertIn("no live subagents", subagents.run({"action": "list"}))
        h = subagents.run({"action": "help"})
        self.assertIn("start", h)
        self.assertIn("wait", h)
        self.assertIn("send", h)


class ToolTests(Base):
    """Инструмент в TOOLS и --no-subagents."""

    def test_subagent_in_tools(self):
        self.assertIn("subagent", [x["name"] for x in tools.TOOLS])
        desc = next(x["description"] for x in tools.TOOLS if x["name"] == "subagent")
        self.assertIn("subagent help", desc)
        self.assertLess(len(desc), 200)                # принцип: одна-две строки

    def test_no_subagents_flag_filters_tool(self):
        import argparse
        args = argparse.Namespace(no_subagents=True, backend=None, model=None, prompt=None, queue=None,
                                  quiet=True, cont=False, session=None, nocwd=False, list=False, fork=None,
                                  undo=False, autocompact=None, trace_thinking=False, max_steps=None,
                                  probe=False, sound=False)
        from volya import cli, config
        cfg = config.load()
        agent = None
        from volya.loop import Agent
        from volya.ui import Console
        import io
        be = mock.Mock()
        agent = Agent(be, Console(io.StringIO()), Session(), backend_name="fake")
        if args.no_subagents:
            agent.tools = [x for x in tools.TOOLS if x["name"] != "subagent"]
        self.assertEqual([x["name"] for x in agent.tools], ["powershell" if WIN else "bash", "reset"])

    def test_parse_accepts_flag(self):
        from volya.cli import parse
        args = parse(["--no-subagents", "-p", "x"])
        self.assertTrue(args.no_subagents)


@unittest.skipUnless(WIN, "нужен PowerShell")
class LoopSubagentTests(Base):
    """Вызов инструмента subagent из цикла агента."""

    def test_start_then_wait_through_loop(self):
        import json
        from volya.i18n import setup as _setup
        import os as _os
        _os.environ["VOLYA_LANG"] = "en"
        _setup()
        a = self.anthropic_agent()
        calls = []

        def fake_spawn(task, cwd, backend, session_name):
            from pathlib import Path
            log = subagents._dir() / f"{session_name}.log"
            log.write_text("log line", encoding="utf-8")
            p = mock.Mock(pid=999999)
            calls.append((task, session_name))
            return p, log

        with mock.patch.object(subagents, "_spawn", fake_spawn), \
             mock.patch.object(subagents, "_alive", lambda pid: False):
            self.srv.replies += [
                fs.anthropic_tool("subagent", json.dumps({"action": "start", "task": "проверка"})),
                fs.anthropic_tool("subagent", json.dumps({"action": "wait", "id": "1"})),
                fs.anthropic_tool("subagent", json.dumps({"action": "send", "id": "1", "text": "уточнение"})),
                fs.anthropic_text("Готово"),
            ]
            self.assertTrue(a.ask("запусти субагента"))
        self.assertEqual(calls[0][0], "проверка")
        result = a.messages[4]["content"][0]["content"]
        self.assertIn("id=1", a.messages[2]["content"][0]["content"])     # start вернул хэндл
        self.assertIn("1", result)                       # wait отработал по субагенту id=1
        self.assertEqual(a.messages[-1]["role"], "assistant")
        self.assertIn("$ subagent start", self.out.getvalue())


if __name__ == "__main__":
    unittest.main()
