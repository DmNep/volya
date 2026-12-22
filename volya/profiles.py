"""Профили моделей: поведение по семейству имени, затем [profile."маска"] и настройки бэкенда из config.toml.

В профилях семейств только поведение. Окна и цены берутся у сервера или из конфига: зашитые значения устаревают.
"""
from __future__ import annotations

import re
from fnmatch import fnmatch

DEFAULTS = {"max_tokens": 8192, "temperature": None, "cache": False, "think_tags": False,
            "retry_empty": 0, "max_tokens_field": "max_tokens", "effort": "", "extra": {},
            "vision": False, "reasoning_history": False}
KEYS = tuple(DEFAULTS)

_LOCAL = {"think_tags": True, "retry_empty": 1}
# (семейство, шаблон по имени без префикса "org/", отличия от DEFAULTS); срабатывает первый
FAMILIES = (
    ("claude", r"claude", {"cache": True}),
    ("gpt", r"(gpt-[5-9]|o\d)", {"max_tokens_field": "max_completion_tokens"}),
    ("gpt", r"gpt", {}),
    ("gemini", r"gemini", {}),
    ("qwen", r"qwen", _LOCAL),
    ("deepseek", r"deepseek", _LOCAL),
    ("glm", r"glm", _LOCAL),
    ("kimi", r"kimi", _LOCAL),
    ("llama", r"llama", {"retry_empty": 1}),
    ("mistral", r"(mistral|mixtral|devstral|codestral)", {"retry_empty": 1}),
    ("gemma", r"gemma", {"retry_empty": 1}),
)


def short_name(model):
    return (model or "").lower().rsplit("/", 1)[-1]


def family(model):
    name = short_name(model)
    for fam, pattern, over in FAMILIES:
        if re.match(pattern, name):
            return fam, over
    return "default", {}


def pair(value):
    """Цена из профиля: пара неотрицательных чисел либо None (мусор в конфиге не должен ронять запуск)."""
    try:
        in_, out = (float(x) for x in value)
    except (TypeError, ValueError):
        return None
    return (in_, out) if in_ >= 0 and out >= 0 else None


def positive(value):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0


def resolve(model, user_profiles=None, backend=None):
    """-> (семейство, настройки). user_profiles: {маска: {поле: значение}}, backend: {поле: значение}."""
    fam, over = family(model)
    out = {**DEFAULTS, **over}
    for mask, values in (user_profiles or {}).items():
        if fnmatch(short_name(model), mask.lower()) or fnmatch((model or "").lower(), mask.lower()):
            out.update(values)
    out.update(backend or {})
    return fam, out


def apply(obj, spec, cfg):
    """Накладывает профиль на готовый бэкенд (после prepare, когда имя модели известно).

    Возвращает (семейство, цена) - цена из бэкенда, иначе из профиля по маске.
    """
    fam, values = resolve(obj.model, cfg.profiles, spec.overrides)
    for key in KEYS:
        setattr(obj, key, values[key])
    price = spec.price
    context = spec.context
    for mask, p in cfg.profiles.items():
        if fnmatch(short_name(obj.model), mask.lower()) or fnmatch((obj.model or "").lower(), mask.lower()):
            if "price" in p and price == (0.0, 0.0):
                price = pair(p["price"]) or price
            if "context" in p and not context:
                context = positive(p["context"]) or context
    if context:
        obj.context = context
    return fam, price
