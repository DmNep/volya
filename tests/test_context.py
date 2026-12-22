import json
import unittest
from pathlib import Path
from unittest import mock

from volya import commands, config, tools
from volya.tools import TOOL_NAME
from volya.backends import AnthropicBackend, OpenAIBackend, make
from volya.cli import App
from volya.config import BackendSpec

from . import fakeserver as fs
from .helpers import Base


class MeterWindowTests(Base):
    def test_meter_with_and_without_window(self):
        a = self.openai_agent()
        a.usage.update({"in": 300, "out": 20, "ctx": 250})
        a.backend.context = 1000
        self.assertIn("context 250/1000 tok 25%", a.meter())
        a.backend.context = 0
        self.assertIn("context 250 tok", a.meter())
        self.assertNotIn("%", a.meter())

    def test_speed_flag_adds_read_and_generation(self):
        from volya.backends import Reply
        a = self.openai_agent()
        a.last_reply = Reply(prompt_tps=1500, decode_tps=42)
        self.assertNotIn("read ", a.meter())
        a.show_speed = True
        text = a.meter()
        self.assertIn("read 1500 gen 42 tok/s", text)
        a.last_reply = Reply(prompt_tps=1500, decode_tps=42, tps_estimated=True)
        self.assertIn("read ~1500 gen ~42 tok/s", a.meter())   # оценка по времени, а не замер сервера
        a.last_reply = Reply(decode_tps=42)
        self.assertIn("gen 42 tok/s", a.meter())
        self.assertNotIn("read ", a.meter())


class WindowDiscoveryTests(Base):
    def be(self, model=""):
        return OpenAIBackend(self.srv.url + "/v1", model)

    def test_known_field_variants(self):
        for entry, expected in (({"id": "m", "max_model_len": 32768}, 32768),
                                ({"id": "m", "context_length": 8192}, 8192),
                                ({"id": "m", "meta": {"n_ctx": 4096}}, 4096),
                                ({"id": "m", "max_context_length": 2048}, 2048),
                                ({"id": "m", "context_window": 1000000}, 1000000),
                                ({"id": "m"}, 0)):
            self.srv.models = [entry]
            be = self.be()
            be.prepare()
            self.assertEqual((be.model, be.context), ("m", expected), entry)

    def test_override_beats_server(self):
        self.srv.models = [{"id": "m", "max_model_len": 524288}]
        be = make(BackendSpec("s", "openai", base_url=self.srv.url + "/v1", context=32768))
        be.prepare()
        self.assertEqual(be.context, 32768)

    def test_window_for_explicit_model_is_looked_up(self):
        self.srv.models = [{"id": "other", "max_model_len": 1}, {"id": "mine", "max_model_len": 777}]
        be = self.be("mine")
        be.prepare()
        self.assertEqual(be.context, 777)

    def test_unreachable_server_with_explicit_model_is_not_fatal(self):
        be = OpenAIBackend("http://127.0.0.1:1/v1", "mine")
        be.prepare()
        self.assertEqual(be.context, 0)

    def test_anthropic_default_and_config_window(self):
        self.assertEqual(AnthropicBackend("m", "k").context, 0)          # неизвестно, а не выдумано
        be = make(BackendSpec("a", "anthropic", model="m", api_key="k", context=1000000))
        self.assertEqual(be.context, 1000000)

    def test_config_reads_context_undo_autocompact(self):
        Path(self.tmp.name, "config.toml").write_text(
            'undo = true\nautocompact = 0.75\n[backend.s]\nkind = "openai"\nbase_url = "http://x/v1"\ncontext = 32768\n',
            encoding="utf-8")
        c = config.load()
        self.assertEqual((c.undo, c.autocompact, c.backends["s"].context), (True, 0.75, 32768))
        self.assertFalse(c.speed)
        Path(self.tmp.name, "config.toml").write_text("speed = true\n", encoding="utf-8")
        self.assertTrue(config.load().speed)

    def test_config_rejects_bad_autocompact(self):
        Path(self.tmp.name, "config.toml").write_text("autocompact = 1.5\n", encoding="utf-8")
        c = config.load()
        self.assertEqual(c.autocompact, 0.0)
        self.assertTrue(c.warnings)


class AutocompactTests(Base):
    def agent(self, ratio=0.5):
        a = self.openai_agent()
        a.backend.context = 100
        a.autocompact = ratio
        return a

    def run_turn(self, a, replies):
        self.srv.replies += replies
        with mock.patch.object(tools, "run_command", return_value="готово"):
            return a.ask("работай")

    def test_notice_goes_to_the_model_once(self):
        a = self.agent()
        self.run_turn(a, [fs.openai_tool(TOOL_NAME, '{"command": "x"}', "c1", usage=(60, 10)),
                          fs.openai_tool(TOOL_NAME, '{"command": "y"}', "c2", usage=(80, 10)),
                          fs.openai_text("конец", usage=(90, 5))])
        first = a.messages[2]["content"][0]["content"]
        second = a.messages[4]["content"][0]["content"]
        self.assertIn("volya: context is 70% full", first)
        self.assertIn("reset", first)
        self.assertNotIn("volya:", second)               # повторно не навязываем

    def test_disabled_by_default_and_below_threshold(self):
        a = self.agent(ratio=0)
        self.run_turn(a, [fs.openai_tool(TOOL_NAME, '{"command": "x"}', usage=(90, 5)), fs.openai_text("ок")])
        self.assertNotIn("volya:", a.messages[2]["content"][0]["content"])
        a2 = self.agent(ratio=0.95)
        self.run_turn(a2, [fs.openai_tool(TOOL_NAME, '{"command": "x"}', usage=(60, 5)), fs.openai_text("ок")])
        self.assertNotIn("volya:", a2.messages[2]["content"][0]["content"])

    def test_notice_again_after_reset(self):
        a = self.agent()
        self.run_turn(a, [fs.openai_tool(TOOL_NAME, '{"command": "x"}', "c1", usage=(70, 5)),
                          fs.openai_tool("reset", json.dumps({"summary": "итог"}), "c2", usage=(80, 5)),
                          fs.openai_tool(TOOL_NAME, '{"command": "y"}', "c3", usage=(75, 5)),
                          fs.openai_text("конец")])
        self.assertEqual(a.messages[0]["content"].splitlines()[1], "итог")
        self.assertIn("volya: context is", a.messages[2]["content"][0]["content"])   # после reset снова можно напомнить

    def test_hint_for_user_when_answer_ends_in_full_window(self):
        a = self.agent()
        self.srv.replies.append(fs.openai_text("ответ", usage=(70, 10)))
        a.ask("x")
        self.assertIn("/compact", self.out.getvalue())

    def test_no_hint_when_window_unknown(self):
        a = self.agent()
        a.backend.context = 0
        self.srv.replies.append(fs.openai_text("ответ", usage=(70, 10)))
        a.ask("x")
        self.assertNotIn("/compact", self.out.getvalue())


class CompactCommandTests(Base):
    def app(self):
        return App(config.load(), self.openai_agent(), self.console)

    def test_compact_makes_model_reset(self):
        app = self.app()
        app.agent.messages += [{"role": "user", "content": "старое"},
                               {"role": "assistant", "content": [{"type": "text", "text": "старый ответ"}]}]
        self.srv.replies += [fs.openai_tool("reset", json.dumps({"summary": "суть работы"})), fs.openai_text("сжато")]
        commands.dispatch(app, "/compact")
        self.assertEqual(app.agent.messages[0]["content"].splitlines()[1], "суть работы")
        self.assertEqual(len(app.agent.messages), 2)
        self.assertNotIn("не вызвала reset", self.out.getvalue())
        prompt_sent = self.srv.requests[0][1]["messages"][-1]["content"]
        self.assertIn("`reset`", prompt_sent)

    def test_compact_when_model_ignores_it(self):
        app = self.app()
        app.agent.messages.append({"role": "user", "content": "старое"})
        self.srv.replies.append(fs.openai_text("не буду"))
        commands.dispatch(app, "/compact")
        self.assertIn("не вызвала reset", self.out.getvalue())


class CacheMarkTests(Base):
    def be(self):
        return AnthropicBackend("m", "k", self.srv.url)

    def test_system_and_last_message_are_marked(self):
        history = [{"role": "user", "content": "первое"},
                   {"role": "assistant", "content": [{"type": "text", "text": "ответ"}]},
                   {"role": "user", "content": "второе"}]
        snapshot = json.dumps(history)
        self.srv.replies.append(fs.anthropic_text("ok"))
        self.be().stream("СИСТЕМА", history, tools.TOOLS)
        body = self.srv.requests[0][1]
        self.assertEqual(body["system"], [{"type": "text", "text": "СИСТЕМА", "cache_control": {"type": "ephemeral"}}])
        self.assertEqual(body["messages"][-1]["content"],
                         [{"type": "text", "text": "второе", "cache_control": {"type": "ephemeral"}}])
        self.assertEqual(body["messages"][0], {"role": "user", "content": "первое"})
        self.assertEqual(json.dumps(history), snapshot)                 # история агента не изменена

    def test_tool_result_block_is_marked(self):
        history = [{"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "a"},
            {"type": "tool_result", "tool_use_id": "t2", "content": "b"}]}]
        self.srv.replies.append(fs.anthropic_text("ok"))
        self.be().stream("s", history, tools.TOOLS)
        blocks = self.srv.requests[0][1]["messages"][-1]["content"]
        self.assertNotIn("cache_control", blocks[0])
        self.assertEqual(blocks[1]["cache_control"], {"type": "ephemeral"})

    def test_cache_can_be_disabled(self):
        be = self.be()
        be.cache = False
        self.srv.replies.append(fs.anthropic_text("ok"))
        be.stream("СИСТЕМА", [{"role": "user", "content": "x"}], tools.TOOLS)
        body = self.srv.requests[0][1]
        self.assertEqual(body["system"], "СИСТЕМА")
        self.assertEqual(body["messages"], [{"role": "user", "content": "x"}])


if __name__ == "__main__":
    unittest.main()
