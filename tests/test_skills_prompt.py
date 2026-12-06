import os
import unittest
from pathlib import Path

from volya import commands, config, prompt, skills
from volya.cli import App

from . import fakeserver as fs
from .helpers import Base


class SkillsBase(Base):
    def setUp(self):
        super().setUp()
        self.proj = Path(self.tmp.name) / "proj"
        self.proj.mkdir()
        self.gdir = Path(self.tmp.name) / "skills"
        self.pdir = self.proj / ".volya" / "skills"

    def put(self, base, rel, text):
        p = base / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p


class SkillsTests(SkillsBase):
    def test_frontmatter_flat_and_dir_formats(self):
        self.put(self.gdir, "deploy.md", "---\nname: deploy\ndescription: как выкатывать сервис\n---\nшаги...")
        self.put(self.gdir, "tests/SKILL.md", "---\ndescription: 'как гонять тесты'\n---\n...")
        self.put(self.gdir, "заметки.md", "# Как вести заметки\n\nпотом текст")
        self.put(self.gdir, "readme.txt", "не навык")
        found = {s.name: s for s in skills.find(self.proj)}
        self.assertEqual(sorted(found), ["deploy", "tests", "заметки"])
        self.assertEqual(found["deploy"].description, "как выкатывать сервис")
        self.assertEqual(found["tests"].description, "как гонять тесты")
        self.assertEqual(found["заметки"].description, "Как вести заметки")
        self.assertTrue(found["tests"].path.name == "SKILL.md")

    def test_project_overrides_global(self):
        self.put(self.gdir, "build.md", "общий билд")
        self.put(self.pdir, "build.md", "проектный билд")
        self.put(self.pdir, "extra.md", "только в проекте")
        found = {s.name: s for s in skills.find(self.proj)}
        self.assertEqual(found["build"].description, "проектный билд")
        self.assertTrue(found["build"].project)
        self.assertEqual(sorted(found), ["build", "extra"])

    def test_no_skills_no_index(self):
        self.assertEqual(skills.find(self.proj), [])
        self.assertEqual(skills.index(self.proj), "")

    def test_index_lists_name_description_path(self):
        p = self.put(self.gdir, "deploy.md", "---\ndescription: выкатка\n---\n")
        idx = skills.index(self.proj)
        self.assertIn(f"- deploy: выкатка ({p})", idx)
        self.assertIn("Get-Content -Encoding UTF8", idx)

    def test_index_budget(self):
        for i in range(60):
            self.put(self.gdir, f"s{i:02}.md", f"навык номер {i}")
        idx = skills.index(self.proj)
        self.assertEqual(idx.count("\n- "), skills.MAX_SKILLS)
        self.assertIn("(+20 more", idx)

    def test_broken_file_does_not_break_scan(self):
        (self.gdir).mkdir(parents=True)
        (self.gdir / "bad.md").write_bytes(b"\xff\xfe\x00 not utf8 \xff")
        self.put(self.gdir, "ok.md", "нормальный")
        self.assertEqual({s.name for s in skills.find(self.proj)}, {"bad", "ok"})


class InstructionsTests(SkillsBase):
    def test_volya_md_goes_into_prompt(self):
        self.put(self.proj, "VOLYA.md", "Всегда отвечай по-русски. Тесты: python -m pytest.")
        text = prompt.build(str(self.proj))
        self.assertIn("Working directory: " + str(self.proj), text)
        self.assertIn("Всегда отвечай по-русски", text)
        self.assertIn("VOLYA.md", text)

    def test_agents_md_fallback_and_priority(self):
        self.put(self.proj, "AGENTS.md", "из agents")
        self.assertIn("из agents", prompt.build(str(self.proj)))
        self.put(self.proj, "VOLYA.md", "из volya")
        text = prompt.build(str(self.proj))
        self.assertIn("из volya", text)
        self.assertNotIn("из agents", text)

    def test_empty_file_ignored_and_no_files(self):
        self.assertEqual(prompt.build(str(self.proj)), prompt.SYSTEM.format(cwd=str(self.proj)))
        self.put(self.proj, "VOLYA.md", "  \n ")
        self.assertEqual(prompt.build(str(self.proj)), prompt.SYSTEM.format(cwd=str(self.proj)))

    def test_long_file_truncated(self):
        self.put(self.proj, "VOLYA.md", "я" * (prompt.MAX_INSTRUCTIONS + 500))
        text = prompt.build(str(self.proj))
        self.assertIn("VOLYA.md truncated", text)
        self.assertLess(len(text), prompt.MAX_INSTRUCTIONS + 2000)

    def test_edits_are_picked_up_on_next_call(self):
        f = self.put(self.proj, "VOLYA.md", "версия 1")
        self.assertIn("версия 1", prompt.build(str(self.proj)))
        f.write_text("версия 2", encoding="utf-8")
        self.assertIn("версия 2", prompt.build(str(self.proj)))

    def test_skills_index_appended(self):
        self.put(self.pdir, "релиз.md", "---\ndescription: как выпускать релиз\n---\n")
        text = prompt.build(str(self.proj))
        self.assertIn("релиз: как выпускать релиз", text)

    def test_prompt_is_sent_to_the_model(self):
        self.put(self.proj, "VOLYA.md", "секретный-маркер-проекта")
        self.put(self.pdir, "помощник.md", "маркер навыка")
        old = os.getcwd()
        os.chdir(self.proj)
        self.addCleanup(os.chdir, old)
        self.srv.replies.append(fs.anthropic_text("ок"))
        a = self.anthropic_agent()
        a.ask("привет")
        system = self.srv.requests[0][1]["system"][0]["text"]
        self.assertIn("секретный-маркер-проекта", system)
        self.assertIn("помощник: маркер навыка", system)


class SkillsCommandTests(SkillsBase):
    def test_skills_command(self):
        self.put(self.gdir, "общий.md", "общий навык")
        self.put(self.pdir, "свой.md", "навык проекта")
        old = os.getcwd()
        os.chdir(self.proj)
        self.addCleanup(os.chdir, old)
        app = App(config.load(), self.openai_agent(), self.console)
        commands.dispatch(app, "/skills")
        out = self.out.getvalue()
        self.assertIn("общий", out)
        self.assertIn("[общий]", out)
        self.assertIn("[проект]", out)

    def test_skills_command_empty(self):
        old = os.getcwd()
        os.chdir(self.proj)
        self.addCleanup(os.chdir, old)
        app = App(config.load(), self.openai_agent(), self.console)
        commands.dispatch(app, "/skills")
        self.assertIn("навыков нет", self.out.getvalue())


if __name__ == "__main__":
    unittest.main()
