"""OpenAI-совместимый chat/completions со стримингом (Strata, llama.cpp, LM Studio, Ollama...)."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from .. import images
from ..i18n import t
from .base import (BackendError, Reply, ThinkSplitter, _noop, fill_tps, open_stream, parse_args,
                   sse_events, truncated)


def _speed(value):
    """Положительная скорость в ток/с. Ноль и мусор — сервер скорость не назвал."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return float(value)


def to_openai(system, messages, vision=False, reasoning_history=False):
    """История в формате Anthropic -> сообщения chat/completions."""
    out = [{"role": "system", "content": system}]
    for m in messages:
        c = m["content"]
        if isinstance(c, str):
            if vision and m["role"] == "user":
                c = images.openai_content(c)
            msg = {"role": m["role"], "content": c}
            if reasoning_history and m["role"] == "assistant":
                msg["reasoning_content"] = m.get("reasoning_content", "") or ""
            out.append(msg)
        elif m["role"] == "assistant":
            text = "".join(b["text"] for b in c if b["type"] == "text")
            msg = {"role": "assistant", "content": text or None}
            if reasoning_history:
                # DeepSeek требует вернуть reasoning_content всех прошлых assistant-сообщений,
                # когда в запросе есть tools. Пустая строка тоже должна присутствовать.
                msg["reasoning_content"] = "".join(
                    b.get("thinking", "") for b in c if b.get("type") == "thinking")
            calls = [{"id": b["id"], "type": "function",
                      "function": {"name": b["name"], "arguments": json.dumps(b["input"], ensure_ascii=False)}}
                     for b in c if b["type"] == "tool_use"]
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
        else:
            texts = []
            for b in c:
                if b["type"] == "tool_result":
                    out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": b["content"]})
                elif b.get("type") == "text" and b.get("text"):
                    texts.append(b["text"])
            if texts:                 # заметка пользователя шла вместе с результатами - отдельным сообщением после tool
                out.append({"role": "user", "content": "\n".join(texts)})
    return out


class OpenAIBackend:
    kind = "openai"

    def __init__(self, base_url, model="", api_key="", max_tokens=8192, timeout=1800):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.context = 0               # окно модели в токенах, 0 - неизвестно
        self.context_override = 0      # задано пользователем: побеждает значение сервера
        self.temperature = None
        self.think_tags = False
        self.retry_empty = 0
        self.max_tokens_field = "max_tokens"
        self.cache = False
        self.extra = {}
        self.effort = ""               # уровень размышления: передаётся как есть, пусто - не отправляется
        self.vision = False            # картинки вкладываются, только если профиль модели включил зрение
        self.reasoning_history = False  # хранить reasoning_content и возвращать его (DeepSeek + tools)

    def describe(self):
        return f"{self.model or '?'} @ {self.base_url}"

    def _headers(self):
        if not self.api_key:
            return {}
        if "openai.azure.com" in self.base_url.lower():
            return {"api-key": self.api_key}       # Azure OpenAI ждёт api-key, а не Bearer
        return {"authorization": "Bearer " + self.api_key}

    def prepare(self):
        """Если модель не задана, берём первую загруженную на сервере; заодно узнаём окно контекста."""
        if self.model and self.context:
            return
        req = urllib.request.Request(self.base_url + "/models", headers=self._headers())
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                data = json.load(r)["data"]
            entry = next((d for d in data if d.get("id") == self.model), None) if self.model else data[0]
            if entry is None:
                entry = data[0] if not self.model else {}
            if not self.model:
                self.model = entry["id"]
        except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError, TypeError) as e:
            if self.model:
                return                      # окно просто не узнаем
            raise BackendError(t("backend.no_models", url=self.base_url, error=e)) from None
        if not self.context_override:
            meta = entry.get("meta") or {}
            for value in (entry.get("context_window"), entry.get("context_length"), entry.get("max_model_len"),
                          entry.get("max_context_length"), meta.get("n_ctx")):
                if isinstance(value, int) and value > 0:
                    self.context = value
                    break

    def stream(self, system, messages, tools, on_text=_noop, on_thinking=_noop, cancel=None):
        """Один запрос. cancel() -> True: пользователь остановил работу, вернуть что успело прийти."""
        t0 = time.time()
        body = {"model": self.model, "stream": True,
                "stream_options": {"include_usage": True},
                "messages": to_openai(system, messages, self.vision, self.reasoning_history),
                "tools": [{"type": "function", "function": {
                    "name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
                    for t in tools]}
        if self.max_tokens:
            body[self.max_tokens_field] = self.max_tokens
        if self.temperature is not None:
            body["temperature"] = self.temperature
        body.update(self.extra)
        if self.effort:
            body["reasoning_effort"] = self.effort
        text, calls, thinking_parts = "", {}, []
        ttft = None                       # секунды до первого содержательного чанка

        def first_chunk():
            nonlocal ttft
            if ttft is None:
                ttft = time.time() - t0

        def emit_thinking(s):
            if self.reasoning_history:
                thinking_parts.append(s)
            on_thinking(s)

        splitter = ThinkSplitter(on_text, emit_thinking) if self.think_tags else None
        tokens_in = tokens_out = 0
        prompt_tps = decode_tps = None
        stop, done, cancelled = "", False, False
        with open_stream(self.base_url + "/chat/completions", self._headers(), body, self.timeout) as resp:
            for ev in sse_events(resp):
                if cancel is not None and cancel():
                    cancelled = True
                    break
                if ev.get("_done"):
                    done = True
                    continue
                u = ev.get("usage")
                if u:
                    tokens_in, tokens_out = u.get("prompt_tokens", 0), u.get("completion_tokens", 0)
                timings = ev.get("timings")
                if isinstance(timings, dict):
                    prompt_tps = _speed(timings.get("prompt_per_second")) or prompt_tps
                    decode_tps = _speed(timings.get("predicted_per_second")) or decode_tps
                for ch in ev.get("choices", []):
                    d = ch.get("delta") or {}
                    think = d.get("reasoning_content") or d.get("reasoning")
                    if think:
                        first_chunk()
                        emit_thinking(think)
                    if d.get("content"):
                        first_chunk()
                        if splitter:
                            splitter.feed(d["content"])
                        else:
                            text += d["content"]
                            on_text(d["content"])
                    for tc in d.get("tool_calls") or []:
                        first_chunk()
                        c = calls.setdefault(tc.get("index", 0), {"id": "", "name": "", "args": ""})
                        c["id"] = tc.get("id") or c["id"]
                        f = tc.get("function") or {}
                        c["name"] = f.get("name") or c["name"]
                        c["args"] += f.get("arguments") or ""
                    stop = ch.get("finish_reason") or stop
        if not cancelled and not (stop or done):            # ни finish_reason, ни [DONE]: поток оборван
            raise truncated()
        if splitter:
            splitter.finish()
            text = splitter.text
        if cancelled:
            calls = {}                    # недописанные вызовы инструментов: аргументы могли не дойти
        estimated = not tokens_in
        if estimated:  # сервер не прислал usage -> грубая оценка
            tokens_in = len(json.dumps(body["messages"], ensure_ascii=False)) // 3
            tokens_out = (len(text) + sum(len(c["args"]) for c in calls.values())) // 3
        blocks = []
        if self.reasoning_history and thinking_parts and (text or calls):
            blocks.append({"type": "thinking", "thinking": "".join(thinking_parts)})
        if text:
            blocks.append({"type": "text", "text": text})
        for i in sorted(calls):
            c = calls[i]
            blocks.append({"type": "tool_use", "id": c["id"] or f"call_{i}", "name": c["name"],
                           "input": parse_args(c["args"])})
        reply = Reply(blocks, tokens_in, tokens_out, stop, time.time() - t0, estimated,
                      prompt_tps, decode_tps, interrupted=cancelled)
        return fill_tps(reply, ttft)
