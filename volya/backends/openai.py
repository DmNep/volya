"""OpenAI-совместимый chat/completions со стримингом (Strata, llama.cpp, LM Studio, Ollama...)."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from .base import BackendError, Reply, _noop, open_stream, parse_args, sse_events, truncated


def to_openai(system, messages):
    """История в формате Anthropic -> сообщения chat/completions."""
    out = [{"role": "system", "content": system}]
    for m in messages:
        c = m["content"]
        if isinstance(c, str):
            out.append({"role": m["role"], "content": c})
        elif m["role"] == "assistant":
            text = "".join(b["text"] for b in c if b["type"] == "text")
            msg = {"role": "assistant", "content": text or None}
            calls = [{"id": b["id"], "type": "function",
                      "function": {"name": b["name"], "arguments": json.dumps(b["input"], ensure_ascii=False)}}
                     for b in c if b["type"] == "tool_use"]
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
        else:
            for b in c:
                if b["type"] == "tool_result":
                    out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": b["content"]})
    return out


class OpenAIBackend:
    kind = "openai"

    def __init__(self, base_url, model="", api_key="", max_tokens=8192, timeout=1800):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.max_tokens = max_tokens
        self.timeout = timeout

    def describe(self):
        return f"{self.model or '?'} @ {self.base_url}"

    def _headers(self):
        return {"authorization": "Bearer " + self.api_key} if self.api_key else {}

    def prepare(self):
        """Если модель не задана, берём первую загруженную на сервере."""
        if self.model:
            return
        req = urllib.request.Request(self.base_url + "/models", headers=self._headers())
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                self.model = json.load(r)["data"][0]["id"]
        except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError) as e:
            raise BackendError(f"сервер {self.base_url} недоступен или не вернул модели: {e}") from None

    def stream(self, system, messages, tools, on_text=_noop, on_thinking=_noop):
        t0 = time.time()
        body = {"model": self.model, "max_tokens": self.max_tokens, "stream": True,
                "stream_options": {"include_usage": True},
                "messages": to_openai(system, messages),
                "tools": [{"type": "function", "function": {
                    "name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
                    for t in tools]}
        text, calls = "", {}
        tokens_in = tokens_out = 0
        stop, done = "", False
        with open_stream(self.base_url + "/chat/completions", self._headers(), body, self.timeout) as resp:
            for ev in sse_events(resp):
                if ev.get("_done"):
                    done = True
                    continue
                u = ev.get("usage")
                if u:
                    tokens_in, tokens_out = u.get("prompt_tokens", 0), u.get("completion_tokens", 0)
                for ch in ev.get("choices", []):
                    d = ch.get("delta") or {}
                    think = d.get("reasoning_content") or d.get("reasoning")
                    if think:
                        on_thinking(think)
                    if d.get("content"):
                        text += d["content"]
                        on_text(d["content"])
                    for tc in d.get("tool_calls") or []:
                        c = calls.setdefault(tc.get("index", 0), {"id": "", "name": "", "args": ""})
                        c["id"] = tc.get("id") or c["id"]
                        f = tc.get("function") or {}
                        c["name"] = f.get("name") or c["name"]
                        c["args"] += f.get("arguments") or ""
                    stop = ch.get("finish_reason") or stop
        if not (stop or done):            # ни finish_reason, ни [DONE]: поток оборван
            raise truncated()
        if not tokens_in:  # сервер не прислал usage -> грубая оценка
            tokens_in = len(json.dumps(body["messages"], ensure_ascii=False)) // 3
            tokens_out = (len(text) + sum(len(c["args"]) for c in calls.values())) // 3
        blocks = [{"type": "text", "text": text}] if text else []
        for i in sorted(calls):
            c = calls[i]
            blocks.append({"type": "tool_use", "id": c["id"] or f"call_{i}", "name": c["name"],
                           "input": parse_args(c["args"])})
        return Reply(blocks, tokens_in, tokens_out, stop, time.time() - t0)
