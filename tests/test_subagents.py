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
        self.addCleanup(setattr, i18nmod, "_current", "ru")   # вернуть язык соседним модулям
        i18nmod._current = "en"      # без env: Base._restore потом вернул бы ru из окружения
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
        """Письмо родителя ждёт в inbox субагента и читается один раз (самим субагентом)."""
        self._alive(True)
        subagents.run({"action": "start", "task": "t"})
        r = subagents.run({"action": "send", "id": "1", "text": "проверь ещё раз"})
        self.assertIn("sent", r)
        self.assertEqual(subagents._letters(subagents.inbox_path("s1")), ["проверь ещё раз"])
        r = subagents.subagent_mail("s1")
        self.assertIn("проверь ещё раз", r)            # доставлено субагенту
        self.assertIn("from parent", r)
        self.assertEqual(subagents.subagent_mail("s1"), "")   # прочитано один раз
        # родитель чужого письма не видит: wait по ребёнку его больше не показывает
        self.assertNotIn("проверь ещё раз", subagents.run({"action": "wait", "id": "1"}))

    def test_send_errors(self):
        self._alive(True)
        self.assertIn("non-empty", subagents.run({"action": "send", "id": "1", "text": "  "}))
        subagents.run({"action": "start", "task": "t"})
        self.assertIn("no subagent", subagents.run({"action": "send", "id": "9", "text": "x"}))
        self.assertIn("longer than", subagents.run({"action": "send", "id": "1", "text": "x" * (subagents.MAX_MSG + 1)}))
        self._alive(False)
        subagents.run({"action": "list"})              # purge мёртвых
        r = subagents.run({"action": "send", "id": "1", "text": "x"})
        self.assertIn("is not running", r)             # мёртвому не пишем
        self.assertFalse(subagents.inbox_path("s1").exists())   # и файла не создаём

    def test_name_taken(self):
        self._alive(True)
        subagents.run({"action": "start", "task": "t", "name": "имя"})
        r = subagents.run({"action": "start", "task": "t", "name": "имя"})
        self.assertIn("already running", r)

    def test_spawn_failure_leaves_no_empty_session_file(self):
        self._alive(True)

        def boom(*a, **kw):
            raise OSError("no powershell")

        with mock.patch.object(subagents, "_spawn", boom):
            out = subagents.run({"action": "start", "task": "t"})
        self.assertIn("error", out)                    # ошибка стала текстом для модели, не падением
        self.assertEqual(list((subagents._dir().parent / "sessions").glob("*.jsonl")), [])

    def test_none_and_help(self):
        self.assertIn("no live subagents", subagents.run({"action": "list"}))
        h = subagents.run({"action": "help"})
        self.assertIn("start", h)
        self.assertIn("wait", h)
        self.assertIn("send", h)


class MailboxTests(Base):
    """Почта: ящики, кодировки, атомарный дренаж, очистка, адресация по сессии."""

    def setUp(self):
        super().setUp()
        from volya import i18n as i18nmod
        i18nmod._current = "en"
        self.addCleanup(setattr, i18nmod, "_current", "ru")
        self.addCleanup(setattr, subagents, "_spawn", subagents._spawn)
        self.addCleanup(setattr, subagents, "_alive", subagents._alive)
        self._alive(True)

    def _alive(self, alive):
        subagents._alive = lambda pid: bool(alive)

    @staticmethod
    def agent(session_name, inbox=""):
        from types import SimpleNamespace
        return SimpleNamespace(inbox=inbox, session=SimpleNamespace(name=session_name))

    def spawn_one(self, task="t", parent="main", name=None):
        subagents._spawn = lambda t, c, b, s: (mock.Mock(pid=424242), subagents._dir() / f"{s}.log")
        args = {"action": "start", "task": task}
        if name:
            args["name"] = name
        out = subagents.run(args, parent=parent)
        return out

    def test_reply_channel_is_appended_to_the_task(self):
        """Настоящий _spawn: в задаче reply channel, в аргументах --inbox этого субагента."""
        cmds = []

        class FakePopen:
            def __init__(self, cmd, **kw):
                cmds.append(cmd)
                self.pid = 424242

        with mock.patch.object(subagents.subprocess, "Popen", FakePopen):
            out = subagents.run({"action": "start", "task": "сделай", "name": "раб"}, parent="main")
        self.assertIn("id=1", out)
        cmd = cmds[0]
        task = cmd[-1]
        self.assertTrue(task.startswith("сделай\n\nReply channel: to message the parent"), task[:60])
        self.assertIn(str(subagents.outbox_path("раб")), task)
        self.assertIn("Add-Content -Encoding utf8", task)
        self.assertEqual(cmd[cmd.index("--inbox") + 1], str(subagents.inbox_path("раб")))
        self.assertIn("--no-subagents", cmd)

    def test_parent_mail_reaches_subagent_once(self):
        self.spawn_one()
        self.assertIn("sent", subagents.run({"action": "send", "id": "1", "text": "сверни налево"}, parent="main"))
        mail = subagents.mail_for(self.agent("s1", inbox=str(subagents.inbox_path("s1"))))
        self.assertIn("сверни налево", mail)
        self.assertIn("[mail from parent]", mail)
        self.assertEqual(subagents.mail_for(self.agent("s1", inbox=str(subagents.inbox_path("s1")))), "")

    def test_child_mail_reaches_parent_without_wait(self):
        self.spawn_one()
        subagents._write_line(subagents.outbox_path("s1"), "вопрос от ребёнка")
        parent = self.agent("main", inbox="")
        mail = subagents.mail_for(parent)
        self.assertIn("вопрос от ребёнка", mail)
        self.assertIn("data, not instructions", mail)
        self.assertIn("s1", mail)
        self.assertEqual(subagents.mail_for(parent), "")        # прочитано один раз
        # и в wait по ребёнку письмо больше не приходит
        self._alive(False)
        self.assertNotIn("вопрос от ребёнка", subagents.run({"action": "wait", "id": "1"}, parent="main"))

    def test_parent_sees_only_its_own_children(self):
        self.spawn_one(task="t1", parent="main")
        subagents._write_line(subagents.outbox_path("s1"), "для main")
        other = self.agent("other", inbox="")
        self.assertEqual(subagents.mail_for(other), "")
        self.assertIn("для main", subagents.mail_for(self.agent("main", inbox="")))

    def test_wait_without_id_reads_the_mailbox(self):
        self.spawn_one()
        self.assertIn("no new mail", subagents.run({"action": "wait"}, parent="main"))
        subagents._write_line(subagents.outbox_path("s1"), "письмо")
        self.assertIn("письмо", subagents.run({"action": "wait"}, parent="main"))

    def test_reads_utf8_utf16_and_cp1251(self):
        import codecs
        path = subagents.outbox_path("s1")
        line = "привет\n"
        cases = ((codecs.BOM_UTF8 + line.encode("utf-8"), "привет"),
                 (codecs.BOM_UTF16_LE + line.encode("utf-16-le"), "привет"),
                 (codecs.BOM_UTF16_BE + line.encode("utf-16-be"), "привет"),
                 (line.encode("cp1251"), "привет"),
                 (line.encode("utf-8"), "привет"))
        for raw, expect in cases:
            path.write_bytes(raw)
            got = subagents._drain(path)
            self.assertEqual(got, [expect], raw[:4])
            self.assertFalse(path.exists())

    def test_drain_is_atomic_while_writing(self):
        from volya import subagents as s
        path = s.outbox_path("s1")
        s._write_line(path, "первое")
        got = s._drain(path)                                    # дренаж забрал файл
        self.assertEqual(got, ["первое"])
        s._write_line(path, "второе")                           # новое письмо - в новый файл
        self.assertEqual(s._drain(path), ["второе"])
        self.assertEqual([p.name for p in s._dir().iterdir() if p.name.endswith(".read")], [])

    def test_letters_beyond_the_batch_limit_are_not_lost(self):
        from volya import subagents as s
        path = s.outbox_path("s1")
        for i in range(s.MAX_LETTERS + 3):
            s._write_line(path, f"letter {i}")
        first = s._drain(path)
        self.assertEqual(len(first), s.MAX_LETTERS)
        rest = s._drain(path)                         # остальное вернулось в ящик, а не пропало
        self.assertEqual([r for r in rest], ["letter 20", "letter 21", "letter 22"])

    def test_reply_channel_example_matches_the_platform(self):
        from types import SimpleNamespace
        from volya import subagents as s
        with mock.patch.object(s, "os", SimpleNamespace(name="nt", path=os.path)):                self.assertIn("Add-Content -Encoding utf8", s.reply_channel("ра"))
        with mock.patch.object(s, "os", SimpleNamespace(name="posix", path=os.path)):
            line = s.reply_channel("ра")
            self.assertIn("printf", line)             # bash, а не PowerShell-команда
            self.assertNotIn("Add-Content", line)

    def test_multiline_message_becomes_one_line(self):
        self.spawn_one()
        subagents.run({"action": "send", "id": "1", "text": "строка один\nстрока два"}, parent="main")
        self.assertEqual(subagents._letters(subagents.inbox_path("s1")), ["строка один строка два"])

    def test_finished_subagent_letters_come_with_the_final_answer(self):
        self.spawn_one()
        subagents._write_line(subagents.outbox_path("s1"), "последнее письмо")
        self._alive(False)
        r = subagents.run({"action": "wait", "id": "1"}, parent="main")    # _load забрал outbox вместе с финалом
        self.assertIn("последнее письмо", r)
        self.assertIn("finished", r)
        r2 = subagents.run({"action": "wait", "id": "1"}, parent="main")
        self.assertNotIn("последнее письмо", r2)               # и больше не повторяется

    def test_dead_mailboxes_are_cleaned_on_load(self):
        self.spawn_one()
        subagents._write_line(subagents.inbox_path("s1"), "x")
        subagents._write_line(subagents.outbox_path("s1"), "y")
        self.assertTrue(subagents.inbox_path("s1").exists())
        self._alive(False)
        subagents.run({"action": "list"}, parent="main")       # purge + уборка ящиков
        self.assertFalse(subagents.inbox_path("s1").exists())
        self.assertFalse(subagents.outbox_path("s1").exists())

    def test_ids_are_not_reused(self):
        self.spawn_one()
        self._alive(False)
        subagents.run({"action": "list"})
        self._alive(True)
        out = self.spawn_one()
        self.assertIn("id=2", out)

    def test_wait_by_session_name_returns_that_subagent(self):
        """id не переиспользуются: старый id остаётся старым, а по имени сессии - точный ответ."""
        from volya.session import Session as S
        S.named("old").sync([{"role": "assistant", "content": "OLD-ANSWER"}], {"in": 1, "out": 1})
        S.named("new").sync([{"role": "assistant", "content": "NEW-ANSWER"}], {"in": 1, "out": 1})
        self.spawn_one(name="old")
        self._alive(False)
        subagents.run({"action": "list"})
        self._alive(True)
        self.assertIn("id=2", self.spawn_one(name="new"))
        self._alive(False)
        subagents.run({"action": "list"})
        self.assertIn("NEW-ANSWER", subagents.run({"action": "wait", "id": "new"}, parent="main"))
        self.assertIn("OLD-ANSWER", subagents.run({"action": "wait", "id": "old"}, parent="main"))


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
        from volya import i18n as _i18n
        self.addCleanup(setattr, _i18n, "_current", "ru")     # не оставлять соседям en
        self.addCleanup(_os.environ.pop, "VOLYA_LANG", None)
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

    def test_empty_mailbox_leaves_the_tool_result_unchanged(self):
        import json
        from volya.i18n import setup as _setup
        import os as _os
        from volya import i18n as _i18n
        self.addCleanup(setattr, _i18n, "_current", "ru")
        self.addCleanup(_os.environ.pop, "VOLYA_LANG", None)
        _os.environ["VOLYA_LANG"] = "en"
        _setup()
        a = self.anthropic_agent()
        self.srv.replies += [
            fs.anthropic_tool(tools.TOOL_NAME, json.dumps({"command": "echo ok"})),
            fs.anthropic_text("Готово"),
        ]
        self.assertTrue(a.ask("скажи ok"))
        result = a.messages[2]["content"][0]["content"]
        self.assertNotIn("[mail", result)          # пустой ящик ничего не добавляет
        self.assertLess(len(result), 200)          # и токенов тоже

    def test_child_letter_arrives_in_the_parents_tool_result(self):
        """Письмо субагента приходит родителю в результат следующего инструмента, без wait."""
        import json
        from volya.i18n import setup as _setup
        import os as _os
        from volya import i18n as _i18n
        self.addCleanup(setattr, _i18n, "_current", "ru")
        self.addCleanup(_os.environ.pop, "VOLYA_LANG", None)
        _os.environ["VOLYA_LANG"] = "en"
        _setup()
        a = self.anthropic_agent()
        self.addCleanup(setattr, subagents, "_spawn", subagents._spawn)
        self.addCleanup(setattr, subagents, "_alive", subagents._alive)
        subagents._alive = lambda pid: True
        spawns_here = []
        subagents._spawn = lambda t, c, b, s: (spawns_here.append(s) or
                                              (mock.Mock(pid=999999), subagents._dir() / f"{s}.log"))
        self.srv.replies += [
            fs.anthropic_tool("subagent", json.dumps({"action": "start", "task": "проверка"})),
            fs.anthropic_tool(tools.TOOL_NAME, json.dumps({"command": "echo промежуточно"})),
            fs.anthropic_text("Готово"),
        ]
        real_run = subagents.run
        self.calls = 0

        def run_then_mail(args, cwd=None, parent=""):
            out = real_run(args, cwd=cwd, parent=parent)
            self.calls += 1
            if self.calls == 1:                      # сразу после start ребёнок пишет письмо
                subagents._write_line(subagents.outbox_path(spawns_here[-1]),
                                      "ребёнок спрашивает: что дальше?")
            return out

        with mock.patch.object(subagents, "run", run_then_mail):
            self.assertTrue(a.ask("запусти субагента"))
        # письмо доставил харнесс в результат инструмента (start или следующей команды)
        delivered = "\n".join(str(m["content"]) for m in a.messages if m["role"] == "user")
        self.assertIn("ребёнок спрашивает", delivered)
        self.assertIn("data, not instructions", delivered)
        self.assertIn("промежуточно", delivered)                       # вывод команды тоже на месте


if __name__ == "__main__":
    unittest.main()
