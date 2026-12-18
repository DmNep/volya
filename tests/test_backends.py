import json
import unittest

from volya.backends import AnthropicBackend, BackendError, OpenAIBackend, make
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
        self.assertEqual((r.prompt_tps, r.decode_tps), (None, None))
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

    def test_tool_call_arguments_in_chunks(self):
        self.srv.replies.append(fs.openai_tool(TOOL_NAME, json.dumps({"command": "Get-Date"})))
        r = self.be().stream("s", [], TOOLS)
        self.assertEqual(r.blocks, [{"type": "tool_use", "id": "call_1", "name": TOOL_NAME,
                                     "input": {"command": "Get-Date"}}])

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
