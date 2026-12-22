import sys
import os
import unittest

from volya import tools, winproc

WIN = sys.platform == "win32"


class CancelTests(unittest.TestCase):
    @unittest.skipUnless(WIN, "нужен PowerShell")
    def test_cancelled_command_is_killed_quickly(self):
        import time
        started = time.monotonic()
        out = tools.run_command({"command": "Start-Sleep -Seconds 30"}, cancel=lambda: True)
        self.assertLess(time.monotonic() - started, 10)      # не досыпает свои 30 секунд
        self.assertIn("[interrupted by user]", out)


class LimitTests(unittest.TestCase):
    def test_short_unchanged(self):
        self.assertEqual(tools.limit_output("abc", 10, save=False), "abc")

    def test_long_keeps_head_and_tail(self):
        s = "A" * 100 + "B" * 100
        out = tools.limit_output(s, 50, save=False)
        self.assertTrue(out.startswith("A" * 25))
        self.assertTrue(out.endswith("B" * 25))
        self.assertIn("truncated 150 chars", out)

    def test_missing_command(self):
        self.assertIn("[error", tools.run_command({}))
        self.assertIn("raw arguments", tools.run_command({"_invalid_json": '{"command": "x'}))
        self.assertIn("[error", tools.run_command({"command": "   "}))


@unittest.skipUnless(WIN, "нужен PowerShell")
class PowerShellTests(unittest.TestCase):
    def test_utf8_roundtrip(self):
        out = winproc.run_powershell("'привет, мир'")
        self.assertIn("привет, мир", out)
        self.assertIn("[exit 0]", out)

    def test_exit_code_and_stderr(self):
        out = winproc.run_powershell("Write-Error 'плохо'; exit 3")
        self.assertIn("плохо", out)
        self.assertIn("[exit 3]", out)

    def test_timeout(self):
        out = winproc.run_powershell("Start-Sleep 20", timeout=1)
        self.assertIn("timeout after 1s", out)

    def test_cwd(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            out = winproc.run_powershell("(Get-Location).Path", cwd=d)
            self.assertIn(os.path.realpath(d).lower(), out.lower())   # на CI TEMP задан коротким именем RUNNER~1

    def test_stdin_closed(self):
        out = winproc.run_powershell("[Console]::In.ReadLine() -eq $null", timeout=10)
        self.assertIn("True", out)

    def test_invalid_timeout_falls_back(self):
        out = tools.run_command({"command": "'ok'", "timeout": -5})
        self.assertIn("ok", out)


if __name__ == "__main__":
    unittest.main()
