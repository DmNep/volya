import unittest
from types import SimpleNamespace
from unittest import mock

from volya import commands, profiles
from volya.backends import AnthropicBackend, BackendError, OpenAIBackend


def sent_body(module, backend):
    with mock.patch(f"volya.backends.{module}.open_stream", side_effect=BackendError("stop")) as post:
        with self_raises():
            backend.stream("s", [{"role": "user", "content": "q"}], [])
    return post.call_args.args[2]


def self_raises():
    return unittest.TestCase().assertRaises(BackendError)


class EffortTest(unittest.TestCase):
    def run_command(self, backend, args):
        lines = []
        app = SimpleNamespace(agent=SimpleNamespace(backend=backend), aliases={},
                              console=SimpleNamespace(line=lines.append))
        commands.dispatch(app, "/effort " + args)
        return lines[-1]

    def test_not_sent_by_default(self):
        self.assertNotIn("reasoning_effort", sent_body("openai", OpenAIBackend("http://x/v1", "m")))
        self.assertNotIn("output_config", sent_body("anthropic", AnthropicBackend("m", "k")))

    def test_command_sets_field_of_each_backend(self):
        local, remote = OpenAIBackend("http://x/v1", "m"), AnthropicBackend("m", "k")
        self.assertIn("при следующем запросе", self.run_command(local, "xhigh"))
        self.assertNotIn("при следующем запросе", self.run_command(local, ""))
        self.run_command(remote, "max")
        self.assertEqual(sent_body("openai", local)["reasoning_effort"], "xhigh")
        self.assertEqual(sent_body("anthropic", remote)["output_config"], {"effort": "max"})

    def test_command_overrides_extra(self):
        be = OpenAIBackend("http://x/v1", "m")
        be.extra = {"reasoning_effort": "high", "top_k": 20}
        self.assertIn("high", self.run_command(be, ""))
        self.run_command(be, "default")
        body = sent_body("openai", be)
        self.assertNotIn("reasoning_effort", body)
        self.assertEqual(body["top_k"], 20)

    def test_anthropic_keeps_other_output_config(self):
        be = AnthropicBackend("m", "k")
        be.extra = {"output_config": {"effort": "high", "other": 1}}
        self.run_command(be, "low")
        self.assertEqual(sent_body("anthropic", be)["output_config"], {"effort": "low", "other": 1})

    def test_profile_field(self):
        _, values = profiles.resolve("qwen4", {"qwen*": {"effort": "low"}})
        self.assertEqual(values["effort"], "low")
