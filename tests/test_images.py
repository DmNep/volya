import base64
import os
import tempfile
import unittest

from volya import images
from volya.backends.anthropic import AnthropicBackend
from volya.backends.openai import to_openai
from volya.i18n import t
from volya.tools import TOOLS

from . import fakeserver as fs
from .helpers import Base


def _png(dirpath, name, payload=b"\x89PNG-tiny"):
    path = os.path.join(dirpath, name)
    with open(path, "wb") as f:
        f.write(payload)
    return path


class PlanTests(unittest.TestCase):
    def test_quoted_png_is_inlined_and_docx_stays_a_path(self):
        with tempfile.TemporaryDirectory() as d:
            png = _png(d, "кадр.png")
            doc = os.path.join(d, "отчёт.docx")
            with open(doc, "wb") as f:
                f.write(b"PK")
            text = f'смотри "{png}" и "{doc}"'
            got, skipped = images.plan(text)
            self.assertEqual(skipped, [])
            self.assertEqual(len(got), 1)
            self.assertEqual(got[0]["mime"], "image/png")
            self.assertEqual(base64.b64decode(got[0]["data"]), b"\x89PNG-tiny")
            self.assertIs(images.openai_content(text)[0]["text"], text)

    def test_missing_path_and_oversize_leave_the_text(self):
        with tempfile.TemporaryDirectory() as d:
            big = _png(d, "huge.png", b"x" * 20)
            text = f'"{big}" "{d}\\нет.png"'
            got, skipped = images.plan(text, limit=10)
            self.assertEqual(got, [])
            self.assertEqual(skipped, [big])
            self.assertEqual(images.warnings(text, limit=10), [t("image.too_big", name="huge.png")])
            self.assertEqual(images.warnings(text), [])          # настоящий порог 1,5 МБ, этот файл меньше

    def test_budget_keeps_the_first_picture_only(self):
        with tempfile.TemporaryDirectory() as d:
            a = _png(d, "a.png", b"12345")
            b = _png(d, "b.png", b"67890")
            got, skipped = images.plan(f'"{a}" "{b}"', limit=8)
            self.assertEqual(len(got), 1)
            self.assertEqual(skipped, [b])

    def test_bare_paths_are_found_on_the_current_platform(self):
        with tempfile.TemporaryDirectory() as d:
            png = _png(d, "shot.png")
            got, _ = images.plan(f"смотри {png}")            # путь без кавычек
            self.assertEqual(len(got), 1)
        # POSIX-шаблон ловит пути без кавычек и на Windows-машине (он нужен Linux/macOS)
        self.assertEqual(images._BARE_POSIX.findall("смотри /tmp/shot.png и ./a/b.jpg"),
                         ["/tmp/shot.png", "./a/b.jpg"])

    def test_vision_off_sends_the_path_as_text(self):
        with tempfile.TemporaryDirectory() as d:
            png = _png(d, "a.png")
            messages = [{"role": "user", "content": f'"{png}"'}]
            out = to_openai("sys", messages, vision=False)
            self.assertEqual(out[1]["content"], f'"{png}"')
            self.assertEqual(messages[0]["content"], f'"{png}"')


class RequestTests(Base):
    def test_openai_request_carries_the_image_and_the_path(self):
        with tempfile.TemporaryDirectory() as d:
            png = _png(d, "shot.png", b"png-bytes")
            text = f'что здесь "{png}"'
            be = self.be_openai()
            be.vision = True
            self.srv.replies.append(fs.openai_text("ок"))
            be.stream("s", [{"role": "user", "content": text}], TOOLS)
            content = self.srv.requests[0][1]["messages"][1]["content"]
            self.assertEqual(content[0], {"type": "text", "text": text})
            self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_anthropic_request_carries_an_image_block(self):
        with tempfile.TemporaryDirectory() as d:
            png = _png(d, "shot.png", b"png-bytes")
            text = f'"{png}"'
            be = AnthropicBackend("fake-model", "secret", self.srv.url)
            be.vision = True
            self.srv.replies.append(fs.anthropic_text("ок"))
            be.stream("s", [{"role": "user", "content": text}], TOOLS)
            content = self.srv.requests[0][1]["messages"][0]["content"]
            self.assertEqual(content[0]["text"], text)
            self.assertEqual(content[1]["type"], "image")
            self.assertEqual(content[1]["source"]["media_type"], "image/png")

    def be_openai(self):
        from volya.backends import OpenAIBackend
        return OpenAIBackend(self.srv.url + "/v1", "m")


class PngEncoderTests(unittest.TestCase):
    def test_png_bytes_writes_a_valid_png(self):
        import struct
        pixels = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255])       # 3 пикселя в строку
        data = images.png_bytes(pixels, 3, 1, 9)
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        w, h = struct.unpack(">II", data[16:24])
        self.assertEqual((w, h), (3, 1))
        self.assertIn(b"IEND", data)


class PendingImageTests(Base):
    def _agent_with_pending(self, png):
        agent = self.openai_agent()
        self.srv.replies.append(fs.openai_text("ок"))
        agent.pending_image = png
        return agent

    def test_pending_image_joins_the_next_message_and_resets(self):
        with tempfile.TemporaryDirectory() as d:
            png = _png(d, "shot.png")
            agent = self._agent_with_pending(png)
            agent.ask("что тут?")
            sent = self.srv.requests[0][1]["messages"][1]["content"]
            self.assertTrue(sent.startswith("что тут?"))
            self.assertIn(png, sent)
            self.assertIsNone(getattr(agent, "pending_image", None))

    def test_short_message_becomes_a_picture_task(self):
        with tempfile.TemporaryDirectory() as d:
            png = _png(d, "shot.png")
            agent = self._agent_with_pending(png)
            agent.ask("ок")
            sent = self.srv.requests[0][1]["messages"][1]["content"]
            self.assertIn(png, sent)
            self.assertIn("смотри", sent)

    def test_paste_command_saves_the_file_and_sets_pending(self):
        from volya import commands, config
        from volya.cli import App
        app = App(config.load(), self.openai_agent(), self.console)
        with tempfile.TemporaryDirectory() as d:
            png = _png(d, "x.png", b"png-bytes")
            orig = commands.clipboard_image
            commands.clipboard_image = lambda fn, tries=5: fn(b"rgb", 1, 1, 3)
            try:
                commands.dispatch(app, "/paste")
            finally:
                commands.clipboard_image = orig
            self.assertIn("clipboard-", self.out.getvalue())
            self.assertTrue(os.path.isfile(app.agent.pending_image))
