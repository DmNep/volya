"""Веха 0.4: профили, размышления в тегах, трассировка, probe, эвалы."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from evals.__main__ import run_task, summary
from evals.tasks import CSV_SOUTH, TASKS
from volya import commands, config, probe, profiles, tools, trace
from volya.tools import TOOL_NAME
from volya.backends import AnthropicBackend, OpenAIBackend, make
from volya.backends.base import ThinkSplitter
from volya.cli import App, build_agent
from volya.session import Session

from . import fakeserver as fs
from .helpers import Base


class FamilyTests(unittest.TestCase):
    def test_families(self):
        for model, fam in (("claude-sonnet-5-5", "claude"), ("qwen4-35b-a3b-unsloth-ud-q4_k_xl", "qwen"),
                           ("Qwen/Qwen3.8-27B", "qwen"), ("deepseek-v4.1-flash", "deepseek"), ("GLM-5.3-Flash", "glm"),
                           ("gpt-6-astra", "gpt"), ("gemini-4-carbon", "gemini"), ("meta-llama/Llama-4", "llama"),
                           ("devstral-small", "mistral"), ("gemma-4", "gemma"), ("something-new", "default")):
            self.assertEqual(profiles.family(model)[0], fam, model)

    def test_behaviour_by_family(self):
        self.assertTrue(profiles.resolve("claude-opus-5-5")[1]["cache"])
        self.assertTrue(profiles.resolve("qwen4")[1]["think_tags"])
        self.assertEqual(profiles.resolve("gpt-6")[1]["max_tokens_field"], "max_completion_tokens")
        self.assertEqual(profiles.resolve("o3-mini")[1]["max_tokens_field"], "max_completion_tokens")
        self.assertEqual(profiles.resolve("gpt-oss-20b")[1]["max_tokens_field"], "max_tokens")
        self.assertEqual(profiles.resolve("unknown")[1], profiles.DEFAULTS)

    def test_layers(self):
        _, v = profiles.resolve("qwen4-35b", {"qwen*": {"max_tokens": 4000, "temperature": 0.2}},
                                {"max_tokens": 1000})
        self.assertEqual((v["max_tokens"], v["temperature"], v["think_tags"]), (1000, 0.2, True))


class ProfileConfigTests(Base):
    def toml(self, text):
        Path(self.tmp.name, "config.toml").write_text(text, encoding="utf-8")
        return config.load()

    def test_config_profile_price_context_and_extra_reach_the_request(self):
        cfg = self.toml(f'''
default = "s"
[backend.s]
kind = "openai"
base_url = "{self.srv.url}/v1"
temperature = 0.1
[profile."fake*"]
max_tokens = 123
price = [1, 2]
context = 4096
[profile."fake*".extra]
top_k = 5
''')
        self.assertEqual(cfg.warnings, [])
        agent = build_agent(cfg, "s", None, self.console, mock.Mock())
        self.assertEqual((agent.price, agent.context_max), ((1.0, 2.0), 4096))
        self.srv.replies.append(fs.openai_text("ok"))
        agent.backend.stream("s", [{"role": "user", "content": "x"}], tools.TOOLS)
        body = self.srv.requests[0][1]
        self.assertEqual((body["max_tokens"], body["temperature"], body["top_k"]), (123, 0.1, 5))

    def test_no_temperature_unless_set(self):
        be = OpenAIBackend(self.srv.url + "/v1", "m")
        self.srv.replies.append(fs.openai_text("ok"))
        be.stream("s", [], tools.TOOLS)
        self.assertNotIn("temperature", self.srv.requests[0][1])

    def test_backend_price_beats_profile(self):
        cfg = self.toml(f'[backend.s]\nkind = "openai"\nbase_url = "{self.srv.url}/v1"\nprice = [9, 9]\n'
                        '[profile."fake*"]\nprice = [1, 1]\n')
        self.assertEqual(build_agent(cfg, "s", None, self.console, mock.Mock()).price, (9.0, 9.0))

    def test_bad_profile_price_and_context_are_ignored_not_crashing(self):
        cfg = self.toml(f'[backend.s]\nkind = "openai"\nbase_url = "{self.srv.url}/v1"\n'
                        '[profile."fake*"]\nprice = "1,2"\ncontext = "abc"\n')
        self.assertEqual(len(cfg.warnings), 2)
        agent = build_agent(cfg, "s", None, self.console, mock.Mock())   # раньше ValueError из profiles.apply
        self.assertEqual((agent.price, agent.context_max), ((0.0, 0.0), 0))

    def test_unknown_profile_field_warns(self):
        cfg = self.toml('[profile."x*"]\nmax_tokns = 5\n')
        self.assertIn("max_tokns", cfg.warnings[0])

    def test_model_command_reapplies_profile(self):
        cfg = self.toml('[profile."claude*"]\ncontext = 999\n')
        app = App(cfg, self.openai_agent(), self.console)
        cfg.backends["local"] = config.BackendSpec("local", "openai", base_url=self.srv.url + "/v1")
        commands.dispatch(app, "/model claude-x")
        self.assertEqual(app.agent.context_max, 999)


class DeepSeekTests(Base):
    def test_builtin_backend_uses_bearer_token_and_deepseek_profile(self):
        os.environ["DEEPSEEK_API_KEY"] = "sk-test"
        self.srv.models = [{"id": "deepseek-flash", "context_window": 1000000}]
        cfg = config.load()
        cfg.backends["deepseek"].base_url = self.srv.url
        a = build_agent(cfg, "deepseek", None, self.console, mock.Mock())
        self.assertEqual(a.backend.api_key, "sk-test")
        self.assertEqual(a.backend.context, 1000000)
        self.assertTrue(a.backend.reasoning_history)
        self.assertFalse(a.backend.think_tags)
        self.assertEqual(a.backend.max_tokens, 0)
        self.srv.replies.append(fs.openai_text("ok", reasoning="думаю"))
        a.backend.stream("s", [{"role": "user", "content": "hi"}], tools.TOOLS)
        path, body, headers = self.srv.requests[0]
        self.assertEqual({k.lower(): v for k, v in headers.items()}.get("authorization"), "Bearer sk-test")
        self.assertNotIn("max_tokens", body)                 # действует умолчание DeepSeek
        snippet = probe.suggestion("mine", a.backend)
        self.assertIn("reasoning_history = true", snippet)
        self.assertIn("max_tokens = 0", snippet)

    def test_thinking_is_saved_and_replayed_across_agent_steps(self):
        a = self.openai_agent()
        a.backend.reasoning_history = True
        a.backend.max_tokens = 0
        self.srv.replies += [
            fs.openai_tool(TOOL_NAME, json.dumps({"command": "Get-Date"}), reasoning="думаю про команду"),
            fs.openai_text("Готово", reasoning="итог размышлений"),
        ]
        with mock.patch.object(tools, "run_command", return_value="готово\n[exit 0]"):
            self.assertTrue(a.ask("сделай"))
        self.assertEqual(a.messages[1]["content"][0],
                         {"type": "thinking", "thinking": "думаю про команду"})
        sent = self.srv.requests[1][1]["messages"]
        assistant = next(m for m in sent if m["role"] == "assistant")
        self.assertEqual(assistant["reasoning_content"], "думаю про команду")
        self.assertIn("tool_calls", assistant)
        self.assertEqual(a.last_answer(), "Готово")
        saved = Session(a.session.name).load()[0]
        self.assertEqual(saved[1]["content"][0]["thinking"], "думаю про команду")

    def test_probe_replays_thinking_when_tools_are_present(self):
        be = OpenAIBackend(self.srv.url + "/v1", "deepseek-flash")
        be.reasoning_history = True
        replies = [
            fs.openai_text("OK", reasoning="первое размышление"),
            fs.openai_tool(TOOL_NAME, json.dumps({"command": probe.COMMAND}), reasoning="выберу инструмент"),
            fs.openai_text("4721", reasoning="последнее размышление"),
        ]
        self.srv.replies += replies
        lines = []
        self.assertTrue(probe.run(be, lines.append), "\n".join(lines))
        last_messages = self.srv.requests[-1][1]["messages"]
        assistants = [m for m in last_messages if m["role"] == "assistant"]
        self.assertTrue(assistants)
        self.assertTrue(all(isinstance(m.get("reasoning_content"), str) for m in assistants))
        self.assertEqual([m["reasoning_content"] for m in assistants], ["выберу инструмент"])


class ThinkTagTests(unittest.TestCase):
    def split(self, chunks):
        text, think = [], []
        s = ThinkSplitter(text.append, think.append)
        for c in chunks:
            s.feed(c)
        s.finish()
        return "".join(text), "".join(think)

    def test_tags_split_across_chunks(self):
        self.assertEqual(self.split(["<th", "ink>дум", "аю</thi", "nk>\n\nОтвет"]), ("Ответ", "думаю"))
        self.assertEqual(self.split(list("<think>abc</think>def")), ("def", "abc"))

    def test_plain_text_and_tag_in_the_middle_untouched(self):
        self.assertEqual(self.split(["Тег <think> в коде"]), ("Тег <think> в коде", ""))
        self.assertEqual(self.split(["<", "div>"]), ("<div>", ""))
        self.assertEqual(self.split(["<"]), ("<", ""))

    def test_unclosed(self):
        self.assertEqual(self.split(["<think>мысль без конца"]), ("", "мысль без конца"))


class EmptyAndStepsTests(Base):
    def test_empty_reply_retried_when_profile_says_so(self):
        a = self.openai_agent()
        a.backend.retry_empty = 1
        self.srv.replies += [fs.openai_text(""), fs.openai_text("теперь есть")]
        a.ask("x")
        self.assertEqual(len(self.srv.requests), 2)
        self.assertEqual(a.messages[-1]["content"][0]["text"], "теперь есть")

    def test_max_steps_stops_a_looping_model(self):
        a = self.openai_agent()
        a.max_steps = 3
        self.srv.replies += [fs.openai_tool(TOOL_NAME, '{"command": "x"}', f"c{i}") for i in range(10)]
        with mock.patch.object(tools, "run_command", return_value="r"):
            a.ask("x")
        self.assertEqual(len(self.srv.requests), 3)
        self.assertIn("остановлено", self.out.getvalue())


class TraceTests(Base):
    def events(self, a):
        return [json.loads(x) for x in trace.path_for(a.session.name).read_text(encoding="utf-8").splitlines()]

    def test_model_tool_and_error_events(self):
        a = self.openai_agent()
        a.retry_delays = (0,)
        self.srv.replies += [("error", 503, "busy"), fs.openai_tool(TOOL_NAME, '{"command": "Get-Date"}'),
                             fs.openai_text("ok")]
        with mock.patch.object(tools, "run_command", return_value="вывод\n[exit 3]"):
            a.ask("x")
        ev = self.events(a)
        self.assertEqual([e["t"] for e in ev], ["error", "model", "tool", "model"])
        self.assertTrue(ev[0]["retry"])
        self.assertEqual((ev[2]["command"], ev[2]["exit"], ev[2]["truncated"]), ("Get-Date", 3, False))
        self.assertEqual((ev[1]["tokens_in"], ev[1]["tokens_out"], ev[1]["estimated"]), (10, 5, False))

    def test_unwritable_trace_does_not_break_the_turn(self):
        Path(self.tmp.name, "trace").write_text("файл вместо папки", encoding="utf-8")
        a = self.openai_agent()
        self.srv.replies.append(fs.openai_text("ok"))
        self.assertTrue(a.ask("x"))

    def test_trace_command(self):
        app = App(config.load(), self.openai_agent(), self.console)
        commands.dispatch(app, "/trace")
        self.assertIn("трассировка:", self.out.getvalue())


class ProbeTests(Base):
    def probe(self, replies):
        self.srv.replies += replies
        lines = []
        be = OpenAIBackend(self.srv.url + "/v1", "fake-model")
        return probe.run(be, lines.append), "\n".join(lines), be

    def test_good_server(self):
        ok, out, be = self.probe([fs.openai_text("OK", reasoning="hm"),
                                  fs.openai_tool(TOOL_NAME, json.dumps({"command": probe.COMMAND})),
                                  fs.openai_text("4721")])
        self.assertTrue(ok, out)
        self.assertNotIn("[НЕТ]", out)
        self.assertIn("приходят отдельно", out)
        self.assertIn('base_url = "', probe.suggestion("x", be))

    def test_model_that_does_not_call_tools(self):
        ok, out, _ = self.probe([fs.openai_text("OK"), fs.openai_text("Вот команда: ...")])
        self.assertFalse(ok)
        self.assertIn("модель ответила текстом", out)

    def test_mangled_arguments_and_missing_usage(self):
        ok, out, _ = self.probe([fs.openai_text("OK", usage=None),
                                 fs.openai_tool(TOOL_NAME, json.dumps({"command": "Write-Output '????'"})),
                                 fs.openai_text("4721")])
        self.assertFalse(ok)
        self.assertIn("[НЕТ] аргументы", out)
        self.assertIn("[НЕТ] usage", out)

    def test_dead_server(self):
        lines = []
        self.assertFalse(probe.run(OpenAIBackend("http://127.0.0.1:1/v1", "m"), lines.append))

    def test_probe_never_executes_commands(self):
        with mock.patch.object(tools, "run_command", side_effect=AssertionError("выполнено!")):
            self.probe([fs.openai_text("OK"), fs.openai_tool(TOOL_NAME, '{"command": "Remove-Item x"}'),
                        fs.openai_text("4721")])


class EvalTaskTests(unittest.TestCase):
    """Проверки задач: не пройдены на нетронутой заготовке и пройдены на правильном решении."""

    SOLUTIONS = {
        "create_file": lambda d: (Path(d, "привет.txt").write_text("Привет из Volya\n", encoding="utf-8-sig"), "")[1],
        "fix_bug": lambda d: (Path(d, "calc.py").write_text(
            "def add(a, b):\n    return a + b\n\ndef mean(xs):\n    return sum(xs) / len(xs)\n"), "")[1],
        "find_in_log": lambda d: "Код ошибки E-7731.",
        "csv_sum": lambda d: f"Сумма по югу: {CSV_SOUTH}.",
        "edit_json": lambda d: (Path(d, "config.json").write_text(json.dumps(
            {"name": "сервис", "port": 9090, "features": {"cache": True, "tls": True}}, ensure_ascii=False),
            encoding="utf-8"), "")[1],
        "count_files": lambda d: "Всего 5 файлов.",
    }

    @staticmethod
    def rename(d):
        for f in ("pkg/core.py", "pkg/report.py", "main.py"):
            p = Path(d, f)
            p.write_text(p.read_text(encoding="utf-8").replace("calc_total", "compute_total"), encoding="utf-8")
        return ""

    def test_every_task(self):
        solutions = dict(self.SOLUTIONS, rename=self.rename)
        self.assertEqual(sorted(solutions), sorted(t.name for t in TASKS))
        for task in TASKS:
            with self.subTest(task.name), tempfile.TemporaryDirectory() as d:
                task.setup(Path(d))
                self.assertFalse(task.check(Path(d), "не знаю"), "проходит без решения")
                answer = solutions[task.name](d)
                self.assertTrue(task.check(Path(d), answer), "не принимает верное решение")


class EvalRunnerTests(Base):
    def test_run_task_collects_numbers_and_restores_environment(self):
        os.environ["VOLYA_BASE_URL"] = self.srv.url + "/v1"
        cfg = config.load()
        self.srv.replies.append(fs.openai_text("Код E-7731"))
        before = (os.getcwd(), os.environ["VOLYA_HOME"])
        row = run_task(cfg, "local", next(t for t in TASKS if t.name == "find_in_log"))
        self.assertTrue(row["ok"], row)
        self.assertEqual((row["model_calls"], row["tool_calls"], row["tokens_in"]), (1, 0, 10))
        self.assertEqual((os.getcwd(), os.environ["VOLYA_HOME"]), before)
        self.assertIn("1/1 задач", summary([row]))


if __name__ == "__main__":
    unittest.main()
