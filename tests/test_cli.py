from volya.tools import TOOL_NAME
import io
import shutil
import os
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

from volya import cli, commands, config, ui
from volya.cli import App
from volya.session import Session

from . import fakeserver as fs
from .helpers import Base


class CliBase(Base):
    def setUp(self):
        super().setUp()
        os.environ["VOLYA_BASE_URL"] = self.srv.url + "/v1"

    def main(self, *argv, stdin=None):
        buf = io.StringIO()
        ctx = mock.patch("sys.stdin", io.StringIO(stdin)) if stdin is not None else mock.patch("sys.stdin", sys.stdin)
        with redirect_stdout(buf), ctx:
            code = cli.main(list(argv))
        return code, buf.getvalue()


import sys  # noqa: E402


class FirstRunTests(CliBase):
    def setUp(self):
        super().setUp()
        del os.environ["VOLYA_BASE_URL"]

    def test_hint_without_server_and_key(self):
        for argv in (("-p", "привет"), ("--probe",), ()):
            code, out = self.main(*argv)
            self.assertEqual(code, 1)
            self.assertNotIn("[ошибка]", out)          # ничего не настроено - это не ошибка
            self.assertIn("VOLYA_BASE_URL", out)
            self.assertIn(os.path.join(self.tmp.name, "config.toml"), out)

    def test_error_stays_when_anthropic_was_chosen(self):
        code, out = self.main("-b", "anthropic", "-p", "x")
        self.assertIn("не задан ANTHROPIC_API_KEY", out)
        with open(os.path.join(self.tmp.name, "config.toml"), "w", encoding="utf-8") as f:
            f.write("undo = false" + chr(10))
        self.assertIn("не задан ANTHROPIC_API_KEY", self.main("-p", "x")[1])

    def test_hint_points_to_providers_list(self):
        code, out = self.main("-p", "привет")
        self.assertEqual(code, 1)
        self.assertIn("--providers", out)

    def test_no_hint_when_key_is_set(self):
        os.environ["ANTHROPIC_API_KEY"] = "k"
        out = io.StringIO()
        cli.report_backend_error(cli.Console(out), config.load().backends["anthropic"], "другое")
        self.assertNotIn("VOLYA_BASE_URL", out.getvalue())

    def test_config_with_bom_is_read(self):
        with open(os.path.join(self.tmp.name, "config.toml"), "w", encoding="utf-8-sig") as f:
            f.writelines(x + chr(10) for x in ('default = "s"', '[backend.s]', 'kind = "openai"', 'base_url = "x"'))
        cfg = config.load()
        self.assertEqual((cfg.default, cfg.warnings), ("s", []))


class ProvidersCliTests(CliBase):
    def test_providers_lists_builtins_and_marks_the_key(self):
        os.environ["GROQ_API_KEY"] = "gsk"
        code, out = self.main("--providers")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        groq = next(ln for ln in lines if "GROQ_API_KEY" in ln)
        self.assertTrue(groq.startswith(" * groq"), groq)          # ключ в окружении - со звёздочкой
        self.assertIn("https://api.groq.com/openai/v1", groq)
        openrouter = next(ln for ln in lines if "OPENROUTER_API_KEY" in ln)
        self.assertTrue(openrouter.startswith("   openrouter"), openrouter)
        self.assertIn("config.toml", lines[-1])                     # подсказка про свой бэкенд

    def test_only_available_backends_are_shown(self):
        os.environ["GROQ_API_KEY"] = "gsk"
        names = cli.usable_backends(config.load())
        self.assertIn("groq", names)                                # ключ задан
        self.assertIn("local", names)                               # VOLYA_BASE_URL из CliBase
        self.assertNotIn("openrouter", names)                       # встроенный без ключа не мешает
        self.assertNotIn("anthropic", names)

    def test_unknown_backend_lists_available_ones(self):
        code, out = self.main("-b", "nosuch", "-p", "x")
        self.assertEqual(code, 2)
        self.assertIn("local", out)
        self.assertNotIn("siliconflow", out)                        # а не все встроенные подряд


class AboutDoctorTests(CliBase):
    def test_about_prints_emblem_version_and_links(self):
        code, out = self.main("--about")
        self.assertEqual(code, 0)
        self.assertIn(f"[volya {cli.__version__} |", out)          # эмблема в стиле скобок счётчика
        self.assertIn("философия: минималистичный инструмент и никаких ограничений", out)
        self.assertIn("человек - за свою", out)
        self.assertNotIn("минимальный харнесс", out)
        self.assertIn(f"{len(config.PROVIDERS)} облачных провайдеров", out)
        self.assertIn("github.com/DmNep/volya", out)
        self.assertIn("MIT", out)

    def test_about_needs_no_backend_at_all(self):
        del os.environ["VOLYA_BASE_URL"]
        code, out = self.main("--about")
        self.assertEqual(code, 0)
        self.assertNotIn("[ошибка]", out)

    def test_banner_shows_the_version(self):
        self.srv.replies.append(fs.openai_text("ок"))
        code, out = self.main("-p", "привет")
        self.assertEqual(code, 0)
        self.assertIn(f"[volya {cli.__version__} | local:", out.splitlines()[0])

    def test_doctor_happy_path(self):
        self.srv.models = [{"id": "fake-model", "context_length": 65536}]
        code, out = self.main("--doctor")
        self.assertEqual(code, 0)
        self.assertIn("Python", out)
        self.assertIn("консоль", out)
        self.assertIn("бэкенд: local (по VOLYA_BASE_URL)", out)
        self.assertIn("модель: fake-model", out)
        self.assertIn("сервер: отвечает | окно 65536 tok", out)
        self.assertIn("git", out)
        self.assertIn("сессии:", out)

    def test_doctor_without_a_key_skips_the_server_check(self):
        del os.environ["VOLYA_BASE_URL"]                        # выбран anthropic, ключа нет
        code, out = self.main("--doctor")
        self.assertEqual(code, 0)
        self.assertIn("ключ ANTHROPIC_API_KEY не задан", out)
        self.assertNotIn("сервер:", out)
        self.assertIn("конфиг:", out)

    def test_doctor_reports_a_dead_server(self):
        os.environ["VOLYA_BASE_URL"] = "http://127.0.0.1:1/v1"
        code, out = self.main("--doctor")
        self.assertEqual(code, 1)
        self.assertIn("сервер: не отвечает", out)

    def test_doctor_shows_the_chosen_backend_from_the_key(self):
        del os.environ["VOLYA_BASE_URL"]
        with open(os.path.join(self.tmp.name, "config.toml"), "w", encoding="utf-8") as f:
            f.write(f'[backend.groq]\nkind = "openai"\nbase_url = "{self.srv.url}/v1"\n'
                    'model = "fake-model"\napi_key_env = "GROQ_API_KEY"\n')
        os.environ["GROQ_API_KEY"] = "gsk"
        code, out = self.main("--doctor")
        self.assertEqual(code, 0)
        self.assertIn("бэкенд: groq (выбран по ключу GROQ_API_KEY)", out)
        self.assertIn("ключи в окружении: GROQ_API_KEY", out)


class VersionTests(CliBase):
    def test_short_and_long_flag(self):
        for flag in ("-v", "--version"):
            buf = io.StringIO()
            with redirect_stdout(buf), self.assertRaises(SystemExit) as stop:
                cli.main([flag])
            self.assertEqual((stop.exception.code, buf.getvalue().strip()), (0, f"volya {cli.__version__}"))


class TitleTests(CliBase):
    def test_title_set_while_interactive_and_restored(self):
        seen = []
        with mock.patch.object(cli, "get_title", return_value="прежний"), \
                mock.patch.object(cli, "set_title", side_effect=seen.append):
            code, _ = self.main(stdin="/q\n")
        self.assertEqual(code, 0)
        self.assertEqual(seen, ["Volya - " + os.path.basename(os.getcwd()), "прежний"])

    def test_one_shot_leaves_title_alone(self):
        self.srv.replies.append(fs.openai_text("ок"))
        with mock.patch.object(cli, "set_title", side_effect=AssertionError):
            self.assertEqual(self.main("-p", "x")[0], 0)

    def test_drive_root(self):
        self.assertEqual(cli.window_title("C:\\"), "Volya - C:\\")


@unittest.skipUnless(os.name == "nt", "Windows API")
class FocusWatcherTests(CliBase):
    """Наблюдатель снимает квадратик "готово", когда окно Воли снова становится активным."""

    def setUp(self):
        super().setUp()
        cli._focus_watcher = None
        self.addCleanup(setattr, cli, "_focus_watcher", None)

    def run_watcher(self, state, focus):
        def focused():
            return focus.pop(0) if focus else True

        def unmark(title):
            state["unmarked"] = title
            state["title"] = title.replace(" " + ui.DONE_MARK, "")

        with mock.patch.object(cli, "get_title", side_effect=lambda: state["title"]), \
                mock.patch.object(cli, "window_focused", side_effect=focused), \
                mock.patch.object(cli, "unmark_done", side_effect=unmark), \
                mock.patch("volya.cli.time.sleep"):
            cli.await_focus()
            if cli._focus_watcher is not None:
                cli._focus_watcher.join(timeout=2)

    def test_mark_is_removed_when_the_window_gets_focus(self):
        state = {"title": "Volya - harness " + ui.DONE_MARK}
        self.run_watcher(state, [False, False, True])      # смотрели в другое окно, потом вернулись
        self.assertEqual(state.get("unmarked"), "Volya - harness " + ui.DONE_MARK)
        self.assertEqual(state["title"], "Volya - harness")
        self.assertFalse(cli._focus_watcher.is_alive())

    def test_watcher_stops_when_a_new_task_clears_the_mark(self):
        state = {"title": "Volya - harness"}                # квадратика нет: его сняла новая задача
        self.run_watcher(state, [False, False, False])
        self.assertIsNone(state.get("unmarked"))
        self.assertFalse(cli._focus_watcher.is_alive())


class NotePromptTests(Base):
    """Заметка по ходу работы: подтверждение доставки, отмена, ничего лишнего без нажатия."""

    class FakeConsole:
        def __init__(self, pending):
            self.pending = pending

        def has_pending_keydown(self):
            return self.pending

        def has_pending_enter(self):
            return self.pending

    class FakeReader:
        def __init__(self, text="", pending=True, boom=None):
            self.console = NotePromptTests.FakeConsole(pending)
            self.text, self.boom = text, boom

        def read(self, prompt="", ghost="", idle=None):
            self.idle = idle
            if self.boom:
                raise self.boom
            return self.text

    def poll(self, reader):
        return cli.make_poll_note(reader, self.console)()

    def test_note_is_delivered_and_confirmed(self):
        self.assertEqual(self.poll(self.FakeReader("не трогай tests/")), "не трогай tests/")
        self.assertIn("[заметка ушла модели: не трогай tests/]", self.out.getvalue())

    def test_long_note_is_shortened_only_in_the_confirmation(self):
        note = "а" * 200
        self.assertEqual(self.poll(self.FakeReader(note)), note)          # модели уходит целиком
        self.assertIn("[заметка ушла модели: " + "а" * 59 + "…]", self.out.getvalue())

    def test_empty_note_cancels_silently(self):
        self.assertEqual(self.poll(self.FakeReader("   ")), "")
        self.assertEqual(self.out.getvalue(), "")

    def test_ctrl_c_in_the_note_prompt_aborts_the_turn(self):
        for boom in (EOFError, KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.poll(self.FakeReader(boom=boom))

    def test_idle_timeout_is_silent_and_asks_with_the_timeout(self):
        reader = self.FakeReader(None)                       # приглашение исчезло само: ничего не набрано
        self.assertEqual(self.poll(reader), "")
        self.assertEqual(reader.idle, cli.NOTE_IDLE)
        self.assertEqual(self.out.getvalue(), "")             # ни строчки: мисклик не должен шуметь

    def test_note_needs_the_idle_timeout_only_from_the_reader(self):
        reader = self.FakeReader("не трогай tests/")
        self.poll(reader)
        self.assertEqual(reader.idle, cli.NOTE_IDLE)

    def test_no_key_pressed_means_no_prompt(self):
        self.assertEqual(self.poll(self.FakeReader("не должна уйти", pending=False)), "")
        self.assertEqual(self.out.getvalue(), "")


class DoneMarkTests(CliBase):
    """Квадратик "готово" в шапке: ставится после ответа и не стирается до следующей задачи."""

    class NoSpin:
        """Спиннер не трогаем: он пишет заголовок в обход set_title."""

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def freeze(self):
            pass

        def unfreeze(self):
            pass

    def test_done_mark_is_visible_and_survives_the_next_prompt(self):
        base = "Volya - " + os.path.basename(os.getcwd())
        self.srv.replies += [fs.openai_text("первый"), fs.openai_text("второй")]
        current, calls = ["старый заголовок"], []

        def get():
            return current[0]

        def put(text):
            calls.append(text)
            current[0] = text

        with mock.patch.object(cli, "get_title", side_effect=get), \
                mock.patch.object(cli, "set_title", side_effect=put), \
                mock.patch.object(ui, "set_title", side_effect=put), \
                mock.patch.object(cli, "await_focus"), \
                mock.patch("volya.loop.busy", self.NoSpin):
            code, _ = self.main(stdin="раз\nдва\n/q\n")
        self.assertEqual(code, 0)
        self.assertEqual(calls[0], base)
        self.assertEqual(calls.count(base + " " + ui.DONE_MARK), 2, calls)   # по квадратику на каждый ответ
        self.assertEqual(calls.count(base), 1, calls)                    # подпись без квадратика - только в начале
        self.assertEqual(calls[-1], "старый заголовок")                  # на выходе прежний заголовок возвращён


class SessionFlagsTests(CliBase):
    def test_named_session_created_and_continued(self):
        self.srv.replies += [fs.openai_text("первый ответ"), fs.openai_text("второй ответ")]
        code, out = self.main("-s", "проект", "-p", "привет")
        self.assertEqual(code, 0)
        self.assertIn("сессия проект", out)
        self.assertEqual(len(Session("проект").load()[0]), 2)
        code, out = self.main("-s", "проект", "-p", "ещё вопрос")
        self.assertIn("продолжаю проект: 2 сообщений", out)
        msgs = Session("проект").load()[0]
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant", "user", "assistant"])
        sent = self.srv.requests[1][1]["messages"]                 # вторая отправка содержит прошлый разговор
        self.assertEqual(sent[1]["content"], "привет")

    def test_list(self):
        self.srv.replies.append(fs.openai_text("ок"))
        self.main("-s", "первая", "-p", "вопрос про погоду")
        code, out = self.main("--list")
        self.assertEqual(code, 0)
        self.assertIn("первая", out)
        self.assertIn("вопрос про погоду", out)
        self.assertEqual(len(self.srv.requests), 1)               # --list не ходит к модели

    def test_list_empty(self):
        self.assertIn("нет сохранённых сессий", self.main("--list")[1])

    def test_continue_last(self):
        self.srv.replies += [fs.openai_text("a"), fs.openai_text("b")]
        self.main("-s", "одна", "-p", "x")
        code, out = self.main("-c", "-p", "y")
        self.assertIn("продолжаю одна", out)

    def test_continue_without_sessions(self):
        code, out = self.main("-c", "-p", "x")
        self.assertEqual(code, 2)
        self.assertIn("нет сохранённых сессий", out)

    def test_fork_flag(self):
        self.srv.replies += [fs.openai_text("исходный ответ"), fs.openai_text("ответ в копии")]
        self.main("-s", "исходная", "-p", "вопрос")
        code, out = self.main("--fork", "исходная", "копия", "-p", "продолжение")
        self.assertEqual(code, 0)
        self.assertIn("сессия копия", out)
        self.assertEqual(len(Session("копия").load()[0]), 4)
        self.assertEqual(len(Session("исходная").load()[0]), 2)

    def test_fork_unknown_source(self):
        code, out = self.main("--fork", "нет-такой", "-p", "x")
        self.assertEqual(code, 2)
        self.assertIn("нет сессии", out)

    def test_fork_to_existing_name(self):
        self.srv.replies.append(fs.openai_text("ок"))
        self.main("-s", "а", "-p", "x")
        self.main("-s", "б", "-p", "y") if False else Session("б").sync([], {}, {})
        code, out = self.main("--fork", "а", "б", "-p", "z")
        self.assertEqual(code, 2)

    def test_legacy_sessions_are_migrated_on_start(self):
        import json
        d = config.home() / "sessions"
        d.mkdir(parents=True)
        (d / "старая.json").write_text(json.dumps({"messages": [{"role": "user", "content": "из 0.2"}],
                                                   "usage": {"in": 1, "out": 1, "ctx": 1}}), encoding="utf-8")
        code, out = self.main("--list")
        self.assertIn("старая", out)
        self.assertIn("из 0.2", out)


HAS_GIT = shutil.which("git") is not None


@unittest.skipUnless(HAS_GIT, "нужен git в PATH")
class QueueTests(CliBase):
    def queue_file(self, lines):
        path = os.path.join(self.tmp.name, "tasks.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        return path

    def test_queue_runs_tasks_in_one_session(self):
        self.srv.replies += [fs.openai_text("ответ на первую"), fs.openai_text("ответ на вторую")]
        path = self.queue_file(["первая задача", "# комментарий", "вторая задача"])
        code, out = self.main("--queue", path, "-s", "очередь")
        self.assertEqual(code, 0)
        self.assertIn("ответ на первую", out)
        self.assertIn("ответ на вторую", out)
        self.assertIn("задача 1/2", out)
        self.assertIn("задача 2/2", out)
        # обе задачи и их ответы в одной сессии
        messages, _usage, _meta = Session("очередь").load()
        users = [m["content"] for m in messages if m["role"] == "user"]
        self.assertTrue(any("первая задача" in str(u) for u in users))
        self.assertTrue(any("вторая задача" in str(u) for u in users))

    def test_queue_at_file_is_one_task(self):
        self.srv.replies += [fs.openai_text("ответ на файл")]
        body = os.path.join(self.tmp.name, "big.txt")
        with open(body, "w", encoding="utf-8") as f:
            f.write("строка один\nстрока два")
        code, out = self.main("--queue", "@" + body, "-s", "одна", "-q")
        self.assertEqual(code, 0)
        messages, _usage, _meta = Session("одна").load()
        users = [str(m["content"]) for m in messages if m["role"] == "user"]
        self.assertEqual(sum("строка один" in u for u in users), 1)
        self.assertTrue(any("строка два" in u for u in users))

    def test_queue_missing_and_empty(self):
        code, out = self.main("--queue", os.path.join(self.tmp.name, "нет.txt"), "-p", "x")
        self.assertEqual(code, 2)
        self.assertIn("нет такого файла очереди", out)
        code, out = self.main("--queue", self.queue_file(["# только комментарий"]), "-p", "x")
        self.assertEqual(code, 2)
        self.assertIn("файл очереди пуст", out)

    def test_queue_keeps_task_text_verbatim(self):
        """Пробелы и переводы строк задачи не режутся, а строка "-" не уводит в stdin."""
        self.srv.replies += [fs.openai_text("ответ раз"), fs.openai_text("ответ два")]
        path = self.queue_file(["первая  с  двумя  пробелами", "вторая"])
        code, out = self.main("--queue", path, "-s", "дословно")
        self.assertEqual(code, 0)
        messages, _usage, _meta = Session("дословно").load()
        users = [str(m["content"]) for m in messages if m["role"] == "user"]
        self.assertTrue(any("первая  с  двумя  пробелами" in u for u in users), users)
        self.srv.replies.append(fs.openai_text("ответ на дефис"))
        path = self.queue_file(["-"])
        code, out = self.main("--queue", path, "-s", "дефис", stdin="из stdin\n")
        self.assertEqual(code, 0)
        messages, _usage, _meta = Session("дефис").load()
        self.assertIn("-", [str(m["content"]) for m in messages if m["role"] == "user"])

    def test_queue_quiet_prints_answers(self):
        self.srv.replies += [fs.openai_text("а-ответ"), fs.openai_text("б-ответ")]
        path = self.queue_file(["а", "б"])
        code, out = self.main("--queue", path, "-s", "тихая", "-q")
        self.assertEqual(code, 0)
        self.assertNotIn("очередь:", out)          # служебные строки - в консоль, не в stdout
        self.assertIn("б-ответ", out)              # печатается ответ последней задачи


class FlagsTests(CliBase):
    def test_autocompact_and_undo_shown_in_banner(self):
        self.srv.replies.append(fs.openai_text("ок"))
        code, out = self.main("--undo", "--autocompact", "0.8", "-p", "x")
        self.assertEqual(code, 0)
        self.assertIn("undo", out.splitlines()[0])
        self.assertIn("autocompact 80%", out.splitlines()[0])

    def test_defaults_come_from_config(self):
        (config.home() / "config.toml").write_text("undo = true\nautocompact = 0.6\n", encoding="utf-8")
        self.srv.replies.append(fs.openai_text("ок"))
        code, out = self.main("-p", "x")
        self.assertIn("autocompact 60%", out.splitlines()[0])
        self.assertIn("undo", out.splitlines()[0])

    def test_cli_overrides_config_autocompact(self):
        (config.home() / "config.toml").write_text("autocompact = 0.6\n", encoding="utf-8")
        self.srv.replies.append(fs.openai_text("ок"))
        code, out = self.main("--autocompact", "0", "-p", "x")
        self.assertNotIn("autocompact", out.splitlines()[0])

    def test_undo_refused_in_drive_root(self):
        self.srv.replies.append(fs.openai_text("ок"))
        old = os.getcwd()
        os.chdir(os.path.splitdrive(old)[0] + ("/" if os.name != "nt" else "\\"))
        self.addCleanup(os.chdir, old)
        code, out = self.main("--undo", "-p", "x")
        self.assertEqual(code, 0)
        self.assertIn("откат не включён", out)


class InteractiveSessionCommandsTests(CliBase):
    def test_slash_commands_over_stdin(self):
        self.srv.replies.append(fs.openai_text("ок"))
        code, out = self.main(stdin="привет\n/session\n/new рабочая\n/session\n/q\n")
        self.assertEqual(code, 0)
        self.assertIn("новая сессия рабочая", out)
        self.assertIn("сообщ.", out)

    def test_copy_puts_last_answer_in_clipboard(self):
        self.srv.replies.append(fs.openai_text("ответ для буфера"))
        code, out = self.main("-s", "копи", stdin="привет\n/copy\n/q\n")
        self.assertEqual(code, 0)
        if os.name != "nt":
            self.assertIn("не удалось", out)          # без Windows буфера нет - сообщение, не падение
            return
        import ctypes
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalLock.argtypes = [ctypes.c_void_p]
        k.GlobalUnlock.argtypes = [ctypes.c_void_p]
        u.GetClipboardData.restype = ctypes.c_void_p
        u.GetClipboardData.argtypes = [ctypes.c_uint]
        opened = False
        for _ in range(5):                    # буфер бывает занят другим процессом: пара попыток
            if u.OpenClipboard(None):
                opened = True
                break
            time.sleep(0.05)
        if not opened:
            self.skipTest("clipboard is held by another process")   # не наша ошибка
        try:
            data = u.GetClipboardData(13)             # CF_UNICODETEXT
            self.assertTrue(data)
            text = ctypes.wstring_at(k.GlobalLock(data))
            k.GlobalUnlock(data)
        finally:
            u.CloseClipboard()
        self.assertEqual(text, "ответ для буфера")
        self.assertIn("скопировано", out)

    def test_copy_without_answer_says_nothing(self):
        code, out = self.main("-s", "пустой", stdin="/copy\n/q\n")
        self.assertEqual(code, 0)
        self.assertIn("нечего копировать", out)

    def test_banner_names_the_session(self):
        code, out = self.main("-s", "моя", stdin="/q\n")
        self.assertIn("сессия моя", out.splitlines()[0])


class SessionCommandTests(Base):
    def app(self):
        return App(config.load(), self.openai_agent(), self.console)

    def make(self, name, *texts):
        s = Session(name)
        s.sync([{"role": "user", "content": t} for t in texts], {"in": 0, "out": 0, "ctx": 0},
               {"backend": "local", "model": "m"})
        return s

    def test_list_marks_current_and_switch_by_number_and_name(self):
        import time
        self.make("альфа", "про альфу")
        time.sleep(0.05)
        self.make("бета", "про бету", "ещё")
        app = self.app()
        commands.dispatch(app, "/session")
        out = self.out.getvalue()
        self.assertIn("бета", out)
        self.assertIn("альфа", out)
        self.assertLess(out.index("бета"), out.index("альфа"))            # новые первыми
        commands.dispatch(app, "/session 1")
        self.assertEqual(app.agent.session.name, "бета")
        self.assertEqual(len(app.agent.messages), 2)
        commands.dispatch(app, "/session альфа")
        self.assertEqual(app.agent.session.name, "альфа")
        self.assertEqual(len(app.agent.messages), 1)

    def test_switch_unknown(self):
        app = self.app()
        commands.dispatch(app, "/session нет")
        self.assertIn("нет сессии", self.out.getvalue())
        commands.dispatch(app, "/session 7")
        self.assertEqual(self.out.getvalue().count("нет сессии"), 2)

    def test_switch_warns_about_other_folder(self):
        s = Session("чужая")
        s.sync([{"role": "user", "content": "x"}], {"in": 0, "out": 0, "ctx": 0}, {"cwd": "D:\\где-то\\ещё"})
        app = self.app()
        commands.dispatch(app, "/session чужая")
        self.assertIn("создана в папке D:\\где-то\\ещё", self.out.getvalue())

    def test_new_and_fork_commands(self):
        app = self.app()
        app.agent.messages.append({"role": "user", "content": "до"})
        app.agent.save()
        original = app.agent.session.name
        commands.dispatch(app, "/fork копия")
        self.assertEqual(app.agent.session.name, "копия")
        self.assertEqual(len(app.agent.messages), 1)
        commands.dispatch(app, "/fork копия")
        self.assertIn("уже есть", self.out.getvalue())
        commands.dispatch(app, "/new чистая")
        self.assertEqual((app.agent.session.name, app.agent.messages), ("чистая", []))
        commands.dispatch(app, "/new чистая")
        self.assertEqual(self.out.getvalue().count("уже есть"), 2)
        commands.dispatch(app, "/session " + original)
        self.assertEqual(len(app.agent.messages), 1)

    def test_session_command_prefix_and_ambiguity(self):
        self.assertEqual(commands.resolve("ses", {})[0], "session")
        self.assertEqual(commands.resolve("sk", {})[0], "skills")
        self.assertEqual(commands.resolve("u", {})[0], "undo")
        self.assertEqual(commands.resolve("co", {})[0], "compact")
        self.assertIn("/clear", commands.resolve("c", {})[2])
        self.assertEqual(commands.resolve("n", {})[0], "new")
        self.assertIn("/session", commands.resolve("s", {})[2])


if __name__ == "__main__":
    unittest.main()


class QuietTests(CliBase):
    def test_quiet_prints_only_the_answer(self):
        self.srv.replies += [fs.openai_tool(TOOL_NAME, '{"command": "echo привет"}'), fs.openai_text("готово: привет")]
        code, out = self.main("-q", "-p", "скажи привет")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "готово: привет")

    def test_quiet_error_is_printed_with_nonzero_code(self):
        os.environ["VOLYA_BASE_URL"] = "http://127.0.0.1:9/v1"
        code, out = self.main("-q", "-p", "x")
        self.assertNotEqual(code, 0)
        self.assertTrue(out.strip())

    def test_task_from_stdin_arrives_intact(self):
        self.srv.replies += [fs.openai_text("ок")]
        task = '﻿Задача: найди "кавычки" и\nпереносы, `бэктик` и $dollar\n'
        code, out = self.main("-q", "-p", "-", stdin=task)
        self.assertEqual(code, 0)
        sent = self.srv.requests[0][1]["messages"][-1]["content"]
        self.assertEqual(sent, task.lstrip("﻿"))

    def test_empty_stdin_task_is_refused(self):
        code, out = self.main("-p", "-", stdin="  \n")
        self.assertEqual(code, 2)
        self.assertIn("пустая", out)
