"""Два языка: полнота словаря, выбор языка, английский интерфейс целиком без кириллицы."""
import ast
import io
import os
import re
import string
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from volya import cli, commands, config, i18n

CYRILLIC = re.compile("[А-Яа-яЁё]")
PACKAGE = Path(i18n.__file__).parent


def fields(text):
    return sorted((name, spec) for _, name, spec, _ in string.Formatter().parse(text) if name is not None)


class Strings(unittest.TestCase):
    def test_every_key_has_every_language_with_same_fields(self):
        for key, variants in i18n.STRINGS.items():
            self.assertEqual(len(variants), len(i18n.LANGS), key)
            self.assertTrue(all(variants), key)
            if key != "help.keys":
                self.assertEqual(fields(variants[0]), fields(variants[1]), key)
            self.assertIsNone(CYRILLIC.search(variants[0]), key)

    def test_keys_used_in_code_exist(self):
        used = set()
        for path in PACKAGE.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "t" and node.args:
                    used.update(n.value for n in ast.walk(node.args[0])
                                if isinstance(n, ast.Constant) and isinstance(n.value, str) and "." in n.value[1:-1])
        used.update(summary for _, summary in commands.REGISTRY.values())
        used.update(f"age.{unit}" for unit in ("days", "hours", "minutes", "now"))
        self.assertEqual(sorted(used - set(i18n.STRINGS)), [])


class Choice(unittest.TestCase):
    def setUp(self):
        self.addCleanup(i18n.setup)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("VOLYA_LANG", None)

    def test_system_language_by_default(self):
        with mock.patch.object(i18n, "system_lang", return_value="en"):
            self.assertEqual(i18n.setup(), "")
            self.assertEqual(i18n.lang(), "en")
            self.assertEqual(i18n.setup("auto"), "")

    def test_config_then_environment(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.toml"
            path.write_text('lang = "en"\ndefault = "nowhere"\n', encoding="utf-8")
            warnings = config.load(path).warnings
            self.assertEqual(i18n.lang(), "en")
            self.assertIn("no such backend", warnings[0])
            os.environ["VOLYA_LANG"] = "ru"
            config.load(path)
            self.assertEqual(i18n.lang(), "ru")

    def test_unknown_language_warns(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.toml"
            path.write_text('lang = "de"\n', encoding="utf-8")
            self.assertTrue(any("de" in w for w in config.load(path).warnings))

    def test_english_help_has_no_cyrillic(self):
        os.environ["VOLYA_LANG"] = "en"
        i18n.setup()
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            cli.parse(["--help"])
        self.assertIsNone(CYRILLIC.search(out.getvalue()), out.getvalue())
        for _, summary in commands.REGISTRY.values():
            self.assertIsNone(CYRILLIC.search(i18n.t(summary)))


if __name__ == "__main__":
    unittest.main()
