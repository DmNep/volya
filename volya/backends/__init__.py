"""Бэкенды моделей и фабрика по описанию из конфига."""
from __future__ import annotations

import os

from .anthropic import AnthropicBackend
from .base import BackendError, ContextOverflow, Reply
from .openai import OpenAIBackend

__all__ = ["AnthropicBackend", "OpenAIBackend", "BackendError", "ContextOverflow", "Reply", "make"]


def make(spec):
    """BackendSpec -> готовый бэкенд (ключи берутся из spec или из окружения)."""
    if spec.kind == "anthropic":
        key = spec.api_key or os.environ.get(spec.api_key_env or "ANTHROPIC_API_KEY", "")
        return AnthropicBackend(spec.model, key, spec.base_url or "https://api.anthropic.com")
    if spec.kind == "openai":
        if not spec.base_url:
            raise BackendError(f"backend {spec.name}: не задан base_url")
        key = spec.api_key or (os.environ.get(spec.api_key_env, "") if spec.api_key_env else "")
        return OpenAIBackend(spec.base_url, spec.model, key)
    raise BackendError(f"backend {spec.name}: неизвестный kind {spec.kind!r}")
