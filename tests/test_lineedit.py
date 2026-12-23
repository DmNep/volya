from volya.tools import TOOL_NAME
import tempfile
import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from volya import lineedit as le
from volya.lineedit import (ALT, CTRL, EOF, HINT, SHIFT, SUBMIT, VK_BACK, VK_DOWN, VK_LEFT, VK_RETURN,
                            VK_RIGHT, VK_TAB, VK_UP, Buffer, Editor, History, Key, apply_key, offer, read_message,
                            render, reply_text)

from .termsim import Term


def typed(ed, s, paste=False):
    for ch in s:
        apply_key(ed, Key(0, ch), paste)


ENTER = Key(VK_RETURN, "\r")
SHIFT_ENTER = Key(VK_RETURN, "\r", SHIFT)


class BufferTests(unittest.TestCase):
    def test_edit_and_move(self):
        b = Buffer()
        b.insert("привет")
        b.left(); b.left()
        b.insert("-")
        self.assertEqual((b.text, b.pos), ("прив-ет", 5))
        b.backspace()
        b.delete()
        self.assertEqual(b.text, "привт")

    def test_up_down_keep_column(self):
        b = Buffer("abcdef\nxy\n12345")
        b.pos = 5                       # abcde|f
        self.assertTrue(b.down())
        self.assertEqual(b.pos, 7 + 2)  # короткая строка: конец строки xy
        self.assertTrue(b.down())
        self.assertEqual(b.text[b.pos:], "345")   # в строке 12345 колонка 2 -> после 12
        self.assertFalse(b.down())
        self.assertTrue(b.up()); self.assertTrue(b.up())
        self.assertFalse(b.up())

    def test_words(self):
        b = Buffer("один два  три")
        b.word_left()
        self.assertEqual(b.text[b.pos:], "три")
        b.word_left()
        self.assertEqual(b.text[b.pos:], "два  три")
        b.kill_word_back()
        self.assertEqual(b.text, "два  три")
        b.word_right()
        self.assertEqual(b.pos, 3)

    def test_kill_line_parts(self):
        b = Buffer("ab\ncdef")
        b.pos = 5
        b.kill_to_line_end()
        self.assertEqual(b.text, "ab\ncd")
        b.kill_to_line_start()
        self.assertEqual(b.text, "ab\n")
        b.kill_to_line_start()       # уже в начале строки: убирает перевод строки
        self.assertEqual(b.text, "ab")


class KeyTests(unittest.TestCase):
    def test_enter_submits_shift_enter_adds_line(self):
        ed = Editor()
        typed(ed, "абзац")
        self.assertIsNone(apply_key(ed, SHIFT_ENTER))
        typed(ed, "второй")
        self.assertEqual(ed.buf.text, "абзац\nвторой")
        self.assertEqual(apply_key(ed, ENTER), SUBMIT)

    def test_other_newline_variants(self):
        for key in (Key(VK_RETURN, "\r", ALT), Key(VK_RETURN, "\n", CTRL), Key(0x4A, "\n", CTRL)):
            ed = Editor()
            typed(ed, "a")
            apply_key(ed, key)
            self.assertEqual(ed.buf.text, "a\n", key)

    def test_paste_turns_enter_into_newline(self):
        ed = Editor()
        typed(ed, "строка1", paste=True)
        self.assertIsNone(apply_key(ed, ENTER, paste=True))
        typed(ed, "строка2", paste=True)
        self.assertEqual(ed.buf.text, "строка1\nстрока2")
        self.assertEqual(apply_key(ed, ENTER, paste=False), SUBMIT)   # последний Enter без очереди - отправка

    def test_ctrl_c_and_d(self):
        ed = Editor()
        typed(ed, "abc")
        self.assertIsNone(apply_key(ed, Key(0x43, "\x03", CTRL)))
        self.assertEqual(ed.buf.text, "")
        self.assertEqual(apply_key(ed, Key(0x43, "\x03", CTRL)), EOF)
        self.assertEqual(apply_key(ed, Key(0x44, "\x04", CTRL)), EOF)
        typed(ed, "ab")
        ed.buf.left()
        apply_key(ed, Key(0x44, "\x04", CTRL))        # Ctrl+D при тексте удаляет символ
        self.assertEqual(ed.buf.text, "a")

    def test_altgr_char_is_text_not_ctrl(self):
        ed = Editor()
        apply_key(ed, Key(0x51, "@", le.LCTRL | le.RALT))
        self.assertEqual(ed.buf.text, "@")

    def test_ctrl_shortcuts(self):
        ed = Editor()
        typed(ed, "hello world")
        apply_key(ed, Key(0x57, "\x17", CTRL))          # Ctrl+W
        self.assertEqual(ed.buf.text, "hello ")
        apply_key(ed, Key(0x41, "\x01", CTRL))          # Ctrl+A
        self.assertEqual(ed.buf.pos, 0)
        apply_key(ed, Key(0x45, "\x05", CTRL))          # Ctrl+E
        self.assertEqual(ed.buf.pos, 6)
        apply_key(ed, Key(VK_BACK, "\x7f", CTRL))       # Ctrl+Backspace
        self.assertEqual(ed.buf.text, "")

    def test_arrows_and_history(self):
        h = History()
        h.add("первое"); h.add("второе\nс переносом")
        ed = Editor(h)
        typed(ed, "черновик")
        apply_key(ed, Key(VK_UP))
        self.assertEqual(ed.buf.text, "второе\nс переносом")
        apply_key(ed, Key(VK_UP))                       # внутри многострочного текста - по строкам
        self.assertEqual(ed.buf.text, "второе\nс переносом")
        apply_key(ed, Key(VK_UP))                       # теперь на первой строке - дальше по истории
        self.assertEqual(ed.buf.text, "первое")
        apply_key(ed, Key(VK_DOWN))
        apply_key(ed, Key(VK_DOWN))
        self.assertEqual(ed.buf.text, "черновик")       # вернулись к черновику

    def test_left_right_ctrl(self):
        ed = Editor()
        typed(ed, "a b")
        apply_key(ed, Key(VK_LEFT, "", CTRL))
        self.assertEqual(ed.buf.pos, 2)
        apply_key(ed, Key(VK_RIGHT))
        self.assertEqual(ed.buf.pos, 3)

    def test_tab_completion(self):
        names = ["clear", "cwd", "help"]
        ed = Editor(completer=lambda p: [n for n in names if n.startswith(p)])
        typed(ed, "/he")
        apply_key(ed, Key(VK_TAB, "\t"))
        self.assertEqual(ed.buf.text, "/help ")
        ed = Editor(completer=lambda p: [n for n in names if n.startswith(p)])
        typed(ed, "/c")
        self.assertEqual(apply_key(ed, Key(VK_TAB, "\t")), HINT)
        self.assertEqual(ed.hint, ["clear", "cwd"])
        typed(ed, "l")
        apply_key(ed, Key(VK_TAB, "\t"))
        self.assertEqual(ed.buf.text, "/clear ")

    def test_tab_in_plain_text_inserts_spaces(self):
        ed = Editor(completer=lambda p: [])
        typed(ed, "x")
        apply_key(ed, Key(VK_TAB, "\t"))
        self.assertEqual(ed.buf.text, "x    ")


class HistoryTests(unittest.TestCase):
    def test_persist_dedupe_limit(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sub" / "history"
            h = History(p)
            h.add("один"); h.add("один"); h.add("  "); h.add("два\nстроки")
            self.assertEqual(History(p).items, ["один", "два\nстроки"])
            for i in range(History.LIMIT + 5):
                h.add(f"x{i}")
            self.assertEqual(len(History(p).items), History.LIMIT)


class FakeReader:
    def __init__(self, *lines):
        self.lines = list(lines)
        self.prompts = []
        self.idles = []

    def read(self, prompt, ghost="", idle=None):
        self.prompts.append(prompt)
        self.idles.append(idle)
        return self.lines.pop(0)


class ReadMessageTests(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(read_message(FakeReader("привет")), "привет")

    def test_one_line_block(self):
        self.assertEqual(read_message(FakeReader('"""один\nдва"""')), "один\nдва")

    def test_multi_read_block(self):
        r = FakeReader('"""', "первая", "вторая", 'конец"""')
        self.assertEqual(read_message(r), "первая\nвторая\nконец")
        self.assertEqual(r.prompts[1:], [le.CONT] * 3)

    def test_block_text_on_opening_line(self):
        r = FakeReader('"""начало', 'конец"""')
        self.assertEqual(read_message(r), "начало\nконец")

    def test_idle_timeout_means_nothing_was_typed(self):
        r = FakeReader(None)
        self.assertIsNone(read_message(r, "заметка> ", idle=8))
        self.assertEqual(r.idles, [8])                 # таймаут дошёл до читалки только у первого приглашения


class SubmittedTests(unittest.TestCase):
    """Пустой Enter - не отправка: останавливать работу из-за него незачем."""

    def test_text_then_enter_is_a_submission(self):
        self.assertTrue(le.line_submitted([(0, "п"), (0, "р"), (0, "и"), (le.VK_RETURN, "\r")]))

    def test_empty_enter_is_not(self):
        self.assertFalse(le.line_submitted([(le.VK_RETURN, "\r")]))
        self.assertFalse(le.line_submitted([(0, " "), (0, " "), (le.VK_RETURN, "\r")]))

    def test_text_without_enter_is_not(self):
        self.assertFalse(le.line_submitted([(0, "о"), (0, "й")]))

    def test_backspace_can_erase_the_whole_line(self):
        self.assertFalse(le.line_submitted([(0, "а"), (le.VK_BACK, ""), (le.VK_RETURN, "\r")]))
        self.assertTrue(le.line_submitted([(0, "а"), (0, "б"), (le.VK_BACK, ""), (le.VK_RETURN, "\r")]))

    def test_empty_line_then_a_real_one(self):
        pairs = [(le.VK_RETURN, "\r"), (0, "x"), (le.VK_RETURN, "\r")]
        self.assertTrue(le.line_submitted(pairs))


class FakeCon:
    """Подставная консоль для Reader.read: отдаёт заранее заданные клавиши и помнит таймауты."""

    def __init__(self, keys):
        self.keys = list(keys)
        self.timeouts = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read_key(self, timeout=None):
        self.timeouts.append(timeout)
        if not self.keys:
            return le.TIMEOUT
        return self.keys.pop(0)

    def has_pending_keydown(self):
        return False                      # вставки из буфера тут нет


class IdlePromptTests(unittest.TestCase):
    """Пустое приглашение исчезает само; начатый текст висит сколько угодно."""

    def prompt(self, keys):
        r = object.__new__(le.Reader)
        r.history, r.completer, r.console = le.History(), None, FakeCon(keys)
        out = io.StringIO()
        with redirect_stdout(out):
            result = r.read("заметка> ", idle=8)
        return result, r.console.timeouts, out.getvalue()

    def test_empty_buffer_times_out_and_clears_the_prompt(self):
        result, timeouts, out = self.prompt([])
        self.assertIsNone(result)
        self.assertEqual(timeouts, [8])
        self.assertIn("\x1b[2K", out)                  # приглашение стёрто

    def test_typed_text_waits_as_long_as_it_takes(self):
        keys = [le.Key(0, "п", 0), le.Key(le.VK_RETURN, "\r", 0)]
        result, timeouts, _ = self.prompt(keys)
        self.assertEqual(result, "п")
        self.assertEqual(timeouts, [8, None])          # как только текст есть, таймаута нет

    def test_erased_text_makes_the_prompt_time_out_again(self):
        keys = [le.Key(0, "п", 0), le.Key(le.VK_BACK, "", 0)]
        result, timeouts, _ = self.prompt(keys)
        self.assertIsNone(result)
        self.assertEqual(timeouts, [8, None, 8])       # стёр под ноль - снова ждём 8 секунд


class RenderTests(unittest.TestCase):
    """Прогоняем ANSI-вывод через эмулятор терминала."""

    def draw(self, cols, steps):
        """steps: список (text, pos); перерисовка идёт поверх предыдущей, как в реальном редакторе."""
        term, row = Term(cols), 0
        for text, pos in steps:
            seq, row, total = render(text, pos, cols, row)
            term.feed(seq)
        return term, row

    def test_single_line(self):
        term, row = self.draw(40, [("", 0), ("при", 3), ("привет", 6)])
        self.assertEqual(term.lines(), ["> привет"])
        self.assertEqual((term.r, term.c), (0, 8))

    def test_cursor_in_middle(self):
        term, _ = self.draw(40, [("привет", 6), ("привет", 3)])
        self.assertEqual((term.r, term.c), (0, 2 + 3))

    def test_multiline_cursor_and_redraw_in_place(self):
        steps = [("a", 1), ("a\nb", 3), ("a\nbc", 4), ("a\nbc", 1)]
        term, row = self.draw(40, steps)
        self.assertEqual(term.lines(), ["> a", "· bc"])
        self.assertEqual((term.r, term.c, row), (0, 3, 0))
        term, _ = self.draw(40, steps[:3] + [("a\nbc\nd", 6)])
        self.assertEqual(term.lines(), ["> a", "· bc", "· d"])
        self.assertEqual((term.r, term.c), (2, 3))

    def test_wrapping_long_line(self):
        text = "x" * 25                      # префикс 2 + 25 = 27 ячеек при ширине 10 -> 3 строки
        term, row = self.draw(10, [("", 0), (text, 25)])
        self.assertEqual(term.lines(), ["> xxxxxxxx", "xxxxxxxxxx", "xxxxxxx"])
        self.assertEqual((term.r, term.c), (2, 7))
        term, _ = self.draw(10, [("", 0), (text, 25), (text, 5)])        # курсор в первой строке после длинной
        self.assertEqual((term.r, term.c), (0, 7))

    def test_shrinking_clears_old_rows(self):
        term, _ = self.draw(10, [("x" * 25, 25), ("x", 1)])
        self.assertEqual(term.lines(), ["> x"])

    def test_exact_fill_line(self):
        term, row = self.draw(10, [("", 0), ("a" * 8, 8)])               # ровно 10 ячеек вместе с префиксом
        self.assertEqual(term.lines(), ["> aaaaaaaa"])
        self.assertEqual(term.r, 0)
        term, _ = self.draw(10, [("", 0), ("a" * 8, 8), ("a" * 9, 9)])
        self.assertEqual(term.lines(), ["> aaaaaaaa", "a"])
        self.assertEqual((term.r, term.c), (1, 1))

    def test_wide_characters(self):
        term, _ = self.draw(10, [("日本語", 3)])
        self.assertEqual((term.r, term.c), (0, 2 + 6))

    def test_block_on_redraw_after_other_output_above(self):
        term = Term(30)
        term.feed("ответ модели\r\n")
        seq, row, _ = render("a\nb", 3, 30, 0)
        term.feed(seq)
        seq, row, _ = render("a\nb!", 4, 30, row)
        term.feed(seq)
        self.assertEqual(term.lines(), ["ответ модели", "> a", "· b!"])

    def test_ghost_sits_in_the_empty_line_and_cursor_stays_at_the_start(self):
        term = Term(40)
        seq, row, _ = render("", 0, 40, 0, ghost="Начать с первого пункта")
        term.feed(seq)
        self.assertEqual(term.lines(), ["> Начать с первого пункта"])
        self.assertEqual((term.r, term.c, row), (0, 2, 0))
        seq, row, _ = render("я", 1, 40, row, ghost="Начать с первого пункта")
        term.feed(seq)
        self.assertEqual(term.lines(), ["> я"])
        self.assertEqual((term.r, term.c), (0, 3))

    def test_long_ghost_stays_on_one_line(self):
        term = Term(12)
        seq, _, total = render("", 0, 12, 0, ghost="Начать с первого пункта плана")
        term.feed(seq)
        self.assertEqual(total, 1)
        self.assertEqual(term.lines(), ["> Начать с …"])
        self.assertEqual((term.r, term.c), (0, 2))


class GhostKeyTests(unittest.TestCase):
    def test_tab_accepts_ghost_and_typing_discards_it_until_the_line_is_empty(self):
        ed = Editor(ghost="Начать с первого пункта")
        self.assertEqual(apply_key(ed, ENTER), SUBMIT)
        self.assertEqual(ed.buf.text, "")
        apply_key(ed, Key(VK_TAB, "\t"))
        self.assertEqual((ed.buf.text, ed.buf.pos), ("Начать с первого пункта", len("Начать с первого пункта")))
        ed = Editor(ghost="Начать с первого пункта")
        typed(ed, "а")
        self.assertEqual(ed.buf.text, "а")
        apply_key(ed, Key(VK_BACK, "\x08"))
        self.assertEqual(ed.buf.text, "")
        apply_key(ed, Key(VK_TAB, "\t"))
        self.assertEqual(ed.buf.text, "Начать с первого пункта")

    def test_tab_still_completes_slash_commands(self):
        ed = Editor(completer=lambda p: ["help"], ghost="Начать")
        typed(ed, "/he")
        apply_key(ed, Key(VK_TAB, "\t"))
        self.assertEqual(ed.buf.text, "/help ")


class PosixReaderTests(unittest.TestCase):
    """Разбор escape-последовательностей POSIX: Ctrl+стрелка и чужеродные последовательности."""

    class Fake(le.PosixReader):
        def __init__(self, data):
            self.data, self._fd = list(data), 0

        def _read1(self):
            return self.data.pop(0) if self.data else b""

    def key(self, data):
        reader = self.Fake(data)
        key = reader.read_key()
        while key is None:                    # Reader.read пропускает такие нажатия
            key = reader.read_key()
        return key

    def test_ctrl_arrows_become_ctrl_keys(self):
        self.assertEqual(self.key([b"\x1b", b"[", b"1", b";", b"5", b"C", b"\r"]), Key(VK_RIGHT, "", CTRL))
        self.assertEqual(self.key([b"\x1b", b"[", b"1", b";", b"5", b"D", b"\r"]), Key(VK_LEFT, "", CTRL))

    def test_plain_sequences_still_work(self):
        self.assertEqual(self.key([b"\x1b", b"[", b"B", b"\r"]), Key(VK_DOWN, "", 0))
        self.assertEqual(self.key([b"\x1b", b"[", b"3", b"~", b"\r"]), Key(0x2E, "", 0))

    def test_unknown_sequence_is_skipped_not_crashing(self):
        self.assertEqual(self.key([b"\x1b", b"[", b"1", b";", b"2", b"C", b"x", b"\r"]).ch, "x")


class OfferTests(unittest.TestCase):
    def test_last_action_is_the_offer(self):
        text = "План из трёх шагов готов.\nНачать с первого пункта."
        self.assertEqual(offer(text), "Начать с первого пункта")

    def test_first_choice_is_the_offer_when_the_ending_only_asks(self):
        text = ("Что делать? Варианты:\n"
                "1. Я больше не трогаю GPU вообще — ты сам гоняешь стресс-тест.\n"
                "2. Что-то другое.\n"
                "Скажи, как продолжить.")
        self.assertEqual(offer(text), "Я больше не трогаю GPU вообще")

    def test_question_and_finished_result_are_not_offers(self):
        self.assertEqual(offer("Хотите, прогоню OCR по скриншоту?"), "")
        self.assertEqual(offer("Готово — скриншот сохранён."), "")
        self.assertEqual(offer("Скорость света в вакууме — 299 792 458 м/с."), "")

    def test_reply_text_skips_a_trailing_tool_call(self):
        messages = [
            {"role": "assistant", "content": [
                {"type": "text", "text": "Сначала проверю окно.\nОткрыть блокнот"},
                {"type": "tool_use", "id": "1", "name": TOOL_NAME, "input": {}},
            ]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "1", "content": "ok"}]},
        ]
        self.assertEqual(offer(reply_text(messages)), "Открыть блокнот")


if __name__ == "__main__":
    unittest.main()
