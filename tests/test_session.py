import json
from volya.tools import TOOL_NAME
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

from volya import session as sess
from volya.loop import INTERRUPTED, Agent
from volya.session import Session, clean_name, replay

from . import fakeserver as fs
from .helpers import Base

U = lambda t: {"role": "user", "content": t}          # noqa: E731
A = lambda t: {"role": "assistant", "content": [{"type": "text", "text": t}]}   # noqa: E731


def lines(s):
    return [json.loads(x) for x in s.path.read_text(encoding="utf-8").splitlines()]


class JournalTests(Base):
    def test_incremental_append(self):
        s = Session("t1")
        msgs = [U("привет")]
        s.sync(msgs, {"in": 1, "out": 2, "ctx": 3}, {"backend": "b", "model": "m"})
        n1 = len(lines(s))
        msgs.append(A("здравствуйте"))
        s.sync(msgs, {"in": 1, "out": 2, "ctx": 3}, {"backend": "b", "model": "m"})
        new = lines(s)[n1:]
        self.assertEqual([e["t"] for e in new], ["msg"])             # только новое сообщение, ни meta, ни usage
        self.assertEqual(new[0]["m"]["content"][0]["text"], "здравствуйте")

    def test_nothing_changed_writes_nothing(self):
        s = Session("t2")
        msgs = [U("a")]
        s.sync(msgs, {"in": 1, "out": 1, "ctx": 1}, {})
        size = s.path.stat().st_size
        s.sync(msgs, {"in": 1, "out": 1, "ctx": 1}, {})
        self.assertEqual(s.path.stat().st_size, size)

    def test_truncate_and_replace(self):
        s = Session("t3")
        a, b, c = U("1"), A("2"), U("3")
        msgs = [a, b, c]
        s.sync(msgs, {"in": 0, "out": 0, "ctx": 0}, {})
        msgs.pop()                                                   # откат
        s.sync(msgs, {"in": 0, "out": 0, "ctx": 0}, {})
        self.assertEqual(replay(s.path.read_text(encoding="utf-8").splitlines())[0], [a, b])
        new = [U("резюме")]                                          # reset: история заменена
        s.sync(new, {"in": 0, "out": 0, "ctx": 0}, {})
        self.assertEqual(replay(s.path.read_text(encoding="utf-8").splitlines())[0], new)
        s.sync([], {"in": 0, "out": 0, "ctx": 0}, {})                # clear
        self.assertEqual(replay(s.path.read_text(encoding="utf-8").splitlines())[0], [])

    def test_load_roundtrip_and_continue_appending(self):
        s = Session("t4")
        s.sync([U("привет, мир")], {"in": 5, "out": 6, "ctx": 7}, {"backend": "x", "model": "qwen"})
        s2 = Session("t4")
        msgs, usage, meta = s2.load()
        self.assertEqual(msgs, [U("привет, мир")])
        self.assertEqual(usage, {"in": 5, "out": 6, "ctx": 7})
        self.assertEqual((meta["backend"], meta["model"]), ("x", "qwen"))
        self.assertIn("created", meta)
        msgs.append(A("ещё"))
        s2.sync(msgs, usage, {"backend": "x", "model": "qwen"})
        self.assertEqual(len(replay(s2.path.read_text(encoding="utf-8").splitlines())[0]), 2)

    def test_torn_last_line_is_ignored(self):
        s = Session("t5")
        s.sync([U("a"), A("b")], {"in": 1, "out": 1, "ctx": 1}, {})
        with open(s.path, "a", encoding="utf-8") as f:
            f.write('{"t": "msg", "m": {"role": "us')                # программу убили посреди записи
        msgs, _, _ = Session("t5").load()
        self.assertEqual(len(msgs), 2)

    def test_meta_changes_are_logged_and_forked_from_survives(self):
        s = Session("t6")
        s.sync([U("a")], {"in": 0, "out": 0, "ctx": 0}, {"backend": "one", "model": "m1", "forked_from": "src"})
        s.sync([U("a")], {"in": 0, "out": 0, "ctx": 0}, {"backend": "two", "model": "m2"})
        meta = replay(s.path.read_text(encoding="utf-8").splitlines())[2]
        self.assertEqual((meta["backend"], meta["forked_from"]), ("two", "src"))

    def test_names(self):
        self.assertEqual(clean_name('a:b/c*d?'), "a_b_c_d_")
        self.assertEqual(clean_name("  моя сессия.  "), "моя сессия")
        self.assertEqual(Session("RadFox").name, "RadFox")
        self.assertRegex(Session("///").name, r"^_+$")
        first, second = Session(None), Session(None)
        first.claim()
        second.claim()
        self.assertEqual((first.name, second.name), ("s1", "s2"))
        self.assertTrue(first.path.exists() and second.path.exists())
        self.assertNotEqual(first.path, second.path)

    def test_rename_moves_journal_and_trace(self):
        from volya import trace
        s = Session("s7")
        s.sync([U("привет")], {"in": 0, "out": 0, "ctx": 0}, {})
        trace.write("s7", "note", text="x")
        s.rename_files("RadFox")
        self.assertEqual((s.name, Session("s7").exists()), ("RadFox", False))
        self.assertEqual(Session("RadFox").load()[0], [U("привет")])
        self.assertTrue(trace.path_for("RadFox").exists())
        self.assertFalse(trace.path_for("s7").exists())

    def test_all_last_info(self):
        a = Session("старая")
        a.sync([U("первый вопрос")], {"in": 0, "out": 0, "ctx": 9}, {"backend": "b", "model": "m"})
        time.sleep(0.05)
        b = Session("новая")
        b.sync([U("второй вопрос"), A("ответ")], {"in": 0, "out": 0, "ctx": 0}, {"backend": "b", "model": "m"})
        self.assertEqual([s.name for s in Session.all()], ["новая", "старая"])
        self.assertEqual(Session.last().name, "новая")
        info = a.info()
        self.assertEqual((info["messages"], info["preview"], info["ctx"]), (1, "первый вопрос", 9))

    def test_no_sessions(self):
        self.assertIsNone(Session.last())
        self.assertEqual(Session.all(), [])

    def test_fork_from_disk_is_independent(self):
        src = Session("src")
        src.sync([U("общая история")], {"in": 1, "out": 1, "ctx": 1}, {"backend": "b", "model": "m"})
        child = src.fork("копия")
        child_msgs, _, meta = Session("копия").load()
        self.assertEqual(child_msgs, [U("общая история")])
        self.assertEqual(meta["forked_from"], "src")
        child_msgs.append(U("только в копии"))
        child.sync(child_msgs, {"in": 1, "out": 1, "ctx": 1}, {})
        self.assertEqual(len(Session("src").load()[0]), 1)
        with self.assertRaises(FileExistsError):
            src.fork("копия")

    def test_migrate_legacy_json(self):
        d = sess.sessions_dir()
        d.mkdir(parents=True)
        (d / "old.json").write_text(json.dumps(
            {"cwd": "C:\\x", "usage": {"in": 1, "out": 2, "ctx": 3}, "backend": "b", "model": "m",
             "messages": [U("из прошлой версии")]}, ensure_ascii=False), encoding="utf-8")
        Session.migrate_legacy()
        msgs, usage, meta = Session("old").load()
        self.assertEqual(msgs, [U("из прошлой версии")])
        self.assertEqual(meta["cwd"], "C:\\x")
        self.assertTrue((d / "old.json").exists())                    # старый файл не удаляется
        Session.migrate_legacy()                                       # повторный вызов ничего не ломает
        self.assertEqual(len(Session("old").load()[0]), 1)


class AgentSessionTests(Base):
    def test_restore_closes_dangling_tool_call(self):
        a = self.anthropic_agent()
        dangling = [U("запусти"), {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t9", "name": TOOL_NAME, "input": {"command": "ls"}}]}]
        a.restore(dangling, {})
        self.assertEqual(a.messages[-1]["role"], "user")
        self.assertEqual(a.messages[-1]["content"][0]["tool_use_id"], "t9")
        self.assertEqual(a.messages[-1]["content"][0]["content"], INTERRUPTED)
        self.srv.replies.append(fs.anthropic_text("продолжаю"))
        self.assertTrue(a.ask("что дальше?"))                         # формат истории валиден

    def test_new_fork_open(self):
        a = self.anthropic_agent()
        a.messages.append(U("первое"))
        a.save()
        first = a.session.name
        child = a.fork_session("ветка")
        self.assertEqual(a.session.name, "ветка")
        a.messages.append(U("только в ветке"))
        a.save()
        self.assertEqual(len(Session(first).load()[0]), 1)
        self.assertEqual(len(Session("ветка").load()[0]), 2)
        a.new_session("чистая")
        self.assertEqual(a.messages, [])
        meta = a.open_session(Session("ветка"))
        self.assertEqual(len(a.messages), 2)
        self.assertEqual(meta["forked_from"], first)
        with self.assertRaises(FileExistsError):
            a.new_session("ветка")
        with self.assertRaises(FileExistsError):
            a.fork_session("чистая")

    def test_continuing_after_open_appends_without_rewriting(self):
        a = self.anthropic_agent()
        self.srv.replies.append(fs.anthropic_text("ответ"))
        a.ask("вопрос")
        name = a.session.name
        b = self.anthropic_agent()
        b.open_session(Session(name))
        size = b.session.path.stat().st_size
        self.srv.replies.append(fs.anthropic_text("ещё ответ"))
        b.ask("второй вопрос")
        kinds = [e["t"] for e in lines(b.session)]
        self.assertNotIn("truncate", kinds)                          # ничего не переписывалось
        self.assertGreater(b.session.path.stat().st_size, size)
        self.assertEqual(len(Session(name).load()[0]), 4)


@unittest.skipUnless(sys.platform == "win32", "нужен Windows и PowerShell")
class KillTests(Base):
    def test_session_survives_kill_during_tool_call(self):
        """Критерий вехи: возобновление после жёсткого убийства процесса посреди команды."""
        self.srv.replies.append(fs.openai_tool(TOOL_NAME, json.dumps({"command": "Start-Sleep 90"})))
        env = dict(os.environ, VOLYA_HOME=self.tmp.name, VOLYA_BASE_URL=self.srv.url + "/v1",
                   PYTHONPATH=str(Path(__file__).resolve().parent.parent), PYTHONIOENCODING="utf-8")
        p = subprocess.Popen([sys.executable, "-m", "volya", "-s", "убитая", "-p", "сделай долгое"],
                             env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            path = Path(self.tmp.name) / "sessions" / "убитая.jsonl"
            end = time.time() + 30
            while time.time() < end:
                if path.exists() and "tool_use" in path.read_text(encoding="utf-8"):
                    break
                time.sleep(0.3)
            self.assertIn("tool_use", path.read_text(encoding="utf-8"), "сессия не успела записать вызов команды")
        finally:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)   # жёсткое убийство
            p.wait(timeout=15)
        msgs, _, _ = Session("убитая").load()
        self.assertEqual(msgs[-1]["role"], "assistant")                # хвост: команда без результата
        a = self.openai_agent()
        a.open_session(Session("убитая"))
        self.assertEqual(a.messages[-1]["content"][0]["content"], INTERRUPTED)
        self.srv.replies.append(fs.openai_text("поняла, команда была прервана"))
        self.assertTrue(a.ask("что случилось?"))
        sent = self.srv.requests[-1][1]["messages"]
        self.assertEqual([m["role"] for m in sent], ["system", "user", "assistant", "tool", "user"])


if __name__ == "__main__":
    unittest.main()
