"""Надёжность (веха 0.2): повторы, переполнение контекста, прерывания, дерево процессов, фон, вынос вывода."""
import _thread
import json
import os
import re
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from volya import tools, winproc
from volya.tools import TOOL_NAME

from . import fakeserver as fs
from .helpers import Base

WIN = sys.platform == "win32"


class RetryTests(Base):
    def test_temporary_errors_are_retried_then_succeed(self):
        self.srv.replies += [("error", 500, "x"), ("error", 529, "overloaded"), fs.anthropic_text("ок")]
        a = self.anthropic_agent()
        a.retry_delays = (1, 2, 3)
        self.assertTrue(a.ask("привет"))
        self.assertEqual(a.sleeps, [1, 2])
        self.assertEqual(len(self.srv.requests), 3)
        self.assertIn("[повтор 1/3", self.out.getvalue())
        self.assertIn("[повтор 2/3", self.out.getvalue())
        self.assertEqual(a.messages[-1]["content"], [{"type": "text", "text": "ок"}])

    def test_retries_exhausted(self):
        self.srv.replies += [("error", 503, "a"), ("error", 503, "b"), ("error", 503, "c")]
        a = self.anthropic_agent()
        a.retry_delays = (1, 2)
        self.assertFalse(a.ask("x"))
        self.assertEqual(a.sleeps, [1, 2])
        self.assertIn("[ошибка]", self.out.getvalue())
        self.assertEqual(a.messages, [{"role": "user", "content": "x"}])

    def test_permanent_error_is_not_retried(self):
        self.srv.replies.append(("error", 401, "bad key"))
        a = self.anthropic_agent()
        a.retry_delays = (1, 2)
        self.assertFalse(a.ask("x"))
        self.assertEqual(a.sleeps, [])
        self.assertEqual(len(self.srv.requests), 1)

    def test_stream_cut_midway_is_retried(self):
        partial = fs.anthropic_text("Недо", pieces=["Не", "до"])[:4]       # без завершения
        self.srv.replies += [("drop", partial), fs.anthropic_text("целиком")]
        a = self.anthropic_agent()
        a.retry_delays = (1,)
        self.assertTrue(a.ask("x"))
        self.assertEqual(a.sleeps, [1])
        self.assertEqual(a.messages[-1]["content"], [{"type": "text", "text": "целиком"}])
        self.assertEqual(len(a.messages), 2)         # недописанный ответ в историю не попал

    def test_openai_backend_retries_too(self):
        self.srv.replies += [("error", 502, "bad gateway"), fs.openai_text("готово")]
        a = self.openai_agent()
        a.retry_delays = (1,)
        self.assertTrue(a.ask("x"))
        self.assertEqual(a.sleeps, [1])

    def test_context_overflow_not_retried_and_explained(self):
        self.srv.replies.append(("error", 400, '{"error": "prompt is too long: 250000 tokens > 200000 maximum"}'))
        a = self.anthropic_agent()
        a.retry_delays = (1, 2)
        self.assertFalse(a.ask("x"))
        self.assertEqual(a.sleeps, [])
        self.assertIn("переполнен", self.out.getvalue())
        self.assertIn("/clear", self.out.getvalue())

    def test_overflow_type(self):
        from volya.backends import AnthropicBackend, ContextOverflow
        self.srv.replies.append(("error", 413, "request too large: context length exceeded"))
        with self.assertRaises(ContextOverflow):
            AnthropicBackend("m", "k", self.srv.url).stream("s", [], tools.TOOLS)


class ToolFailureTests(Base):
    def test_tool_exception_becomes_text(self):
        self.srv.replies += [fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "x"})), fs.anthropic_text("ясно")]
        a = self.anthropic_agent()
        with mock.patch.object(tools, "run_command", side_effect=RuntimeError("сломалось")):
            self.assertTrue(a.ask("x"))
        self.assertIn("RuntimeError: сломалось", a.messages[2]["content"][0]["content"])

    def test_interrupt_inside_tool_leaves_valid_history(self):
        self.srv.replies.append(fs.anthropic_tool(TOOL_NAME, json.dumps({"command": "sleep"})))
        a = self.anthropic_agent()
        with mock.patch.object(tools, "run_command", side_effect=KeyboardInterrupt):
            self.assertFalse(a.ask("долго"))
        last = a.messages[-1]
        self.assertEqual(last["role"], "user")
        self.assertIn("[interrupted by user]", last["content"][0]["content"])
        self.assertEqual(last["content"][0]["tool_use_id"], "toolu_1")
        # диалог продолжается: следующий запрос уходит без ошибок формата
        self.srv.replies.append(fs.anthropic_text("продолжаем"))
        self.assertTrue(a.ask("дальше"))
        sent = self.srv.requests[-1][1]["messages"]
        self.assertEqual([m["role"] for m in sent], ["user", "assistant", "user", "user"])


class OffloadTests(Base):
    def test_long_output_saved_to_file(self):
        big = "строка номер N\n" * 3000                  # > 20 000 символов
        out = tools.limit_output(big)
        m = re.search(r"saved to (.+?)\]", out)
        self.assertIsNotNone(m, out)
        path = Path(m.group(1))
        self.assertTrue(path.exists())
        self.assertEqual(path.read_text(encoding="utf-8"), big)
        self.assertTrue(str(path).startswith(self.tmp.name))
        self.assertLess(len(out), 21000)

    def test_short_output_untouched_and_no_file(self):
        self.assertEqual(tools.limit_output("мало"), "мало")
        self.assertFalse((Path(self.tmp.name) / "out").exists())

    def test_unwritable_dir_falls_back_to_plain_truncation(self):
        Path(self.tmp.name, "out").write_text("файл вместо папки", encoding="utf-8")       # mkdir упадёт
        out = tools.limit_output("x" * 50000)
        self.assertIn("truncated", out)
        self.assertNotIn("saved to", out)


@unittest.skipUnless(WIN, "нужен Windows и PowerShell")
class ProcessTreeTests(Base):
    def wait_dead(self, pid, seconds=6):
        end = time.time() + seconds
        while time.time() < end:
            if not winproc.is_alive(pid):
                return True
            time.sleep(0.2)
        return False

    def spawn_child_cmd(self, pidfile, tail):
        return (f"$p = Start-Process -FilePath powershell -ArgumentList '-NoProfile','-Command','Start-Sleep 90' "
                f"-PassThru -WindowStyle Hidden; $p.Id | Set-Content -Path '{pidfile}'; {tail}")

    def test_timeout_kills_child_processes(self):
        pidfile = Path(self.tmp.name) / "child.pid"
        out = winproc.run_powershell(self.spawn_child_cmd(pidfile, "Start-Sleep 90"), timeout=4)
        self.assertIn("timeout after 4s", out)
        pid = int(pidfile.read_text().strip())
        self.assertTrue(self.wait_dead(pid), "дочерний процесс пережил таймаут")

    def test_normal_exit_leaves_started_app_running(self):
        pidfile = Path(self.tmp.name) / "child.pid"
        out = winproc.run_powershell(self.spawn_child_cmd(pidfile, "'готово'"), timeout=30)
        self.assertIn("[exit 0]", out)
        pid = int(pidfile.read_text().strip())
        try:
            self.assertTrue(winproc.is_alive(pid), "после нормального завершения запущенное приложение должно жить")
        finally:
            os.system(f"taskkill /T /F /PID {pid} >nul 2>&1")

    def test_ctrl_c_kills_tree_and_reraises(self):
        pidfile = Path(self.tmp.name) / "child.pid"
        threading.Timer(4, _thread.interrupt_main).start()
        with self.assertRaises(KeyboardInterrupt):
            winproc.run_powershell(self.spawn_child_cmd(pidfile, "Start-Sleep 90"), timeout=60)
        pid = int(pidfile.read_text().strip())
        self.assertTrue(self.wait_dead(pid), "дочерний процесс пережил Ctrl+C")

    def test_output_before_timeout_is_kept(self):
        out = winproc.run_powershell("'до таймаута'; Start-Sleep 30", timeout=3)
        self.assertIn("до таймаута", out)


@unittest.skipUnless(WIN, "нужен Windows и PowerShell")
class BackgroundTests(Base):
    def test_background_job_writes_log_and_returns_at_once(self):
        t0 = time.time()
        out = tools.run_command({"command": "'bg-start'; Start-Sleep 2; 'bg-конец'", "background": True})
        self.assertLess(time.time() - t0, 3)
        self.assertIn("background job started", out)
        pid = int(re.search(r"pid=(\d+)", out).group(1))
        log = Path(re.search(r"log: (.+)", out).group(1).strip())
        self.assertTrue(str(log).startswith(self.tmp.name))
        end = time.time() + 20
        text = ""
        while time.time() < end and "bg-конец" not in text:
            time.sleep(0.5)
            text = log.read_text(encoding="utf-8", errors="replace")
        self.assertIn("bg-start", text)
        self.assertIn("bg-конец", text)
        end = time.time() + 5
        while winproc.is_alive(pid) and time.time() < end:
            time.sleep(0.2)
        self.assertFalse(winproc.is_alive(pid))

    def test_background_job_can_be_stopped(self):
        out = tools.run_command({"command": "Start-Sleep 120", "background": True})
        pid = int(re.search(r"pid=(\d+)", out).group(1))
        self.assertTrue(winproc.is_alive(pid))
        os.system(f"taskkill /T /F /PID {pid} >nul 2>&1")
        end = time.time() + 5
        while winproc.is_alive(pid) and time.time() < end:
            time.sleep(0.2)
        self.assertFalse(winproc.is_alive(pid))

    def test_background_flag_must_be_true_boolean(self):
        out = tools.run_command({"command": "'обычный'", "background": "yes"})
        self.assertIn("[exit 0]", out)           # строка вместо true - обычный запуск


if __name__ == "__main__":
    unittest.main()
