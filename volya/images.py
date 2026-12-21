"""Картинки из текста пользователя: байты уходят в запрос, в истории остаётся путь.

Зрение выключено, пока профиль модели не скажет vision = true. Word и Excel не трогаем:
модель читает их через PowerShell. Файл больше 1,5 МБ или не влезший в этот бюджет
остаётся путём.
"""
from __future__ import annotations

import base64
import os
import re

from .i18n import t

MAX_BYTES = 1_500_000
_EXT = "png|jpe?g|gif|bmp|webp"
_QUOTED = re.compile(rf'"([^"\r\n]+?\.(?:{_EXT}))"', re.IGNORECASE)
_BARE = re.compile(
    rf'(?<![\w"])([A-Za-z]:\\(?:[^\\/:*?"<>|\r\n]+\\)*[^\\/:*?"<>|\s\r\n]+\.(?:{_EXT}))',
    re.IGNORECASE)
# POSIX: путь без кавычек (/tmp/кадр.png, ./shot.png). Windows-шаблон выше на Linux не срабатывает.
_BARE_POSIX = re.compile(
    rf'(?<![\w"])((?:\.{{1,2}}|~)?(?:/[^\s:*?"<>|\r\n]+)+\.(?:{_EXT}))',
    re.IGNORECASE)
_MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
         "gif": "image/gif", "bmp": "image/bmp", "webp": "image/webp"}


def _paths(text):
    bare = _BARE_POSIX if os.name != "nt" else _BARE
    hits = [(m.start(), m.group(1)) for rx in (_QUOTED, bare) for m in rx.finditer(text)]
    out, seen = [], set()
    for _, path in sorted(hits):
        key = os.path.normcase(os.path.expanduser(path))
        if key not in seen:
            seen.add(key)
            out.append(path)
    return out


def plan(text, limit=MAX_BYTES):
    """Пути картинок, которые реально вкладываем, и те, что остались только путём."""
    images, skipped, used = [], [], 0
    for path in _paths(text):
        if not os.path.isfile(path):
            continue
        ext = os.path.splitext(path)[1].lower().lstrip(".")
        mime = _MIME.get(ext)
        if not mime:
            continue
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        if size <= 0 or size > limit or used + size > limit:
            if size > 0:
                skipped.append(path)
            continue
        try:
            with open(path, "rb") as f:
                raw = f.read()
        except OSError:
            skipped.append(path)
            continue
        images.append({"mime": mime, "data": base64.b64encode(raw).decode("ascii")})
        used += size
    return images, skipped


def warnings(text, limit=MAX_BYTES):
    """Строки пользователю про кадры, которые не влезли. История от этого не меняется."""
    return [t("image.too_big", name=os.path.basename(path)) for path in plan(text, limit)[1]]


def openai_content(text):
    """Строка как была, либо текст и блоки image_url. Исходную строку не меняет."""
    images, _ = plan(text)
    if not images:
        return text
    parts = [{"type": "text", "text": text}]
    for im in images:
        parts.append({"type": "image_url",
                      "image_url": {"url": f"data:{im['mime']};base64,{im['data']}"}})
    return parts


def anthropic_content(text):
    images, _ = plan(text)
    if not images:
        return text
    parts = [{"type": "text", "text": text}]
    for im in images:
        parts.append({"type": "image",
                      "source": {"type": "base64", "media_type": im["mime"], "data": im["data"]}})
    return parts


def for_anthropic(messages):
    """Копия списка сообщений: у пользовательского текста с картинкой содержимое становится блоками."""
    out, changed = [], False
    for m in messages:
        c = m.get("content")
        if m.get("role") == "user" and isinstance(c, str):
            blocks = anthropic_content(c)
            if blocks is not c:
                out.append({**m, "content": blocks})
                changed = True
                continue
        out.append(m)
    return out if changed else messages
