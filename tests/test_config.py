import os
import unittest
from pathlib import Path

from volya import config
from volya.backends import BackendError, make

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

    def test_builtin_deepseek_is_available_and_token_selects_it(self):
        c = config.load()
        ds = c.backends["deepseek"]
        self.assertEqual((ds.kind, ds.base_url, ds.model, ds.api_key_env),
                         ("openai", "https://api.deepseek.com", "deepseek-flash", "DEEPSEEK_API_KEY"))
        self.assertEqual(ds.overrides, {"reasoning_history": True, "think_tags": False, "max_tokens": 0})
        os.environ["DEEPSEEK_API_KEY"] = "sk-test"
        self.assertEqual(config.load().default, "deepseek")

    def test_explicit_config_default_and_anthropic_key_win(self):
        self.write('default = "anthropic"\n')
        os.environ["DEEPSEEK_API_KEY"] = "sk-test"
        self.assertEqual(config.load().default, "anthropic")
        Path(self.tmp.name, "config.toml").unlink()
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test"
        self.assertEqual(config.load().default, "anthropic")

    def test_builtin_deepseek_without_token_explains_what_is_missing(self):
        c = config.load()
        with self.assertRaises(BackendError) as cm:
            make(c.backends["deepseek"])
        self.assertIn("DEEPSEEK_API_KEY", str(cm.exception))

    def test_custom_deepseek_backend_gets_reasoning_history_unless_explicit(self):
        self.write('[backend.deepseek]\nkind = "openai"\nbase_url = "https://api.deepseek.com/v1"\n'
                   'model = "deepseek-flash"\napi_key_env = "DEEPSEEK_API_KEY"\n')
        overrides = config.load().backends["deepseek"].overrides
        self.assertTrue(overrides["reasoning_history"])
        self.assertFalse(overrides["think_tags"])
        self.write('[backend.deepseek]\nkind = "openai"\nbase_url = "https://api.deepseek.com/v1"\n'
                   'model = "deepseek-flash"\napi_key_env = "DEEPSEEK_API_KEY"\n'
                   'reasoning_history = false\nthink_tags = true\n')
        overrides = config.load().backends["deepseek"].overrides
        self.assertFalse(overrides["reasoning_history"])
        self.assertTrue(overrides["think_tags"])

    def test_every_builtin_provider_is_ready_to_use(self):
        c = config.load()
        self.assertGreaterEqual(len(config.PROVIDERS), 25)
        for name, (kind, url, model, envs) in config.PROVIDERS.items():
            spec = c.backends[name]
            self.assertEqual((spec.kind, spec.base_url, spec.api_key_env), (kind, url, envs[0]), name)
            if kind == "openai":
                self.assertFalse(spec.overrides["think_tags"], name)   # <think> в облаке - просто текст

    def test_any_provider_token_makes_it_the_default(self):
        for name in ("openai", "gemini", "openrouter", "groq", "mistral", "xai", "moonshot",
                     "zhipu", "dashscope", "nvidia", "siliconflow"):
            env = config.PROVIDERS[name][3][0]
            os.environ[env] = "sk-test"
            try:
                self.assertEqual(config.load().default, name)
            finally:
                os.environ.pop(env, None)
        self.assertEqual(config.load().default, "anthropic")       # ключей нет - прежнее умолчание

    def test_anthropic_wins_when_several_keys_are_set(self):
        os.environ["GROQ_API_KEY"] = "gsk"
        self.assertEqual(config.load().default, "groq")
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test"
        self.assertEqual(config.load().default, "anthropic")       # порядок таблицы PROVIDERS

    def test_second_variable_name_of_a_provider_also_works(self):
        os.environ["ZHIPU_API_KEY"] = "z"
        c = config.load()
        self.assertEqual(c.backends["zhipu"].api_key_env, "ZHIPU_API_KEY")
        self.assertEqual(c.default, "zhipu")

    def test_config_toml_backend_replaces_builtin(self):
        self.write('[backend.groq]\nkind = "openai"\nbase_url = "http://127.0.0.1:1/v1"\n'
                   'model = "my-model"\napi_key_env = "MY_GROQ"\n')
        spec = config.load().backends["groq"]
        self.assertEqual((spec.base_url, spec.model, spec.api_key_env),
                         ("http://127.0.0.1:1/v1", "my-model", "MY_GROQ"))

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
