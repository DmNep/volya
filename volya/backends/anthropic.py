"""Anthropic Messages API со стримингом."""
from __future__ import annotations

import copy
import http.client
import json
import time
import urllib.parse
import urllib.request

from .. import images
from ..i18n import t
from .base import BackendError, Reply, _noop, fill_tps, open_stream, parse_args, sse_events, truncated


def _without_thinking(messages):
    """Убрать thinking-блоки чужого бэкенда: у Anthropic они требуют подписи и своего режима."""
    out = []
    changed = False
    for m in messages:
        c = m.get("content")
        if m.get("role") == "assistant" and isinstance(c, list) and \
                any(isinstance(b, dict) and b.get("type") == "thinking" for b in c):
            out.append({**m, "content": [b for b in c
                                         if not (isinstance(b, dict) and b.get("type") == "thinking")]})
            changed = True
        else:
            out.append(m)
    return out if changed else messages


class AnthropicBackend:
    kind = "anthropic"

    def __init__(self, model, api_key, base_url="https://api.anthropic.com", max_tokens=8192, timeout=600):
        self.model = model
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.context = 0               # из config.toml или от API; выдуманного значения по умолчанию нет
        self.cache = True              # cache_control на системный промпт и последнее сообщение
        self.temperature = None
        self.think_tags = False
        self.retry_empty = 0
        self.max_tokens_field = "max_tokens"
        self.extra = {}
        self.effort = ""               # уровень размышления: передаётся как есть, пусто - не отправляется
        self.vision = False            # картинки вкладываются, только если профиль модели включил зрение

    def describe(self):
        return f"{self.model} @ {self.base_url}"

    def prepare(self):
        if not self.api_key:
            raise BackendError(t("backend.no_key_env", var="ANTHROPIC_API_KEY"))
        if not self.context:
            self.context = self._window()

    def _window(self):
        """max_input_tokens из Models API; 0, если узнать не вышло (это не ошибка)."""
        req = urllib.request.Request(f"{self.base_url}/v1/models/{urllib.parse.quote(self.model)}",
                                     headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return int(json.load(r).get("max_input_tokens") or 0)
        except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException):
            return 0

    @staticmethod
    def _with_cache_mark(messages):
        """Копия истории, где последний блок последнего сообщения помечен для кэша (сама история не меняется)."""
        if not messages:
            return messages
        out = list(messages)
        last = copy.deepcopy(out[-1])
        content = last["content"]
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        if content:
            content[-1]["cache_control"] = {"type": "ephemeral"}
        last["content"] = content
        out[-1] = last
        return out

    def stream(self, system, messages, tools, on_text=_noop, on_thinking=_noop, cancel=None):
        """Один запрос. cancel() -> True: пользователь остановил работу, вернуть что успело прийти."""
        t0 = time.time()
        messages = _without_thinking(messages)
        if self.vision:
            messages = images.for_anthropic(messages)
        body = {"model": self.model, "max_tokens": self.max_tokens, "stream": True,
                "system": system, "tools": tools, "messages": messages}
        if self.cache:
            body["system"] = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
            body["messages"] = self._with_cache_mark(messages)
        if self.temperature is not None:
            body["temperature"] = self.temperature
        body.update(self.extra)
        if self.effort:
            body["output_config"] = {**body.get("output_config", {}), "effort": self.effort}
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}
        blocks, jbuf = {}, {}
        tokens_in = tokens_out = 0
        ttft = None                       # секунды до первого содержательного чанка
        stop, cancelled = "", False
        with open_stream(self.base_url + "/v1/messages", headers, body, self.timeout) as resp:
            for ev in sse_events(resp):
                if cancel is not None and cancel():
                    cancelled = True
                    break
                t = ev.get("type")
                if t == "message_start":
                    u = ev["message"].get("usage", {})
                    tokens_in = (u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                                 + u.get("cache_creation_input_tokens", 0))
                elif t == "content_block_start":
                    b = dict(ev["content_block"])
                    if b["type"] == "text":
                        b["text"] = ""
                    blocks[ev["index"]] = b
                    jbuf[ev["index"]] = ""
                elif t == "content_block_delta":
                    d, i = ev["delta"], ev["index"]
                    if ttft is None:
                        ttft = time.time() - t0
                    if d["type"] == "text_delta":
                        blocks[i]["text"] += d["text"]
                        on_text(d["text"])
                    elif d["type"] == "input_json_delta":
                        jbuf[i] += d["partial_json"]
                    elif d["type"] == "thinking_delta":
                        on_thinking(d.get("thinking", ""))
                elif t == "content_block_stop":
                    i = ev["index"]
                    if i in blocks and blocks[i]["type"] == "tool_use":
                        blocks[i]["input"] = parse_args(jbuf[i])
                elif t == "message_delta":
                    tokens_out = ev.get("usage", {}).get("output_tokens", tokens_out)
                    stop = ev.get("delta", {}).get("stop_reason") or stop
                elif t == "error":
                    err = ev.get("error", {})
                    raise BackendError(f"{err.get('type', 'error')}: {err.get('message', err)}",
                                       retryable=err.get("type") in ("overloaded_error", "api_error"))
        if not cancelled and not stop:    # message_delta со stop_reason не пришёл: поток оборван
            raise truncated()
        kinds = ("text",) if cancelled else ("text", "tool_use")   # недописанный вызов инструмента не берём
        out = [blocks[i] for i in sorted(blocks)
               if blocks[i]["type"] in kinds and (blocks[i]["type"] != "text" or blocks[i].get("text"))]
        reply = Reply(out, tokens_in, tokens_out, stop, time.time() - t0, interrupted=cancelled)
        return fill_tps(reply, ttft)
