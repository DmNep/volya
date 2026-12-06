"""Общие типы и SSE-разбор для бэкендов."""
from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field


class BackendError(Exception):
    """Ошибка бэкенда. Ядро показывает её пользователю и не падает."""

    def __init__(self, message, status=None, retryable=False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


@dataclass
class Reply:
    blocks: list = field(default_factory=list)   # блоки в формате Anthropic: text / tool_use
    tokens_in: int = 0
    tokens_out: int = 0
    stop_reason: str = ""
    latency_s: float = 0.0


def _noop(_s):
    pass


def open_stream(url, headers, body, timeout):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"content-type": "application/json", **headers})
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:2000]
        raise BackendError(f"HTTP {e.code}: {detail}", status=e.code,
                           retryable=e.code in (408, 409, 429) or e.code >= 500) from None
    except urllib.error.URLError as e:
        raise BackendError(f"сервер недоступен ({url}): {e.reason}", retryable=True) from None
    except OSError as e:
        raise BackendError(f"сетевая ошибка ({url}): {e}", retryable=True) from None


def sse_events(resp):
    """Отдаёт JSON-события из потока server-sent events. Битые строки пропускает."""
    try:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                return
            try:
                yield json.loads(payload)
            except ValueError:
                continue
    except (OSError, http.client.HTTPException) as e:
        raise BackendError(f"обрыв потока: {e}", retryable=True) from None


def parse_args(raw):
    """Аргументы инструмента из строки JSON. Битый JSON -> маркер ошибки вместо тихой подмены на {}."""
    if not raw or not raw.strip():
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        return {"_invalid_json": raw[:300]}
    return value if isinstance(value, dict) else {"_invalid_json": raw[:300]}
