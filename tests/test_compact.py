"""Сжатие контекста и починки, найденные разбором кода: reset, переполнение, откат, сессии, pipe."""
import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

from volya import cli, commands, compact, config, tools, winproc
from volya.tools import TOOL_NAME
from volya.backends import AnthropicBackend
from volya.cli import App
from volya.session import Session, clean_name
from volya.shadow import Shadow, ShadowError

from . import fakeserver as fs
from .helpers import Base

OVERFLOW = ("error", 400, '{"error": {"message": "request exceeds the context window: prompt (40030 tokens)"}}')


def reset_call(summary, call_id="r"):
    return fs.openai_tool("reset", json.dumps({"summary": summary}), call_id)


class PureTests(unittest.TestCase):
    def test_damaged_words(self):
        history = [{"role": "user", "content": "Номенклатура и склад, а в логе уже Ост?тки"}]
        self.assertEqual(compact.damaged("Ном?нклатура и скл\ufffdд", history), ["Ном?нклатура", "скл\ufffdд"])
        fine = "Номенклатура? Да. http://x/page?id=1 a?b:c x ? y; Ост?тки из лога"
        self.assertEqual(compact.damaged(fine, history), [])

    def test_shrink_keeps_pairs_and_original(self):
        history = [{"role": "user", "content": "задача"}]
        for i in range(8):
            history += [{"role": "assistant", "content": [{"type": "tool_use", "id": str(i), "name": TOOL_NAME,
                                                           "input": {"command": "к" * 5000}}]},
                        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": str(i),
                                                      "content": "в" * 5000}]}]
        before = json.dumps(history)
        small = compact.shrink(history, compact.LEVELS[-1])
        self.assertEqual(json.dumps(history), before)
        self.assertEqual(small[0]["content"], "задача")
        self.assertEqual(len(small), 1 + 2 * compact.KEEP_UNITS)
        self.assertLess(len(json.dumps(small, ensure_ascii=False)), 4000)
        for call, result in zip(small[1::2], small[2::2]):
            self.assertEqual(call["content"][0]["id"], result["content"][0]["tool_use_id"])

    def test_notes_are_carried_by_the_summary_and_do_not_break_the_request(self):
        history = [{"role": "user", "content": "почини склад"}]
        msg = compact.summary_message("итог", compact.last_request(history), ["$ x\ny"], ["не трогай tests/"])
        self.assertIn(compact.NOTES + "не трогай tests/", msg["content"])
        self.assertTrue(msg["content"].endswith(compact.TAIL))     # заметки перед "продолжай", а не после
        self.assertEqual(compact.last_request([msg]), "почини склад")

    def test_request_survives_repeated_resets(self):
        history = [{"role": "user", "content": "почини склад"}]
        for n in range(3):
            history = [compact.summary_message(f"итог {n}", compact.last_request(history), ["$ x\ny"])]
        history.append({"role": "user", "content": compact.COMPACT_PROMPT})
        self.assertEqual(compact.last_request(history), "почини склад")

    def test_thinking_blocks_are_cut_by_compaction(self):
        history = [{"role": "user", "content": "задача"},
                   {"role": "assistant", "content": [{"type": "thinking", "thinking": "д" * 500},
                                                     {"type": "text", "text": "ответ"}]}]
        small = compact.shrink(history, (100, False))
        thinking = small[1]["content"][0]["thinking"]
        self.assertIn("cut", thinking)
        self.assertLess(len(thinking), 500)
        self.assertEqual(history[1]["content"][0]["thinking"], "д" * 500)   # исходник не изменён


class ResetTests(Base):
    def run_ask(self, a, replies, text="почини склад", output="ВЫВОД-КОМАНДЫ"):
        self.srv.replies += replies
        with mock.patch.object(tools, "run_command", return_value=output):
            return a.ask(text)

    def test_output_next_to_reset_is_not_lost(self):
        a = self.openai_agent()
        both = fs.openai_tool(TOOL_NAME, '{"command": "Get-Stock"}', "c1")
        second = fs.openai_tool("reset", json.dumps({"summary": "итог"}), "c2")
        for event in second[:2]:                       # два вызова в одном ответе
            event["choices"][0]["delta"]["tool_calls"][0]["index"] = 1
        both[2:2] = second[:2]
        self.run_ask(a, [both, fs.openai_text("готово")])
        sent = self.srv.requests[1][1]["messages"][-1]["content"]
        for part in ("итог", "почини склад", "Get-Stock", "ВЫВОД-КОМАНДЫ"):
            self.assertIn(part, sent)

    def test_damaged_summary_refused_once(self):
        a = self.openai_agent()
        self.run_ask(a, [reset_call("Ном?нклатура", "r1"), reset_call("Номенклатура", "r2"), fs.openai_text("ок")])
        self.assertIn("reset refused", json.dumps(self.srv.requests[1][1]))
        self.assertIn("Номенклатура", a.messages[0]["content"])
        self.assertNotIn("Ном?нклатура", a.messages[0]["content"])

    def test_stubborn_model_is_not_looped(self):
        a = self.openai_agent()
        self.run_ask(a, [reset_call("Ном?нклатура", "r1"), reset_call("Ном?нклатура", "r2"), fs.openai_text("ок")])
        self.assertIn("Ном?нклатура", a.messages[0]["content"])

    def test_overflow_is_recovered_and_task_continues(self):
        a = self.openai_agent()
        self.srv.replies += [fs.openai_tool(TOOL_NAME, '{"command": "Get-Big"}'), OVERFLOW,
                             reset_call("прочитал большой файл"), fs.openai_text("доделал")]
        with mock.patch.object(tools, "run_command", return_value="ы" * 15000):
            self.assertTrue(a.ask("разбери файл"))
        retry = self.srv.requests[2][1]["messages"]
        self.assertLess(len(json.dumps(retry, ensure_ascii=False)), 8000)        # не тот же большой запрос
        self.assertIn("прочитал большой файл", a.messages[0]["content"])
        self.assertIn("разбери файл", a.messages[0]["content"])
        self.assertEqual(a.messages[-1]["content"][0]["text"], "доделал")

    def test_overflow_twice_cuts_harder_then_gives_up_keeping_history(self):
        a = self.openai_agent()
        a.messages += [{"role": "user", "content": "старое"},
                       {"role": "assistant", "content": [{"type": "text", "text": "ответ"}]}]
        self.srv.replies += [OVERFLOW] * (1 + len(compact.LEVELS))
        self.assertFalse(a.ask("новое"))
        self.assertEqual(len(self.srv.requests), 1 + len(compact.LEVELS))
        self.assertEqual(len(a.messages), 3)
        self.assertIn("/new", self.out.getvalue())

    def test_big_fresh_output_triggers_the_notice_early(self):
        a = self.openai_agent()
        a.backend.context, a.autocompact = 10000, 0.75
        self.srv.replies += [fs.openai_tool(TOOL_NAME, '{"command": "x"}', usage=(4000, 10)), fs.openai_text("ок")]
        with mock.patch.object(tools, "run_command", return_value="д" * 15000):
            a.ask("x")
        self.assertIn("volya: context is", json.dumps(self.srv.requests[1][1], ensure_ascii=False))

    def test_automatic_threshold(self):
        a = self.openai_agent()
        a.autocompact = None
        for window, expected in ((0, 0.0), (32768, 0.75), (8192, 0.5), (262144, 0.8)):
            a.backend.context = window
            self.assertAlmostEqual(a.threshold(), expected, msg=window)

    def test_old_outputs_cut_when_model_ignores_the_notice(self):
        a = self.openai_agent()
        a.backend.context, a.autocompact = 100, 0.5
        self.srv.replies += [fs.openai_tool(TOOL_NAME, '{"command": "x"}', f"c{i}", usage=(95, 1)) for i in range(4)]
        self.srv.replies.append(fs.openai_text("всё"))
        with mock.patch.object(tools, "run_command", return_value="д" * 5000):
            a.ask("x")
        results = [m["content"][0]["content"] for m in a.messages if isinstance(m["content"], list)
                   and m["content"][0]["type"] == "tool_result"]
        self.assertIn("cut", results[0])
        self.assertGreater(len(results[-1]), 5000)
        self.assertEqual(len(Session(a.session.name).load()[0]), len(a.messages))


class AnthropicWindowTests(Base):
    def test_window_unknown_when_api_does_not_say(self):
        be = AnthropicBackend("m", "k", self.srv.url)
        be.prepare()
        self.assertEqual(be.context, 0)

    def test_window_from_models_api(self):
        be = AnthropicBackend("m", "k", self.srv.url)
        with mock.patch("urllib.request.urlopen") as opened:
            opened.return_value.__enter__.return_value.read.return_value = b'{"max_input_tokens": 1000000}'
            be.prepare()
        self.assertEqual(be.context, 1000000)


@unittest.skipUnless(shutil.which("git"), "нужен git")
class UndoTests(Base):
    def setUp(self):
        super().setUp()
        self.work = Path(self.tmp.name) / "work"
        self.work.mkdir()
        (self.work / "old.txt").write_text("строка\n" * 20, encoding="utf-8")
        (self.work / "empty").mkdir()
        old = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, old)

    def names(self):
        return sorted(p.relative_to(self.work).as_posix() for p in self.work.rglob("*"))

    def test_rename_and_new_folders_are_undone(self):
        sh = Shadow()
        sh.snapshot(0)
        (self.work / "old.txt").rename(self.work / "new.txt")
        (self.work / "a" / "b").mkdir(parents=True)
        (self.work / "a" / "b" / "x").write_text("x")
        (self.work / "empty" / "y").write_text("y")
        sh.restore_last()
        self.assertEqual(self.names(), ["empty", "old.txt"])       # прежняя пустая папка на месте

    def agent(self, name="работа"):
        a = self.openai_agent()
        a.session = Session(name)
        a.shadow = Shadow()
        return a

    def turn(self, a, file):
        self.srv.replies.append(fs.openai_text("ок", usage=(500, 5)))
        a.ask(f"создай {file}")
        (self.work / file).write_text("x")

    def test_undo_survives_restart_and_restores_meter(self):
        a = self.agent()
        self.turn(a, "one")
        self.turn(a, "two")
        b = self.agent()
        b.restore(*Session("работа").load()[:2])
        text, _, _ = b.undo_turn()
        self.assertEqual(text, "создай two")
        self.assertEqual((len(b.messages), b.usage["ctx"]), (2, 505))
        self.assertNotIn("two", self.names())

    def test_other_sessions_work_is_not_undone(self):
        a = self.agent("первая")
        self.turn(a, "one")
        self.turn(self.agent("вторая"), "two")
        with self.assertRaises(ShadowError):
            a.undo_turn()
        self.assertIn("two", self.names())

    def test_cwd_command_moves_undo(self):
        a = self.agent()
        app = App(config.load(), a, self.console)
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        commands.dispatch(app, f"/cwd {other}")
        self.assertEqual(a.shadow.workdir, other.resolve())
        commands.dispatch(app, f"/cwd {Path(other.anchor)}")
        self.assertIsNone(a.shadow)
        commands.dispatch(app, f"/cwd {self.work}")
        self.assertEqual(a.shadow.workdir, self.work.resolve())


class SessionSafetyTests(Base):
    def test_device_names(self):
        for name in ("nul", "CON", "com1", "lpt9.txt"):
            self.assertTrue(clean_name(name).startswith("_"), name)
        self.assertEqual(clean_name("console"), "console")

    def test_write_error_is_reported_and_nothing_is_lost(self):
        a = self.openai_agent()
        self.srv.replies.append(fs.openai_text("ответ"))
        real = open

        def broken(path, mode="r", *args, **kw):
            if str(path) == str(a.session.path) and "a" in mode:
                raise OSError("диск полон")
            return real(path, mode, *args, **kw)

        with mock.patch("builtins.open", broken):
            self.assertTrue(a.ask("вопрос"))
        self.assertEqual(self.out.getvalue().count("не сохраняется"), 1)
        a.save()
        self.assertEqual(len(Session(a.session.name).load()[0]), 2)

    def test_continue_warns_about_other_folder(self):
        os.environ["VOLYA_BASE_URL"] = self.srv.url + "/v1"
        s = Session("далеко")
        s.sync([{"role": "user", "content": "x"}], {"in": 0, "out": 0, "ctx": 0}, {"cwd": "Z:\\не\\здесь"})
        self.srv.replies.append(fs.openai_text("ок"))
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli.main(["-s", "далеко", "-p", "y"])
        self.assertIn("создана в папке Z:", buf.getvalue())


@unittest.skipUnless(sys.platform == "win32", "PowerShell")
class PipeTests(unittest.TestCase):
    def test_cyrillic_survives_pipe_to_a_program(self):
        command = f"'привет' | & '{sys.executable}' -c 'import sys; print(sys.stdin.buffer.read().hex())'"
        self.assertIn("привет".encode("utf-8").hex(), winproc.run_powershell(command, timeout=60))


class CarriedNotesTests(unittest.TestCase):
    def test_meter_and_reset_request_are_not_carried(self):
        out = ("файл найден\n[exit 0]\n[context 18926/32768 tok 57% | total in 92098 out 4862 | $0.012 | 1464s]"
               "\n[volya: context is 77% full. Call `reset` now with a summary of everything worth keeping.]")
        calls = [{"type": "tool_use", "id": "1", "name": TOOL_NAME, "input": {"command": "dir"}}]
        step, = compact.steps_of(calls, [{"type": "tool_result", "tool_use_id": "1", "content": out}], 6000)
        self.assertEqual(step, "$ dir\nфайл найден\n[exit 0]")


if __name__ == "__main__":
    unittest.main()
