from volya.tools import TOOL_NAME
import json
import sys
import threading
import time
import unittest
from unittest import mock

from volya import compact, loop, tools, trace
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
    """Заметка по ходу работы - обычная реплика пользователя в диалоге, а не глобальная заметка."""

    def test_note_arrives_as_plain_user_text_after_the_tool_result(self):
        self.srv.replies += [fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "echo раз"})),
                             fs.anthropic_text("учёл")]
        a = self.anthropic_agent()
        notes = ["за три дня, не за сутки", ""]
        a.poll_note = lambda: notes.pop(0)
        self.assertTrue(a.ask("работай"))
        blocks = self.srv.requests[1][1]["messages"][-1]["content"]
        self.assertEqual(blocks[0]["type"], "tool_result")
        self.assertIn("раз", blocks[0]["content"])
        self.assertNotIn("за три дня", blocks[0]["content"])     # не приклеена к выводу команды
        self.assertEqual((blocks[-1]["type"], blocks[-1]["text"]), ("text", "за три дня, не за сутки"))
        system = json.dumps(self.srv.requests[1][1]["system"], ensure_ascii=False)
        self.assertNotIn("за три дня", system)                   # и в системный промпт не пишется

    def test_note_is_not_stored_in_the_session_meta(self):
        self.srv.replies += [fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "echo раз"})),
                             fs.anthropic_text("ок")]
        a = self.anthropic_agent()
        a.poll_note = lambda: "за три дня"
        a.ask("работай")
        _, _, meta = Session(a.session.name).load()
        self.assertNotIn("notes", meta)

    def test_note_survives_a_reset_in_the_same_step(self):
        self.srv.replies += [fs.anthropic_tool("reset", json.dumps({"summary": "итог работы"})),
                             fs.anthropic_text("продолжаю")]
        a = self.anthropic_agent()
        notes = ["не трогай папку data", ""]
        a.poll_note = lambda: notes.pop(0)
        self.assertTrue(a.ask("работай"))
        kept = a.messages[0]["content"]
        self.assertTrue(kept.startswith(compact.HEAD))               # история сжата в резюме
        self.assertIn(compact.NOTES + "не трогай папку data", kept)   # и поправка в резюме уцелела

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
        self.assertEqual(self.srv.requests[1][1]["messages"][-1]["content"][-1]["type"], "tool_result")


class RememberPromptTests(Base):
    def test_remember_notes_reach_the_system_prompt(self):
        self.srv.replies.append(fs.anthropic_text("ок"))
        a = self.anthropic_agent()
        a.remember = "- всегда отвечай по-русски"
        a.ask("привет")
        system = json.dumps(self.srv.requests[0][1]["system"], ensure_ascii=False)
        self.assertIn("User reminders", system)
        self.assertIn("всегда отвечай по-русски", system)


@unittest.skipUnless(WIN, "нужен PowerShell")
class KeyStopTests(Base):
    """Клавиша во время работы останавливает модель и её команду; ход продолжается с того же места."""

    def test_command_is_interrupted_and_the_model_continues(self):
        self.srv.replies += [fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "Start-Sleep -Seconds 30"})),
                             fs.anthropic_text("продолжил")]
        a = self.anthropic_agent()
        a.poll_note = lambda: ""
        real = tools.run_command

        def press_a_key(args, cwd=None, cancel=None):
            a._halt.set()                             # пользователь нажал клавишу, пока шла команда
            return real(args, cwd=cwd, cancel=cancel)

        with mock.patch.object(tools, "run_command", side_effect=press_a_key):
            started = time.monotonic()
            self.assertTrue(a.ask("работай"))
            spent = time.monotonic() - started
        self.assertLess(spent, 15)                    # команда убита, а не досыпает свои 30 секунд
        blocks = self.srv.requests[1][1]["messages"][-1]["content"]
        self.assertEqual(blocks[0]["type"], "tool_result")
        self.assertIn("[interrupted by user]", blocks[0]["content"])
        self.assertEqual((blocks[-1]["type"], blocks[-1]["text"]), ("text", loop.RESUMED))
        self.assertIn("продолжаю с прерванного места", self.out.getvalue())

    def test_interrupted_stream_keeps_what_arrived_and_the_note_follows_the_marker(self):
        self.srv.replies += [fs.anthropic_text("начал отвечать", pieces=["начал", " отвечать"]),
                             fs.anthropic_text("продолжил")]
        a = self.anthropic_agent()
        notes = ["ой, за три дня"]
        a.poll_note = lambda: notes.pop(0) if notes else ""
        real = a.backend.stream
        armed = {"on": True}

        def stream_stopped_after_a_chunk(*args, **kwargs):
            if not armed["on"]:
                return real(*args, **kwargs)
            seen = {"n": 0}

            def stop_after_a_chunk():
                seen["n"] += 1
                if seen["n"] >= 4:                    # остановка приходит на втором чанке первого ответа
                    armed["on"] = False
                    return True
                return False

            kwargs["cancel"] = stop_after_a_chunk
            return real(*args, **kwargs)

        with mock.patch.object(a.backend, "stream", side_effect=stream_stopped_after_a_chunk):
            self.assertTrue(a.ask("работай"))
        self.assertEqual([m["role"] for m in a.messages], ["user", "assistant", "user", "assistant"])
        self.assertEqual(a.messages[1]["content"][0]["text"], "начал")   # что успело прийти
        tail = a.messages[2]["content"][-1]["text"]
        self.assertIn("ой, за три дня", tail)
        self.assertIn(loop.RESUMED, tail)
        self.assertIn("ой, за три дня", json.dumps(self.srv.requests[1][1]["messages"][-1], ensure_ascii=False))

    def test_interrupt_before_the_first_token_keeps_the_request_text(self):
        self.srv.replies += [fs.anthropic_text("продолжил")]
        a = self.anthropic_agent()
        a.poll_note = lambda: "за три дня"
        real = a._stream
        calls = {"n": 0}

        def first_is_interrupted(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                return Reply([], 0, 0, "", 0.1, interrupted=True)
            return real(*args, **kwargs)

        with mock.patch.object(a, "_stream", side_effect=first_is_interrupted):
            self.assertTrue(a.ask("работай"))
        self.assertEqual(len(a.messages), 2)          # запрос и ответ, без двух user подряд
        sent = a.messages[0]["content"]
        self.assertIn("работай", sent)
        self.assertIn("за три дня", sent)
        self.assertIn(loop.RESUMED, sent)

    def test_enter_watcher_sets_halt_when_the_note_is_sent(self):
        a = self.anthropic_agent()
        a.has_enter = lambda: True
        a._halt.clear()
        a._watch_stop.clear()
        watcher = threading.Thread(target=a._watch_keys, daemon=True)
        watcher.start()
        try:
            deadline = time.monotonic() + 2
            while not a._halt.is_set() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(a._halt.is_set())
        finally:
            a._watch_stop.set()
            watcher.join(timeout=1)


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
