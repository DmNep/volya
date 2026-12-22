"""Общие типы и SSE-разбор для бэкендов."""
from __future__ import annotations

import http.client
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from ..i18n import t


class BackendError(Exception):
    """Ошибка бэкенда. Ядро показывает её пользователю и не падает."""

    def __init__(self, message, status=None, retryable=False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


class ContextOverflow(BackendError):
    """Запрос не помещается в окно контекста модели."""


_OVERFLOW = re.compile(r"context|too long|too many tokens|maximum.{0,20}(length|tokens)|prompt is too", re.I)


@dataclass
class Reply:
    blocks: list = field(default_factory=list)   # блоки в формате Anthropic: text / tool_use
    tokens_in: int = 0
    tokens_out: int = 0
    stop_reason: str = ""
    latency_s: float = 0.0
    estimated: bool = False          # токены оценены, сервер usage не прислал
    prompt_tps: float | None = None  # скорость чтения промпта, ток/с; нет, если сервер не прислал
    decode_tps: float | None = None  # скорость генерации, ток/с; нет, если сервер не прислал
    tps_estimated: bool = False      # скорости оценены по времени: сервер timings не прислал
    interrupted: bool = False        # ответ оборван по воле пользователя (нажал клавишу во время работы)


MIN_READ_S = 0.1     # короче таймер шумит: скорость чтения промпта не измерить
MIN_GEN_S = 0.2      # короче сервер отдал ответ одним куском: генерации как таковой нет


def fill_tps(reply, ttft):
    """Скорости, которых сервер не прислал, оценить по времени до первого содержательного чанка.

    ttft - секунды от запроса до первого чанка (None - не измерено). read - все входящие
    токены делить на ttft, gen - исходящие делить на остаток задержки. Оценка грубая: в ttft
    входят сеть и очередь, а у DeepSeek и Anthropic во входящих токенах есть кэш, прочитанный
    почти мгновенно, поэтому reply.tps_estimated = True и счётчик печатает её с '~'.
    """
    if reply.estimated or reply.prompt_tps or reply.decode_tps or ttft is None:
        return reply
    gen_s = reply.latency_s - ttft
    if ttft > 0 and ttft >= MIN_READ_S and reply.tokens_in:
        reply.prompt_tps = reply.tokens_in / ttft
    if gen_s > 0 and gen_s >= MIN_GEN_S and reply.tokens_out >= 2:
        reply.decode_tps = reply.tokens_out / gen_s
    reply.tps_estimated = bool(reply.prompt_tps or reply.decode_tps)
    return reply


def truncated():
    return BackendError(t("backend.cut"), retryable=True)


def _noop(_s):
    pass


def open_stream(url, headers, body, timeout):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"content-type": "application/json", **headers})
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:2000]
        e.close()
        if e.code in (400, 413) and _OVERFLOW.search(detail):
            raise ContextOverflow(f"HTTP {e.code}: {detail}", status=e.code) from None
        raise BackendError(f"HTTP {e.code}: {detail}", status=e.code,
                           retryable=e.code in (408, 409, 429) or e.code >= 500) from None
    except urllib.error.URLError as e:
        raise BackendError(t("backend.unreachable", url=url, reason=e.reason), retryable=True) from None
    except OSError as e:
        raise BackendError(t("backend.network", url=url, error=e), retryable=True) from None


def sse_events(resp):
    """Отдаёт JSON-события из потока server-sent events. Битые строки пропускает.

    Маркер конца OpenAI-потока [DONE] отдаётся как {"_done": True}. Обрыв соединения http.client
    часто выглядит как обычный конец данных, поэтому полноту ответа проверяют сами бэкенды."""
    try:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                yield {"_done": True}
                return
            try:
                yield json.loads(payload)
            except ValueError:
                continue
    except (OSError, http.client.HTTPException) as e:
        raise BackendError(t("backend.broken", error=e), retryable=True) from None


def _safe_repair(raw):
    """Только безопасные исправления: блок ```json и висящие запятые. Оборванные строки НЕ достраиваем:
    команда, обрезанная по max_tokens, не должна выполниться недописанной."""
    s = raw.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", s, re.S)
    if m:
        s = m.group(1)
    return re.sub(r",\s*([}\]])", r"\1", s)


class ThinkSplitter:
    """Отделяет <think>…</think> в НАЧАЛЕ ответа (серверы без разбора размышлений). Теги посреди ответа не трогаются."""

    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self, on_text, on_thinking):
        self.on_text, self.on_thinking = on_text, on_thinking
        self.state, self.buf, self.text = "start", "", ""

    def _emit_text(self, s):
        if s:
            self.text += s
            self.on_text(s)

    def feed(self, chunk):
        self.buf += chunk
        if self.state == "start":
            head = self.buf.lstrip()
            if head.startswith(self.OPEN):
                self.state, self.buf = "think", head[len(self.OPEN):]
            elif self.OPEN.startswith(head):
                return                          # пока непонятно, ждём
            else:
                self.state = "text"
        if self.state == "think":
            end = self.buf.find(self.CLOSE)
            if end >= 0:
                if end:
                    self.on_thinking(self.buf[:end])
                self.state, self.buf = "after", self.buf[end + len(self.CLOSE):]
            else:
                keep = len(self.CLOSE) - 1      # хвост может оказаться началом закрывающего тега
                if len(self.buf) > keep:
                    self.on_thinking(self.buf[:-keep])
                    self.buf = self.buf[-keep:]
                return
        if self.state == "after":
            self.buf = self.buf.lstrip()
            if not self.buf:
                return
            self.state = "text"
        self._emit_text(self.buf)
        self.buf = ""

    def finish(self):
        if self.state == "think" and self.buf:
            self.on_thinking(self.buf)
        elif self.state == "start":
            self._emit_text(self.buf)
        self.buf = ""


def parse_args(raw):
    """Аргументы инструмента из строки JSON. Битый JSON -> маркер ошибки вместо тихой подмены на {}."""
    if not raw or not raw.strip():
        return {}
    for candidate in (raw, _safe_repair(raw)):
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return {"_invalid_json": raw[:300]}
