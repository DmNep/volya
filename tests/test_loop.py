from volya.tools import TOOL_NAME
import json
import sys
import unittest
from unittest import mock

from volya import compact, loop, trace
from volya.backends import BackendError, Reply
from volya.loop import Agent
from volya.session import Session

from . import fakeserver as fs
from .helpers import Base

WIN = sys.platform == "win32"


@unittest.skipUnless(WIN, "нужен PowerShell")
class LoopTests(Base):
    def test_tool_call_then_answer(self):
        self.srv.replies += [
            fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "echo привет"})),
            fs.anthropic_text("Готово"),
        ]
        a = self.anthropic_agent()
        self.assertTrue(a.ask("скажи привет"))
        roles = [m["role"] for m in a.messages]
        self.assertEqual(roles, ["user", "assistant", "user", "assistant"])
        result = a.messages[2]["content"][0]
        self.assertEqual(result["tool_use_id"], "toolu_1")
        self.assertIn("привет", result["content"])
        self.assertIn("[exit 0]", result["content"])
        self.assertIn("[context", result["content"])          # счётчик дописан к результату
        self.assertIn("$ echo привет", self.out.getvalue())
        self.assertIn("Готово", self.out.getvalue())
        # вторая отправка содержит результат инструмента
        second = self.srv.requests[1][1]["messages"]
        self.assertEqual(second[-1]["content"][0]["type"], "tool_result")

    def test_thinking_trace_is_off_by_default_and_on_with_flag(self):
        self.srv.replies.append(fs.anthropic_text("ок", thinking="думаю горазда"))
        a = self.anthropic_agent()
        a.ask("hi")
        path = trace.path_for(a.session.name)
        self.assertTrue(path.exists())          # после первого вызова trace уже есть (даже без thinking)
        kinds = [json.loads(x)["t"] for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        self.assertNotIn("thinking", kinds)                  # по умолчанию не пишется
        a.trace_thinking = True
        self.srv.replies.append(fs.anthropic_text("ок", thinking="думаю горазда"))
        a.ask("hi")
        lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
        think = [e for e in lines if e["t"] == "thinking"]
        self.assertEqual(len(think), 1)
        self.assertEqual(think[0]["text"], "думаю горазда")
        self.assertIn("думаю горазда", self.out.getvalue())   # в консоль всё равно показывается

    def test_max_steps_stops_the_turn(self):
        self.srv.replies += [fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "echo раз"}), tid="t1"),
                             fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "echo два"}), tid="t2"),
                             fs.anthropic_text("не должно прийти")]
        a = self.anthropic_agent()
        a.max_steps = 2
        a.ask("задача")
        self.assertIn("[остановлено: 2", self.out.getvalue())
        self.assertNotIn("не должно прийти", self.out.getvalue())
        self.assertEqual(len(self.srv.requests), 2)          # третьяго вызова не было

    def test_session_saved_and_loadable(self):
        self.srv.replies.append(fs.anthropic_text("ok", tin=11, tout=3))
        a = self.anthropic_agent()
        a.ask("hi")
        messages, usage, meta = a.session.load()
        self.assertEqual(messages[0]["content"], "hi")
        self.assertEqual((usage["in"], usage["out"]), (11, 3))

    def test_reset_replaces_history(self):
        self.srv.replies += [
            fs.anthropic_tool("reset", json.dumps({"summary": "сделано А и Б"})),
            fs.anthropic_text("продолжаю"),
        ]
        a = self.anthropic_agent()
        a.ask("долгая задача")
        self.assertEqual(a.messages[0]["content"].splitlines()[1], "сделано А и Б")
        self.assertEqual(a.messages[-1]["role"], "assistant")
        self.assertEqual(len(a.messages), 2)

    def test_bad_arguments_are_reported_to_the_model(self):
        self.srv.replies += [fs.anthropic_tool(TOOL_NAME, '{"command": "echo'), fs.anthropic_text("понял")]
        a = self.anthropic_agent()
        a.ask("x")
        self.assertIn("[error", a.messages[2]["content"][0]["content"])
        self.assertIn("command", a.messages[2]["content"][0]["content"])

    def test_unknown_tool(self):
        self.srv.replies += [fs.anthropic_tool("fly", "{}"), fs.anthropic_text("ладно")]
        a = self.anthropic_agent()
        a.ask("x")
        self.assertIn("unknown tool fly", a.messages[2]["content"][0]["content"])

    def test_openai_backend_full_cycle(self):
        self.srv.replies += [
            fs.openai_tool(TOOL_NAME, json.dumps({"command": "echo ok"})),
            fs.openai_text("все хорошо", reasoning="проверю"),
        ]
        a = self.openai_agent()
        self.assertTrue(a.ask("проверь"))
        self.assertEqual(a.messages[-1]["content"], [{"type": "text", "text": "все хорошо"}])
        second = self.srv.requests[1][1]["messages"]
        self.assertEqual(second[-1]["role"], "tool")


@unittest.skipUnless(WIN, "нужен PowerShell")
class NoteTests(Base):
    def test_note_reaches_the_model_with_the_next_step(self):
        self.srv.replies += [fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "echo раз"})),
                             fs.anthropic_text("учёл")]
        a = self.anthropic_agent()
        notes = ["не трогай папку data", ""]
        a.poll_note = lambda: notes.pop(0)
        self.assertTrue(a.ask("работай"))
        blocks = self.srv.requests[1][1]["messages"][-1]["content"]
        self.assertEqual(blocks[0]["type"], "tool_result")
        self.assertIn("раз", blocks[0]["content"])
        self.assertNotIn("user note", blocks[0]["content"])       # заметка не приклеена к выводу команды
        self.assertEqual(blocks[-1]["type"], "text")
        self.assertEqual(blocks[-1]["text"], "[user note, mid-task: не трогай папку data]")

    def test_note_survives_a_reset_in_the_same_step(self):
        self.srv.replies += [fs.anthropic_tool("reset", json.dumps({"summary": "итог работы"})),
                             fs.anthropic_text("продолжаю")]
        a = self.anthropic_agent()
        notes = ["не трогай папку data", ""]
        a.poll_note = lambda: notes.pop(0)
        self.assertTrue(a.ask("работай"))
        self.assertTrue(a.messages[0]["content"].startswith(compact.HEAD))    # история сжата в резюме
        self.assertEqual(a.notes, ["не трогай папку data"])                  # а заметка ушла в системный промпт
        sent = json.dumps(self.srv.requests[1][1], ensure_ascii=False)
        self.assertIn("- не трогай папку data", sent)                          # её видит следующий запрос

    def test_note_text_goes_to_the_trace(self):
        self.srv.replies += [fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "echo раз"})),
                             fs.anthropic_text("учёл")]
        a = self.anthropic_agent()
        a.poll_note = lambda: "не трогай папку data"
        a.ask("работай")
        path = trace.path_for(a.session.name)
        self.assertIn("не трогай папку data", path.read_text(encoding="utf-8"))

    def test_no_note_changes_nothing(self):
        self.srv.replies += [fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "echo раз"})),
                             fs.anthropic_text("ок")]
        a = self.anthropic_agent()
        a.poll_note = lambda: ""
        a.ask("работай")
        self.assertNotIn("user note", json.dumps(self.srv.requests[1][1]["messages"], ensure_ascii=False))


@unittest.skipUnless(WIN, "нужен PowerShell")
class SessionNoteTests(Base):
    """Заметка по ходу работы - полноценная реплика: в шаге и в системном промпте до конца сессии."""

    def test_note_goes_into_the_system_prompt_and_survives_reset(self):
        self.srv.replies += [fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "echo раз"})),
                             fs.anthropic_tool("reset", json.dumps({"summary": "итог"})),
                             fs.anthropic_text("ок")]
        a = self.anthropic_agent()
        notes = ["не трогай папку data", ""]
        a.poll_note = lambda: notes.pop(0)
        self.assertTrue(a.ask("работай"))
        self.assertEqual(a.notes, ["не трогай папку data"])
        self.assertIn("- не трогай папку data", json.dumps(self.srv.requests[1][1], ensure_ascii=False))
        # после reset история сжата, а заметка всё ещё в системном промпте следующего запроса
        self.assertTrue(a.messages[0]["content"].startswith(compact.HEAD))
        self.assertIn("- не трогай папку data", json.dumps(self.srv.requests[2][1], ensure_ascii=False))

    def test_duplicate_note_is_not_added_twice(self):
        self.srv.replies += [fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "echo раз"})),
                             fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "echo два"})),
                             fs.anthropic_text("ок")]
        a = self.anthropic_agent()
        notes = ["не трогай data", "не трогай data"]
        a.poll_note = lambda: notes.pop(0) if notes else ""
        a.ask("работай")
        self.assertEqual(a.notes, ["не трогай data"])
        self.assertIn("уже есть", self.out.getvalue())

    def test_notes_are_capped_and_long_ones_are_cut(self):
        self.srv.replies += [fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "echo раз"})),
                             fs.anthropic_text("ок")]
        a = self.anthropic_agent()
        a.notes = [f"заметка {i}" for i in range(loop.MAX_NOTES)]
        a.poll_note = lambda: "я" * 5000
        a.ask("работай")
        self.assertEqual(len(a.notes), loop.MAX_NOTES)             # сверх предела не добавляем
        self.assertIn("заметок уже", self.out.getvalue())
        a.notes = []
        self.srv.replies += [fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "echo раз"})),
                             fs.anthropic_text("ок")]
        a.ask("ещё раз")
        self.assertEqual(len(a.notes[0]), loop.MAX_NOTE_CHARS)     # длинная режется до предела

    def test_notes_live_in_the_session_and_come_back_on_resume(self):
        self.srv.replies += [fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "echo раз"})),
                             fs.anthropic_text("ок")]
        a = self.anthropic_agent()
        a.poll_note = lambda: "не трогай папку data"
        a.ask("работай")
        messages, usage, meta = Session(a.session.name).load()
        self.assertEqual(meta.get("notes"), ["не трогай папку data"])
        b = self.anthropic_agent()
        b.restore(messages, usage, meta)
        self.assertEqual(b.notes, ["не трогай папку data"])

    def test_remember_notes_reach_the_system_prompt(self):
        self.srv.replies.append(fs.anthropic_text("ок"))
        a = self.anthropic_agent()
        a.remember = "- всегда отвечай по-русски"
        a.ask("привет")
        system = json.dumps(self.srv.requests[0][1]["system"], ensure_ascii=False)
        self.assertIn("User reminders", system)
        self.assertIn("всегда отвечай по-русски", system)


class FailureTests(Base):
    def test_server_error_keeps_history_valid(self):
        self.srv.replies.append(("error", 500, "boom"))
        a = self.anthropic_agent()
        self.assertFalse(a.ask("x"))
        self.assertIn("[ошибка]", self.out.getvalue())
        self.assertEqual(a.messages, [{"role": "user", "content": "x"}])

    def test_interrupt_is_handled(self):
        class Stub:
            model = "m"

            def stream(self, *a, **k):
                raise KeyboardInterrupt

        a = Agent(Stub(), self.console, Session())
        self.assertFalse(a.ask("x"))
        self.assertIn("[прервано]", self.out.getvalue())
        self.assertEqual(len(a.messages), 1)

    def test_repair_drops_dangling_tool_use(self):
        a = self.anthropic_agent()
        a.messages = [{"role": "user", "content": "x"},
                      {"role": "assistant", "content": [{"type": "tool_use", "id": "1", "name": TOOL_NAME,
                                                         "input": {"command": "ls"}}]}]
        a.repair()
        self.assertEqual(len(a.messages), 1)

    def test_empty_reply_is_not_stored(self):
        self.srv.replies.append(fs.anthropic_text("", tin=1, tout=0)[:1] + [{"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 0}}])
        a = self.anthropic_agent()
        a.ask("x")
        self.assertIn("пустой ответ", self.out.getvalue())
        self.assertEqual(len(a.messages), 1)

    def test_meter_cost(self):
        a = self.anthropic_agent()
        a.price = (3.0, 15.0)
        a.usage.update({"in": 1_000_000, "out": 100_000, "ctx": 5})
        self.assertIn("$4.500", a.meter())

    def test_meter_hides_zero_cost(self):
        a = self.anthropic_agent()
        a.usage.update({"in": 100, "out": 10, "ctx": 5})
        self.assertNotIn("$", a.meter())
        a.price = (3.0, 15.0)
        self.assertIn("$0.000", a.meter())          # цена задана, но сумма ещё мала: уже показываем

    def test_meter_counts_each_reply(self):
        clock = [1000.0]
        calls = {"n": 0}

        class Stub:
            model = "m"

            def stream(self, *a, **k):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise BackendError("later", status=503, retryable=True)
                clock[0] += 4 if calls["n"] == 2 else 2
                if calls["n"] == 2:
                    return Reply([{"type": "tool_use", "id": "1", "name": "nope", "input": {}}],
                                 10, 2, "tool_use", 4)
                return Reply([{"type": "text", "text": "готово"}], 20, 3, "end_turn", 2)

        a = Agent(Stub(), self.console, Session())
        a.sleep = lambda s: clock.__setitem__(0, clock[0] + s)
        with mock.patch("volya.loop.time.time", lambda: clock[0]):
            self.assertIn("| 0s]", a.meter())
            a.ask("x")
            tool = next(b["content"] for m in a.messages if m["role"] == "user" and isinstance(m["content"], list)
                        for b in m["content"] if b["type"] == "tool_result")
            self.assertIn("| 5s]", tool)            # 1 с паузы повтора и 4 с ответа с командой
            self.assertIn("| 2s]", a.meter())       # второй ответ со своего нуля
            clock[0] += 100
            self.assertIn("| 2s]", a.meter())       # пауза у приглашения не прибавляется


if __name__ == "__main__":
    unittest.main()
