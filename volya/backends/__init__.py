"""Бэкенды моделей и фабрика по описанию из конфига."""
from __future__ import annotations

import os

from .anthropic import AnthropicBackend
from ..i18n import t
from .base import BackendError, ContextOverflow, Reply
from .openai import OpenAIBackend

__all__ = ["AnthropicBackend", "OpenAIBackend", "BackendError", "ContextOverflow", "Reply", "make"]


def make(spec):
    """BackendSpec -> готовый бэкенд (ключи берутся из spec или из окружения)."""
    if spec.kind == "anthropic":
        key = spec.api_key or os.environ.get(spec.api_key_env or "ANTHROPIC_API_KEY", "")
        if not key:
            raise BackendError(t("backend.no_key_env", var=spec.api_key_env or "ANTHROPIC_API_KEY"))
        be = AnthropicBackend(spec.model, key, spec.base_url or "https://api.anthropic.com")
        be.context = spec.context or be.context
        return be
    if spec.kind == "openai":
        if not spec.base_url:
            raise BackendError(t("backend.no_url", name=spec.name))
        key = spec.api_key or (os.environ.get(spec.api_key_env, "") if spec.api_key_env else "")
        if spec.api_key_env and not key:
            raise BackendError(t("backend.no_key_env", var=spec.api_key_env))
        be = OpenAIBackend(spec.base_url, spec.model, key)
        be.context_override = spec.context
        be.context = spec.context
        return be
    raise BackendError(t("backend.kind", name=spec.name, kind=spec.kind))
