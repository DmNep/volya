import os
import unittest
from pathlib import Path

from volya import commands, config
from volya.cli import App
from volya.commands import Quit

from . import fakeserver as fs
from .helpers import Base


class ResolveTests(unittest.TestCase):
    def test_exact_builtin_alias_and_prefix(self):
        self.assertEqual(commands.resolve("quit", {})[0], "quit")
        self.assertEqual(commands.resolve("q", {})[0], "quit")
        self.assertEqual(commands.resolve("exit", {})[0], "quit")
        self.assertEqual(commands.resolve("?", {})[0], "help")
        self.assertEqual(commands.resolve("mod", {})[0], "model")
        self.assertEqual(commands.resolve("MODEL", {})[0], "model")

    def test_ambiguous_prefix_lists_candidates(self):
        name, _, err = commands.resolve("c", {})
        self.assertEqual(name, "")
        self.assertIn("/clear", err)
        self.assertIn("/cwd", err)

    def test_unknown(self):
        self.assertIn("неизвестная", commands.resolve("zzz", {})[2])

    def test_config_alias_with_arguments(self):
        name, extra, err = commands.resolve("ds", {"ds": "model strata"})
        self.assertEqual((name, extra, err), ("model", "strata", ""))

    def test_check_aliases(self):
        good, warn = commands.check_aliases({"x": "quit", "quit": "help", "y": "nothing", "z": "x", "bad name": "quit"})
        self.assertEqual(good, {"x": "quit"})
        self.assertEqual(len(warn), 4)

    def test_is_command(self):
        for t in ("/quit", "/model strata", "/?", "/q"):
            self.assertTrue(commands.is_command(t), t)
        for t in ("привет", "/etc/hosts", "/", "  /quit", "/ quit"):
            self.assertFalse(commands.is_command(t), t)

    def test_candidates(self):
        self.assertEqual(commands.candidates("cl", {}), ["clear"])
        self.assertIn("ds", commands.candidates("d", {"ds": "model x"}))


class DispatchTests(Base):
    def make_app(self, toml=""):
        Path(self.tmp.name, "config.toml").write_text(toml, encoding="utf-8")
        cfg = config.load()
        agent = self.openai_agent()
        return App(cfg, agent, self.console)

    def test_quit_and_alias_quit(self):
        app = self.make_app('[alias]\nbye = "quit"\n')
        for t in ("/quit", "/q", "/bye"):
            with self.assertRaises(Quit):
                commands.dispatch(app, t)

    def test_unknown_command_not_sent_anywhere(self):
        app = self.make_app()
        commands.dispatch(app, "/nonsense")
        self.assertIn("неизвестная", self.out.getvalue())
        self.assertEqual(self.srv.requests, [])

    def test_version_prints_this_process(self):
        from volya import __version__
        app = self.make_app()
        commands.dispatch(app, "/version")
        commands.dispatch(app, "/v")
        self.assertEqual(self.out.getvalue().count(f"volya {__version__}"), 2)
        self.assertEqual(self.srv.requests, [])

    def test_help_lists_commands_and_aliases(self):
        app = self.make_app('[alias]\nsk = "help"\n')
        commands.dispatch(app, "/help")
        out = self.out.getvalue()
        self.assertIn("/quit", out)
        self.assertIn("/sk = /help", out)

    def test_config_warnings_are_printed(self):
        self.make_app('[alias]\nquit = "help"\n')
        self.assertIn("перекрывает", self.out.getvalue())

    def test_model_shows_current_and_switches_backend(self):
        second = fs.FakeServer(models=("second-model",))
        self.addCleanup(second.close)
        app = self.make_app(f'[backend.other]\nkind = "openai"\nbase_url = "{second.url}/v1"\nprice = [1, 2]\n')
        commands.dispatch(app, "/model")
        self.assertIn("other", self.out.getvalue())
        app.agent.messages.append({"role": "user", "content": "история остаётся"})
        commands.dispatch(app, "/model other")
        self.assertEqual(app.agent.backend_name, "other")
        self.assertEqual(app.agent.backend.model, "second-model")
        self.assertEqual(app.agent.price, (1.0, 2.0))
        self.assertEqual(len(app.agent.messages), 1)

    def test_model_sets_model_id_on_current_backend(self):
        app = self.make_app()
        commands.dispatch(app, "/model qwen-special")
        self.assertEqual(app.agent.backend.model, "qwen-special")

    def test_model_switch_failure_keeps_old_backend(self):
        app = self.make_app('[backend.dead]\nkind = "openai"\nbase_url = "http://127.0.0.1:1/v1"\n')
        commands.dispatch(app, "/model dead")
        self.assertEqual(app.agent.backend_name, "local")
        self.assertIn("[ошибка]", self.out.getvalue())

    def test_clear_and_meter(self):
        app = self.make_app()
        app.agent.messages.append({"role": "user", "content": "x"})
        commands.dispatch(app, "/meter")
        self.assertIn("сообщений в истории: 1", self.out.getvalue())
        commands.dispatch(app, "/clear")
        self.assertEqual(app.agent.messages, [])

    def test_rename(self):
        app = self.make_app()
        commands.dispatch(app, "/rename")
        self.assertIn(app.agent.session.name, self.out.getvalue())
        commands.dispatch(app, "/rename RadFox")
        self.assertEqual(app.agent.session.name, "RadFox")
        self.assertIn("теперь RadFox", self.out.getvalue())
        commands.dispatch(app, "/rename RadFox")
        self.assertEqual(self.out.getvalue().count("теперь"), 1)

    def test_cwd(self):
        app = self.make_app()
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        commands.dispatch(app, f'/cwd "{self.tmp.name}"')
        self.assertEqual(os.path.realpath(os.getcwd()), os.path.realpath(self.tmp.name))
        commands.dispatch(app, "/cwd C:\\no\\such\\dir")
        self.assertIn("[ошибка]", self.out.getvalue())


if __name__ == "__main__":
    unittest.main()
