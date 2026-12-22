"""Пути в ответе становятся ссылками терминала, видимый текст не меняется."""
import io
import os
import re
import unittest
from unittest import mock

from volya.ui import Console, Linker, linkify

_OSC = re.compile(r"\x1b]8;;.*?\x07")


def visible(s):
    return _OSC.sub("", s)


class Tty(io.StringIO):
    def isatty(self):
        return True


class LinkTests(unittest.TestCase):
    def test_quoted_path_from_the_answer(self):
        src = "Открой 'C:\\Users\\term-17\\preview_rdp_v1.png' — и скажи"
        out, rest = linkify(src)
        self.assertEqual(rest, "")
        self.assertEqual(visible(out), src)
        self.assertIn("\x1b]8;;file:///C:/Users/term-17/preview_rdp_v1.png\x07", out)
        self.assertIn("preview_rdp_v1.png\x1b]8;;\x07'", out)

    def test_sentence_dot_stays_outside(self):
        src = "смотри C:\\a\\b.png."
        out, _ = linkify(src)
        self.assertEqual(visible(out), src)
        self.assertTrue(out.endswith("\x07."))
        self.assertNotIn("b.png.\x1b]8;;", out)

    def test_quoted_path_with_spaces(self):
        src = '"C:\\Program Files\\a.png"'
        out, _ = linkify(src)
        self.assertEqual(visible(out), src)
        self.assertIn("file:///C:/Program%20Files/a.png", out)

    def test_parent_directory_and_second_path(self):
        src = "C:\\foo\\..\\bar.txt и D:\\other.doc"
        out, _ = linkify(src)
        self.assertEqual(visible(out), src)
        self.assertIn("file:///C:/foo/../bar.txt", out)
        self.assertIn("file:///D:/other.doc", out)

    def test_bare_drive_is_not_a_link(self):
        src = "диск C:\\ тут"
        out, _ = linkify(src)
        self.assertEqual(out, src)

    def test_stream_joins_a_path_cut_in_half(self):
        linker = Linker()
        head = linker.feed("Открой 'C:\\Us")
        tail = linker.feed("ers\\a.png' дальше")
        done = linker.flush()
        whole = head + tail + done
        self.assertEqual(visible(whole), "Открой 'C:\\Users\\a.png' дальше")
        self.assertIn("file:///C:/Users/a.png", whole)
        self.assertNotIn("file:///", head)

    def test_work_is_gray_and_thinking_stays_dim(self):
        out = Tty()
        console = Console(out)
        console.thinking("думаю")
        console.end()
        console.work("$ Get-ChildItem")
        console.line("файл")
        text = out.getvalue()
        self.assertIn("\033[2mдумаю\033[0m", text)
        self.assertIn("\033[90m$ Get-ChildItem\033[0m", text)
        self.assertNotIn("\033[90mфайл", text)
        self.assertNotIn("\033[2m$ ", text)

    def test_tty_links_and_pipe_does_not(self):
        src = "C:\\Users\\term-17\\preview_rdp_v1.png"
        tty, pipe = Tty(), io.StringIO()
        for out, expect in ((tty, True), (pipe, False)):
            console = Console(out)
            console.text("смотри ")
            console.text(src)
            console.end()
            text = out.getvalue()
            self.assertEqual(visible(text), "смотри " + src + "\n")
            self.assertEqual("file:///" in text, expect)

class TitleMarkTests(unittest.TestCase):
    """Квадратик "готово" в заголовке и спиннер, который его снимает при новой задаче."""

    def test_done_mark_is_appended_to_the_title(self):
        from volya import ui
        seen = []
        with mock.patch.object(ui, "set_title", side_effect=seen.append), \
                mock.patch.object(ui, "_flash"):
            ui.mark_done("Volya - harness")
            ui.unmark_done("Volya - harness " + ui.DONE_MARK)
        self.assertEqual(seen, ["Volya - harness " + ui.DONE_MARK, "Volya - harness"])
        seen.clear()
        with mock.patch.object(ui, "set_title", side_effect=seen.append), \
                mock.patch.object(ui, "_flash"):
            ui.unmark_done("Volya - harness" + ui.DONE_MARK)          # заголовок без пробела - тоже снимаем
            ui.unmark_done("Volya - harness \u28ff")                  # и прежний квадратик 2x4
        self.assertEqual(seen, ["Volya - harness", "Volya - harness"])

    def test_mark_is_the_same_cell_as_a_spinner_frame(self):
        from volya import spin, ui
        dots = bin(ord(ui.DONE_MARK) - 0x2800).count("1")
        self.assertEqual(dots, 6)                                     # 2x3, как кадр спиннера, а не 2x4
        self.assertNotIn(ui.DONE_MARK, spin._frames)                  # при этом ни один кадр с ним не совпадает

    def test_spinner_strips_the_done_mark_of_a_previous_answer(self):
        from volya import spin, ui
        seen = []
        with mock.patch.object(spin, "_title_get", return_value="Volya - harness " + ui.DONE_MARK), \
                mock.patch.object(spin, "_title_set", side_effect=seen.append), \
                mock.patch.object(spin, "_flash"):
            b = spin.busy(speed=0.01)
            b.__enter__()
            b.__exit__(None, None, None)
        self.assertTrue(seen)
        self.assertFalse([s for s in seen if ui.DONE_MARK in s])     # квадратик снят до первого кадра
        self.assertEqual(seen[-1], "Volya - harness")               # и после работы заголовок чистый


@unittest.skipUnless(os.name == "nt", "Windows API")
class FocusTests(unittest.TestCase):
    """Какое окно активно: консоль или окно терминала, в котором открыта наша вкладка."""

    def focused(self, foreground, console_hwnd=111, ancestors=(1, 42), title="Volya - harness \u28ff"):
        from volya import ui
        with mock.patch.object(ui, "_foreground", return_value=foreground), \
                mock.patch.object(ui, "_console_window", return_value=console_hwnd), \
                mock.patch.object(ui, "_ancestors", return_value=frozenset(ancestors)), \
                mock.patch.object(ui, "get_title", return_value=title):
            return ui.window_focused()

    def test_own_console_window_is_focused(self):
        self.assertTrue(self.focused((111, 99, "чужой заголовок")))

    def test_windows_terminal_tab_with_our_title_is_focused(self):
        self.assertTrue(self.focused((555, 42, "Volya - harness \u28ff")))    # 42 - терминал-предок

    def test_another_tab_or_window_of_the_same_terminal_is_not(self):
        self.assertFalse(self.focused((555, 42, "Volya - другое repo \u28ff")))   # заголовок чужой вкладки

    def test_another_application_is_not(self):
        self.assertFalse(self.focused((555, 7, "Volya - harness \u28ff")))    # 7 - не наш предок

    def test_no_foreground_window(self):
        self.assertFalse(self.focused(None))

    def test_ancestors_include_our_own_process(self):
        from volya import ui
        self.assertIn(os.getpid(), ui._ancestors())


class SoundTests(unittest.TestCase):
    """Сигналы: оба WAV-буфера собираются (у ошибки была необъявленная пауза)."""

    def test_both_signals_render_to_wav(self):
        from volya import _sound
        for key in ("ok", "error"):
            data = _sound._wav(key)
            self.assertGreater(len(data), 1000, key)
            self.assertTrue(data.startswith(b"RIFF"), key)
        self.assertNotEqual(_sound._wav("ok"), _sound._wav("error"))


if __name__ == "__main__":
    unittest.main()
