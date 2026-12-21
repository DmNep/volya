import os
import unittest
from pathlib import Path

from volya import config

from .helpers import Base


class ConfigTests(Base):
    def write(self, text):
        Path(self.tmp.name, "config.toml").write_text(text, encoding="utf-8")

    def test_trace_thinking_and_max_steps(self):
        c = config.load()
        self.assertFalse(c.trace_thinking)
        self.assertEqual(c.max_steps, 0)
        self.write("trace_thinking = true\nmax_steps = 12\n")
        c = config.load()
        self.assertTrue(c.trace_thinking)
        self.assertEqual(c.max_steps, 12)
        self.write("max_steps = \u0430\u0431\u0432\n")     # мусор -> 0
        self.assertEqual(config.load().max_steps, 0)

    def test_defaults_without_file(self):
        c = config.load()
        self.assertEqual(c.default, "anthropic")
        self.assertEqual(c.backends["anthropic"].model, config.DEFAULT_ANTHROPIC_MODEL)
        self.assertEqual(c.aliases, {})

    def test_env_local_backend_wins(self):
        os.environ["VOLYA_BASE_URL"] = "http://127.0.0.1:8094/v1/"
        os.environ["VOLYA_PRICE"] = "1,2"
        c = config.load()
        self.assertEqual(c.default, "local")
        self.assertEqual(c.backends["local"].base_url, "http://127.0.0.1:8094/v1")
        self.assertEqual(c.backends["local"].price, (1.0, 2.0))

    def test_toml_backends_and_aliases(self):
        self.write('''
default = "strata"
[backend.strata]
kind = "openai"
base_url = "http://127.0.0.1:8094/v1"
[backend.sonnet]
kind = "anthropic"
model = "claude-sonnet-5-5"
price = [3, 15]
[alias]
Q = "quit"
ds = "model strata"
''')
        c = config.load()
        self.assertEqual(c.default, "strata")
        self.assertEqual(c.backends["sonnet"].price, (3.0, 15.0))
        self.assertEqual(c.aliases, {"q": "quit", "ds": "model strata"})

    def test_bad_kind_and_bad_default_give_warnings(self):
        self.write('default = "nope"\n[backend.x]\nkind = "weird"\n')
        c = config.load()
        self.assertEqual(len(c.warnings), 2)
        self.assertEqual(c.default, "anthropic")

    def test_bad_context_and_profile_values_give_warnings_not_errors(self):
        self.write('[backend.lok]\nkind = "openai"\nbase_url = "http://127.0.0.1:1/v1"\ncontext = "abc"\n'
                   '[profile."gpt*"]\nprice = "1,2"\ncontext = "abc"\n')
        c = config.load()                              # мусор в конфиге не должен ронять запуск
        self.assertEqual(c.backends["lok"].context, 0)
        self.assertEqual(c.profiles["gpt*"], {})
        self.assertTrue(any("context" in w for w in c.warnings))
        self.assertTrue(any("price" in w for w in c.warnings))
        # цена и окно в профиле остаются, если они верные
        self.write('[profile."gpt*"]\nprice = [1, 2]\ncontext = 32768\n')
        c = config.load()
        self.assertEqual(c.profiles["gpt*"], {"price": [1, 2], "context": 32768})

    def test_broken_toml(self):
        self.write("this is = = not toml")
        c = config.load()
        self.assertTrue(c.warnings)
        self.assertEqual(c.default, "anthropic")


if __name__ == "__main__":
    unittest.main()
