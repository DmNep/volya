import json
import unittest
from unittest import mock

from volya.backends import AnthropicBackend, BackendError, OpenAIBackend, base, make
from volya.backends.base import Reply
from volya.backends.openai import to_openai
from volya.config import BackendSpec
from volya.tools import TOOLS
from volya.tools import TOOL_NAME

from . import fakeserver as fs
from .helpers import Base


class AnthropicTests(Base):
    def be(self):
        return AnthropicBackend("fake-model", "secret", self.srv.url)

    def test_text_stream_and_usage(self):
        self.srv.replies.append(fs.anthropic_text("Привет, мир", tin=42, tout=7, pieces=["Привет, ", "мир"]))
        got = []
        r = self.be().stream("sys", [{"role": "user", "content": "hi"}], TOOLS, on_text=got.append)
        self.assertEqual(got, ["Привет, ", "мир"])
        self.assertEqual(r.blocks, [{"type": "text", "text": "Привет, мир"}])
        self.assertEqual((r.tokens_in, r.tokens_out, r.stop_reason), (42, 7, "end_turn"))
        path, body, headers = self.srv.requests[0]
        self.assertEqual(path, "/v1/messages")
        self.assertTrue(body["stream"])
        self.assertEqual(body["system"][0]["text"], "sys")
        self.assertEqual({k.lower(): v for k, v in headers.items()}.get("x-api-key"), "secret")

    def test_tool_use_assembled_from_json_pieces(self):
        self.srv.replies.append(fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "echo привет"}), text="сейчас"))
        r = self.be().stream("s", [], TOOLS)
        self.assertEqual(r.blocks[0], {"type": "text", "text": "сейчас"})
        self.assertEqual(r.blocks[1]["input"], {"command": "echo привет"})
        self.assertEqual(r.blocks[1]["id"], "toolu_1")
        self.assertEqual(r.stop_reason, "tool_use")

    def test_invalid_tool_json_becomes_marker_not_empty_dict(self):
        self.srv.replies.append(fs.anthropic_tool(TOOL_NAME, '{"command": "echo'))
        r = self.be().stream("s", [], TOOLS)
        self.assertIn("_invalid_json", r.blocks[0]["input"])

    def test_http_errors(self):
        self.srv.replies.append(("error", 401, "bad key"))
        with self.assertRaises(BackendError) as cm:
            self.be().stream("s", [], TOOLS)
        self.assertEqual(cm.exception.status, 401)
        self.assertFalse(cm.exception.retryable)
        self.srv.replies.append(("error", 529, "overloaded"))
        with self.assertRaises(BackendError) as cm:
            self.be().stream("s", [], TOOLS)
        self.assertTrue(cm.exception.retryable)

    def test_error_event(self):
        self.srv.replies.append([{"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}])
        with self.assertRaises(BackendError) as cm:
            self.be().stream("s", [], TOOLS)
        self.assertTrue(cm.exception.retryable)

    def test_foreign_thinking_blocks_are_not_sent(self):
        self.srv.replies.append(fs.anthropic_text("ок"))
        messages = [
            {"role": "user", "content": "x"},
            {"role": "assistant", "content": [{"type": "thinking", "thinking": "секрет"},
                                               {"type": "text", "text": "ответ"}]},
            {"role": "user", "content": "дальше"},
        ]
        self.be().stream("s", messages, TOOLS)
        sent = self.srv.requests[0][1]["messages"]
        self.assertEqual(sent[1]["content"], [{"type": "text", "text": "ответ"}])
        self.assertEqual(messages[1]["content"][0]["type"], "thinking")   # исходная история не изменена

    def test_unreachable_server(self):
        be = AnthropicBackend("m", "k", "http://127.0.0.1:1")
        with self.assertRaises(BackendError) as cm:
            be.stream("s", [], TOOLS)
        self.assertTrue(cm.exception.retryable)

    def test_prepare_requires_key(self):
        with self.assertRaises(BackendError):
            AnthropicBackend("m", "").prepare()


class OpenAITests(Base):
    def be(self, model="fake-model"):
        return OpenAIBackend(self.srv.url + "/v1", model)

    def test_text_reasoning_usage(self):
        self.srv.replies.append(fs.openai_text("Готово", reasoning="думаю", usage=(30, 4)))
        think, text = [], []
        r = self.be().stream("sys", [{"role": "user", "content": "hi"}], TOOLS, on_text=text.append,
                             on_thinking=think.append)
        self.assertEqual((think, text), (["думаю"], ["Готово"]))
        self.assertEqual((r.tokens_in, r.tokens_out, r.stop_reason), (30, 4, "stop"))
        self.assertEqual((r.prompt_tps, r.decode_tps), (None, None))      # ответ мгновенный: и оценить не по чему
        self.assertFalse(r.tps_estimated)
        path, body, _ = self.srv.requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(body["messages"][0], {"role": "system", "content": "sys"})
        self.assertEqual(body["tools"][0]["function"]["name"], TOOL_NAME)

    def test_timings_are_read_and_generation_speed(self):
        self.srv.replies.append(fs.openai_text(
            "ок", usage=(100, 20),
            timings={"prompt_per_second": 1500.4, "predicted_per_second": 42.2, "prompt_n": 80}))
        r = self.be().stream("s", [], TOOLS)
        self.assertEqual((r.prompt_tps, r.decode_tps), (1500.4, 42.2))
        self.assertFalse(r.tps_estimated)                   # замер сервера, а не наша оценка

    def test_tool_call_arguments_in_chunks(self):
        self.srv.replies.append(fs.openai_tool(TOOL_NAME, json.dumps({"command": "Get-Date"})))
        r = self.be().stream("s", [], TOOLS)
        self.assertEqual(r.blocks, [{"type": "tool_use", "id": "call_1", "name": TOOL_NAME,
                                     "input": {"command": "Get-Date"}}])

    def test_reasoning_history_is_stored_and_replayed_with_tool_calls(self):
        self.srv.replies.append(fs.openai_tool(TOOL_NAME, json.dumps({"command": "Get-Date"}),
                                               reasoning="сначала подумаю"))
        be = self.be()
        be.reasoning_history = True
        messages = [{"role": "user", "content": "hi"}]
        r = be.stream("s", messages, TOOLS)
        self.assertEqual(r.blocks[0], {"type": "thinking", "thinking": "сначала подумаю"})
        self.assertEqual(r.blocks[1]["type"], "tool_use")
        messages += [
            {"role": "assistant", "content": r.blocks},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call_1", "content": "ok"}]},
        ]
        self.srv.replies.append(fs.openai_text("готово"))
        be.stream("s", messages, TOOLS)
        sent = self.srv.requests[1][1]["messages"]
        assistant = next(m for m in sent if m["role"] == "assistant")
        self.assertEqual(assistant["reasoning_content"], "сначала подумаю")
        self.assertIn("tool_calls", assistant)

    def test_reasoning_history_puts_an_empty_key_into_old_assistant_messages(self):
        self.srv.replies.append(fs.openai_text("ok"))
        be = self.be()
        be.reasoning_history = True
        be.stream("s", [{"role": "user", "content": "x"},
                        {"role": "assistant", "content": "старый ответ"},
                        {"role": "user", "content": "y"}], TOOLS)
        sent = self.srv.requests[0][1]["messages"]
        self.assertEqual(sent[2]["reasoning_content"], "")

    def test_azure_openai_gets_api_key_header_instead_of_bearer(self):
        azure = OpenAIBackend("https://my-resource.openai.azure.com/openai/v1", "m", "secret")
        self.assertEqual(azure._headers(), {"api-key": "secret"})
        self.assertEqual(OpenAIBackend("https://api.deepseek.com", "m", "secret")._headers(),
                         {"authorization": "Bearer secret"})
        self.assertEqual(OpenAIBackend("https://api.groq.com/openai/v1", "m", "")._headers(), {})

    def test_user_text_block_becomes_a_user_message_after_tool_results(self):
        messages = [
            {"role": "user", "content": "работай"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "c1", "name": "powershell",
                                               "input": {"command": "ls"}}]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "c1", "content": "file.txt"},
                {"type": "text", "text": "[user note, mid-task: не трогай папку data]"}]},
        ]
        out = to_openai("sys", messages)
        self.assertEqual([m["role"] for m in out], ["system", "user", "assistant", "tool", "user"])
        self.assertEqual(out[-1]["content"], "[user note, mid-task: не трогай папку data]")

    def test_invalid_arguments_marker(self):
        self.srv.replies.append(fs.openai_tool(TOOL_NAME, '{"command": "x'))
        r = self.be().stream("s", [], TOOLS)
        self.assertIn("_invalid_json", r.blocks[0]["input"])

    def test_usage_estimated_when_server_sends_none(self):
        self.srv.replies.append(fs.openai_text("abc" * 30, usage=None))
        r = self.be().stream("s", [{"role": "user", "content": "x" * 300}], TOOLS)
        self.assertGreater(r.tokens_in, 50)
        self.assertGreater(r.tokens_out, 10)

    def test_prepare_takes_first_model(self):
        self.srv.models = ["qwen-x", "other"]
        be = self.be(model="")
        be.prepare()
        self.assertEqual(be.model, "qwen-x")

    def test_prepare_unreachable(self):
        with self.assertRaises(BackendError):
            OpenAIBackend("http://127.0.0.1:1/v1", "").prepare()

    def test_conversion_of_history(self):
        history = [
            {"role": "user", "content": "сделай"},
            {"role": "assistant", "content": [
                {"type": "text", "text": "ок"},
                {"type": "tool_use", "id": "c1", "name": TOOL_NAME, "input": {"command": "ls"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "file.txt"}]},
        ]
        m = to_openai("SYS", history)
        self.assertEqual(m[0]["role"], "system")
        self.assertEqual(m[2]["tool_calls"][0]["function"]["arguments"], '{"command": "ls"}')
        self.assertEqual(m[2]["content"], "ок")
        self.assertEqual(m[3], {"role": "tool", "tool_call_id": "c1", "content": "file.txt"})
        self.assertNotIn("reasoning_content", m[2])             # без reasoning_history поле не добавляется


class clock_at:
    """Подставные часы: time() отдаёт заданные значения, потом держит последнее."""

    def __init__(self, *values):
        self.values = list(values)

    def time(self):
        return self.values.pop(0) if len(self.values) > 1 else self.values[0]


class EstimatedSpeedTests(Base):
    """Сервер не прислал timings: скорость чтения и генерации считаем по времени до первого чанка."""

    def test_speeds_are_estimated_from_ttft(self):
        r = Reply(tokens_in=1000, tokens_out=50, latency_s=3.0)
        base.fill_tps(r, 1.0)
        self.assertEqual((r.prompt_tps, r.decode_tps), (1000.0, 25.0))
        self.assertTrue(r.tps_estimated)

    def test_instant_reply_has_no_speeds(self):
        r = Reply(tokens_in=1000, tokens_out=50, latency_s=0.05)
        base.fill_tps(r, 0.01)
        self.assertEqual((r.prompt_tps, r.decode_tps), (None, None))
        self.assertFalse(r.tps_estimated)

    def test_reply_in_one_chunk_has_no_generation_speed(self):
        r = Reply(tokens_in=1000, tokens_out=50, latency_s=1.0)
        base.fill_tps(r, 0.99)                             # всё пришло одним куском в самом конце
        self.assertAlmostEqual(r.prompt_tps, 1000 / 0.99)
        self.assertIsNone(r.decode_tps)

    def test_server_speeds_win_and_estimated_tokens_give_nothing(self):
        r = Reply(tokens_in=1000, tokens_out=50, latency_s=3.0, prompt_tps=1500.0, decode_tps=42.0)
        base.fill_tps(r, 1.0)
        self.assertEqual((r.prompt_tps, r.decode_tps), (1500.0, 42.0))
        self.assertFalse(r.tps_estimated)
        r = Reply(tokens_in=300, tokens_out=100, latency_s=3.0, estimated=True)
        base.fill_tps(r, 1.0)                              # токены на глаз -> и скорости не показываем
        self.assertEqual((r.prompt_tps, r.decode_tps), (None, None))
        self.assertFalse(r.tps_estimated)

    def test_openai_backend_estimates_speeds_without_timings(self):
        self.srv.replies.append(fs.openai_text("ок", usage=(100, 20)))
        with mock.patch("volya.backends.openai.time", clock_at(0.0, 1.0, 3.0)):
            r = OpenAIBackend(self.srv.url + "/v1", "fake-model").stream("s", [], TOOLS)
        self.assertEqual((r.prompt_tps, r.decode_tps), (100.0, 10.0))
        self.assertTrue(r.tps_estimated)

    def test_anthropic_backend_estimates_speeds_without_timings(self):
        self.srv.replies.append(fs.anthropic_text("ок", tin=100, tout=20))
        with mock.patch("volya.backends.anthropic.time", clock_at(0.0, 1.0, 3.0)):
            r = AnthropicBackend("fake-model", "secret", self.srv.url).stream("s", [], TOOLS)
        self.assertEqual((r.prompt_tps, r.decode_tps), (100.0, 10.0))
        self.assertTrue(r.tps_estimated)


class CancelTests(Base):
    """Нажатие клавиши: stream отдаёт что успело прийти и не считает это обрывом потока."""

    def test_openai_cancel_mid_stream_keeps_the_text_so_far(self):
        self.srv.replies.append(fs.openai_text("раз два три"))
        calls = {"n": 0}

        def cancel():
            calls["n"] += 1
            return calls["n"] >= 3

        r = OpenAIBackend(self.srv.url + "/v1", "fake-model").stream(
            "s", [{"role": "user", "content": "hi"}], TOOLS, cancel=cancel)
        self.assertTrue(r.interrupted)
        self.assertEqual([b["type"] for b in r.blocks], ["text"])
        self.assertEqual(r.blocks[0]["text"], "раз два три")

    def test_openai_cancel_before_any_chunk_is_not_a_cut_stream(self):
        self.srv.replies.append(fs.openai_text("ок"))
        r = OpenAIBackend(self.srv.url + "/v1", "m").stream("s", [], TOOLS, cancel=lambda: True)
        self.assertTrue(r.interrupted)
        self.assertEqual(r.blocks, [])

    def test_anthropic_cancel_drops_a_half_written_tool_call(self):
        self.srv.replies.append(fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "Get-Date"})))
        calls = {"n": 0}

        def cancel():
            calls["n"] += 1
            return calls["n"] >= 4

        be = AnthropicBackend("fake-model", "secret", self.srv.url)
        r = be.stream("s", [{"role": "user", "content": "hi"}], TOOLS, cancel=cancel)
        self.assertTrue(r.interrupted)
        self.assertEqual(r.blocks, [])                # недописанный вызов инструмента не отдаём


class ParseArgsTests(unittest.TestCase):
    def test_safe_repairs(self):
        from volya.backends.base import parse_args
        self.assertEqual(parse_args('```json\n{"command": "ls"}\n```'), {"command": "ls"})
        self.assertEqual(parse_args('{"command": "ls", }'), {"command": "ls"})
        self.assertEqual(parse_args(""), {})

    def test_truncated_command_is_never_completed(self):
        from volya.backends.base import parse_args
        for raw in ('{"command": "Remove-Item C:\\\\data\\\\old', '{"command": "ls"', "[1, 2]", "nonsense"):
            self.assertIn("_invalid_json", parse_args(raw), raw)


class FactoryTests(unittest.TestCase):
    def test_make_kinds(self):
        a = make(BackendSpec("a", "anthropic", model="m", api_key="k"))
        self.assertIsInstance(a, AnthropicBackend)
        o = make(BackendSpec("o", "openai", base_url="http://x/v1"))
        self.assertIsInstance(o, OpenAIBackend)
        with self.assertRaises(BackendError):
            make(BackendSpec("o", "openai"))
        with self.assertRaises(BackendError):
            make(BackendSpec("z", "weird"))


if __name__ == "__main__":
    unittest.main()
