"""Конфигурация: ~/.volya/config.toml + переменные окружения.

Приоритет: аргументы CLI -> окружение -> config.toml -> значения по умолчанию.
Каталог состояния можно переопределить переменной VOLYA_HOME (нужно тестам).
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import i18n, profiles
from .i18n import t

DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5-5"
ANTHROPIC_URL = "https://api.anthropic.com"


def home() -> Path:
    return Path(os.environ.get("VOLYA_HOME") or Path.home() / ".volya")


@dataclass
class BackendSpec:
    name: str
    kind: str                      # "anthropic" | "openai"
    model: str = ""
    base_url: str = ""
    api_key: str = ""
    api_key_env: str = ""
    price: tuple = (0.0, 0.0)      # $ за 1M токенов: вход, выход
    context: int = 0               # окно модели в токенах (0 - узнать у сервера или не показывать)
    overrides: dict = field(default_factory=dict)   # поля профиля, заданные у бэкенда


@dataclass
class Config:
    default: str = "anthropic"
    backends: dict = field(default_factory=dict)
    aliases: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    undo: bool = False             # откат хода (скрытый git-снимок перед каждым ходом)
    autocompact: float | None = 0.0    # доля окна для просьбы сделать reset (0 - выключено, None - авто)
    speed: bool = False            # в счётчике скорость чтения промпта и генерации
    trace_thinking: bool = False   # писать размышления модели в trace
    max_steps: int = 0             # предел обращений к модели за ход (0 - без предела)
    sound: bool = False           # звуковой сигнал после ответа модели ("дзинь-длин")
    profiles: dict = field(default_factory=dict)    # [profile."маска"]


def _price(value, fallback=(0.0, 0.0)):
    try:
        a, b = value
        return float(a), float(b)
    except (TypeError, ValueError):
        return fallback


def _int(value, fallback=0):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return fallback


def _env_price():
    raw = os.environ.get("VOLYA_PRICE", "")
    if not raw:
        return (0.0, 0.0)
    try:
        a, b = raw.split(",")
        return float(a), float(b)
    except ValueError:
        return (0.0, 0.0)


def load(path: Path | None = None) -> Config:
    cfg = Config()
    path = path or home() / "config.toml"
    data, failure = {}, None
    if path.exists():
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8-sig"))   # Блокнот и PowerShell 5.1 ставят BOM
        except (OSError, tomllib.TOMLDecodeError) as e:
            failure = e
    unknown_lang = i18n.setup(data.get("lang", ""))      # язык нужен уже для предупреждений ниже
    if failure is not None:
        cfg.warnings.append(t("config.unreadable", error=failure))
    if unknown_lang:
        cfg.warnings.append(t("config.lang", value=unknown_lang))
    env_price = _env_price()
    for name, spec in (data.get("backend") or {}).items():
        kind = spec.get("kind", "")
        if kind not in ("anthropic", "openai"):
            cfg.warnings.append(t("config.kind", name=name, kind=kind))
            continue
        raw_context = spec.get("context")
        context = _int(raw_context, 0) if raw_context is not None else 0
        if raw_context is not None and not context and raw_context != 0:
            cfg.warnings.append(t("config.context_type", name=name, value=repr(raw_context)))
        cfg.backends[name] = BackendSpec(
            name=name, kind=kind, model=spec.get("model", ""), base_url=spec.get("base_url", ""),
            api_key=spec.get("api_key", ""), api_key_env=spec.get("api_key_env", ""),
            price=_price(spec.get("price"), env_price), context=context,
            overrides={k: spec[k] for k in profiles.KEYS if k in spec})
    # встроенные бэкенды, если не переопределены
    cfg.backends.setdefault("anthropic", BackendSpec(
        "anthropic", "anthropic", model=os.environ.get("VOLYA_MODEL") or DEFAULT_ANTHROPIC_MODEL,
        base_url=ANTHROPIC_URL, api_key_env="ANTHROPIC_API_KEY", price=env_price))
    env_url = os.environ.get("VOLYA_BASE_URL", "").rstrip("/")
    if env_url:
        cfg.backends["local"] = BackendSpec(
            "local", "openai", model=os.environ.get("VOLYA_MODEL", ""), base_url=env_url,
            api_key=os.environ.get("VOLYA_API_KEY", ""), price=env_price,
            context=_int(os.environ.get("VOLYA_CONTEXT"), 0))
        cfg.default = "local"
    else:
        cfg.default = data.get("default") or "anthropic"
    if cfg.default not in cfg.backends:
        cfg.warnings.append(t("config.default", name=cfg.default))
        cfg.default = "anthropic"
    for mask, values in (data.get("profile") or {}).items():
        unknown = sorted(set(values) - set(profiles.KEYS) - {"price", "context"})
        if unknown:
            cfg.warnings.append(t("config.profile", mask=mask, names=', '.join(unknown)))
        kept = {k: v for k, v in values.items() if k not in unknown}
        if "price" in kept and profiles.pair(kept["price"]) is None:
            cfg.warnings.append(t("config.profile_price", mask=mask))
            kept.pop("price")
        if "context" in kept and not profiles.positive(kept["context"]):
            cfg.warnings.append(t("config.profile_context", mask=mask))
            kept.pop("context")
        cfg.profiles[mask] = kept
    cfg.undo = bool(data.get("undo", False))
    cfg.speed = bool(data.get("speed", False))
    cfg.sound = bool(data.get("sound", False))
    cfg.trace_thinking = bool(data.get("trace_thinking", False))
    try:
        cfg.max_steps = max(0, int(data.get("max_steps", 0) or 0))
    except (TypeError, ValueError):
        cfg.max_steps = 0
    if data.get("autocompact") is not None:
        try:
            cfg.autocompact = float(data["autocompact"] or 0)
        except (TypeError, ValueError):
            cfg.warnings.append(t("config.autocompact_type"))
            cfg.autocompact = 0.0
        if not 0 <= cfg.autocompact < 1:
            cfg.warnings.append(t("config.autocompact_range"))
            cfg.autocompact = 0.0
    aliases = data.get("alias") or {}
    cfg.aliases = {str(k).lower(): str(v) for k, v in aliases.items()}
    return cfg
