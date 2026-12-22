import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from volya import commands, config, shadow, tools
from volya.tools import TOOL_NAME
from volya.cli import App
from volya.shadow import Shadow, ShadowError

from . import fakeserver as fs
from .helpers import Base

HAVE_GIT = bool(shutil.which("git"))


@unittest.skipUnless(HAVE_GIT, "нужен git")
class ShadowBase(Base):
    def setUp(self):
        super().setUp()
        self.work = Path(self.tmp.name) / "work"
        (self.work / "sub").mkdir(parents=True)
        self.w("a.txt", "один")
        self.w("b.txt", "два")
        self.w("sub/c.txt", "три")
        self.w("заметка.txt", "кириллица")

    def w(self, rel, text):
        (self.work / rel).write_text(text, encoding="utf-8")

    def r(self, rel):
        return (self.work / rel).read_text(encoding="utf-8")


class ShadowTests(ShadowBase):
    def test_restore_reverts_modified_deleted_and_created(self):
        sh = Shadow(self.work)
        sh.snapshot(0)
        self.w("a.txt", "изменён")
        (self.work / "b.txt").unlink()
        self.w("new.txt", "новый")
        self.w("sub/new2.txt", "новый 2")
        self.w("заметка.txt", "правка")
        n, created, changed = sh.restore_last()
        self.assertEqual((n, created, changed), (0, 2, 3))
        self.assertEqual(self.r("a.txt"), "один")
        self.assertEqual(self.r("b.txt"), "два")
        self.assertEqual(self.r("заметка.txt"), "кириллица")
        self.assertFalse((self.work / "new.txt").exists())
        self.assertFalse((self.work / "sub" / "new2.txt").exists())

    def test_binary_files_survive(self):
        blob = bytes(range(256)) * 50
        (self.work / "data.bin").write_bytes(blob)
        sh = Shadow(self.work)
        sh.snapshot(0)
        (self.work / "data.bin").write_bytes("испорчено".encode("utf-8"))
        sh.restore_last()
        self.assertEqual((self.work / "data.bin").read_bytes(), blob)

    def test_crlf_is_not_normalized(self):
        (self.work / "win.txt").write_bytes(b"a\r\nb\r\n")
        sh = Shadow(self.work)
        sh.snapshot(0)
        (self.work / "win.txt").write_bytes(b"xxx")
        sh.restore_last()
        self.assertEqual((self.work / "win.txt").read_bytes(), b"a\r\nb\r\n")

    def test_gitignore_is_respected(self):
        self.w(".gitignore", "*.log\n")
        self.w("build.log", "до")
        sh = Shadow(self.work)
        sh.snapshot(0)
        self.w("build.log", "после")
        self.w("other.log", "создан")
        self.w("a.txt", "правка")
        n, created, changed = sh.restore_last()
        self.assertEqual((created, changed), (0, 1))
        self.assertEqual(self.r("build.log"), "после")          # игнорируемые файлы не откатываются
        self.assertTrue((self.work / "other.log").exists())

    def test_only_the_last_snapshot_is_kept(self):
        sh = Shadow(self.work)
        sh.snapshot(0)
        self.w("a.txt", "v1")
        sh.snapshot(2)
        self.w("a.txt", "v2")
        self.assertEqual(sh.restore_last()[0], 2)
        self.assertEqual(self.r("a.txt"), "v1")
        with self.assertRaises(ShadowError):
            sh.restore_last()

    def test_rename_moves_the_branch_and_undo_still_works(self):
        sh = Shadow(self.work)
        sh.bind("s7")
        sh.snapshot(0)
        self.w("a.txt", "правка")
        sh.rename("s7", "RadFox")
        self.assertTrue(sh._ref("refs/heads/RadFox"))
        self.assertFalse(sh._ref("refs/heads/s7"))
        sh2 = Shadow(self.work)
        sh2.bind("RadFox")
        sh2.restore_last()
        self.assertEqual(self.r("a.txt"), "один")

    def test_project_git_repo_is_untouched(self):
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(git + ["init", "-q"], cwd=self.work, check=True)
        subprocess.run(git + ["add", "-A"], cwd=self.work, check=True)
        subprocess.run(git + ["commit", "-q", "-m", "init"], cwd=self.work, check=True)
        sh = Shadow(self.work)
        sh.snapshot(0)
        self.w("a.txt", "правка")
        sh.snapshot(2)
        status = subprocess.run(["git", "status", "--porcelain"], cwd=self.work, capture_output=True, text=True).stdout
        self.assertEqual(status.strip(), "M a.txt")                # git проекта видит только саму правку
        revs = subprocess.run(["git", "rev-list", "--all", "--count"], cwd=self.work, capture_output=True,
                              text=True).stdout.strip()
        self.assertEqual(revs, "1")
        self.assertFalse((self.work / ".git" / "refs" / "heads" / "master").is_dir())

    def test_shadow_dir_is_outside_workdir_and_per_folder(self):
        a = Shadow(self.work)
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        b = Shadow(other)
        self.assertNotEqual(a.git_dir, b.git_dir)
        self.assertTrue(str(a.git_dir).startswith(self.tmp.name))
        self.assertFalse(str(a.git_dir).startswith(str(self.work)))

    def test_timeout_becomes_shadow_error(self):
        sh = Shadow(self.work)
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("git", 1)):
            with self.assertRaises(ShadowError):
                sh.snapshot(0)

    def test_unsuitable_folders(self):
        self.assertEqual(Shadow.unsuitable(self.work), "")
        self.assertIn("слишком велика", Shadow.unsuitable(Path(self.work.anchor)))
        self.assertIn("слишком велика", Shadow.unsuitable(Path.home()))
        with mock.patch.object(shadow.shutil, "which", return_value=None):
            self.assertIn("git не найден", Shadow.unsuitable(self.work))


class AgentUndoTests(ShadowBase):
    def setUp(self):
        super().setUp()
        old = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, old)

    def agent(self):
        a = self.openai_agent()
        a.shadow = Shadow(self.work)
        return a

    @staticmethod
    def edit_files(args, cwd=None, cancel=None):
        Path("a.txt").write_text("после хода", encoding="utf-8")
        Path("создано.txt").write_text("x", encoding="utf-8")
        return "сделано"

    def run_turn(self, a, text="измени файлы"):
        self.srv.replies += [fs.openai_tool(TOOL_NAME, json.dumps({"command": "x"})), fs.openai_text("готово")]
        with mock.patch.object(tools, "run_command", side_effect=self.edit_files):
            return a.ask(text)

    def test_undo_restores_files_and_history(self):
        a = self.agent()
        self.assertTrue(self.run_turn(a))
        self.assertEqual(self.r("a.txt"), "после хода")
        text, created, changed = a.undo_turn()
        self.assertEqual((text, created, changed), ("измени файлы", 1, 1))
        self.assertEqual(self.r("a.txt"), "один")
        self.assertFalse((self.work / "создано.txt").exists())
        self.assertEqual(a.messages, [])
        from volya.session import Session
        self.assertEqual(Session(a.session.name).load()[0], [])      # в журнале тоже откат

    def test_two_turns_undo_one_by_one(self):
        a = self.agent()
        self.run_turn(a, "первый")
        self.w("a.txt", "между ходами")
        self.srv.replies += [fs.openai_text("второй ход без файлов")]
        a.ask("второй")
        self.assertEqual(len(a.messages), 6)
        self.assertEqual(a.undo_turn()[0], "второй")
        self.assertEqual(len(a.messages), 4)
        self.assertEqual(self.r("a.txt"), "между ходами")
        with self.assertRaises(ShadowError):
            a.undo_turn()

    def test_undo_disabled_without_shadow(self):
        a = self.openai_agent()
        with self.assertRaises(ShadowError):
            a.undo_turn()

    def test_snapshot_failure_disables_undo_but_turn_runs(self):
        a = self.agent()
        self.srv.replies.append(fs.openai_text("ок"))
        with mock.patch.object(Shadow, "snapshot", side_effect=ShadowError("диск полон")):
            self.assertTrue(a.ask("x"))
        self.assertIsNone(a.shadow)
        self.assertIn("откат выключен", self.out.getvalue())

    def test_undo_command(self):
        a = self.agent()
        app = App(config.load(), a, self.console)
        self.run_turn(a)
        commands.dispatch(app, "/undo")
        out = self.out.getvalue()
        self.assertIn("удалено новых файлов 1, восстановлено изменённых 1", out)
        self.assertIn("запрос был: измени файлы", out)
        commands.dispatch(app, "/undo")
        self.assertIn("нечего откатывать", self.out.getvalue())

    def test_undo_command_when_disabled(self):
        app = App(config.load(), self.openai_agent(), self.console)
        commands.dispatch(app, "/undo")
        self.assertIn("--undo", self.out.getvalue())

    def test_new_session_clears_undo_stack(self):
        a = self.agent()
        self.run_turn(a)
        a.new_session("другая")
        with self.assertRaises(ShadowError):
            a.undo_turn()


if __name__ == "__main__":
    unittest.main()
