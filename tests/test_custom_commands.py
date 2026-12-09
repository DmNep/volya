import os
from pathlib import Path
from types import SimpleNamespace

from volya import commands, config

from .helpers import Base


class CustomCommandTests(Base):
    def setUp(self):
        super().setUp()
        self.project = Path(self.tmp.name) / "project"
        self.project.mkdir()
        self.addCleanup(os.chdir, os.getcwd())      # выполняется раньше удаления временной папки
        os.chdir(self.project)

    def put(self, root, name, text):
        folder = Path(root) / "commands"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.md").write_text(text, encoding="utf-8-sig")

    def run_command(self, line):
        self.asked, self.lines = [], []
        agent = SimpleNamespace(ask=self.asked.append, meter=lambda: "")
        app = SimpleNamespace(agent=agent, aliases={}, console=SimpleNamespace(line=self.lines.append))
        commands.dispatch(app, line)

    def test_arguments_and_header(self):
        self.put(config.home(), "review", "---\ndescription: ревью\n---\nПроверь $ARGUMENTS внимательно")
        self.run_command("/review cli.py")
        self.assertEqual(self.asked, ["Проверь cli.py внимательно"])

    def test_arguments_appended_and_project_wins(self):
        self.put(config.home(), "ship", "общий")
        self.put(self.project / ".volya", "ship", "проектный")
        self.run_command("/ship сейчас")
        self.assertEqual(self.asked, ["проектный\n\nсейчас"])

    def test_builtin_wins_and_prefix_does_not_run(self):
        self.put(config.home(), "help", "не должно уйти модели")
        self.put(config.home(), "deploy", "выкатить")
        self.run_command("/help")
        self.assertEqual(self.asked, [])
        self.assertTrue(any("deploy" in x for x in self.lines))
        self.run_command("/depl")
        self.assertEqual(self.asked, [])
        self.assertIn("deploy", commands.candidates("dep", {}))
