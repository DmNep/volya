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
DEFAULT_DEEPSEEK_MODEL = "deepseek-flash"
DEEPSEEK_URL = "https://api.deepseek.com"

# Встроенные облачные провайдеры: имя - то, что пишут в -b и в [backend.имя].
# (kind, base_url, модель по умолчанию ("" - первая из /models), переменные с ключом по порядку).
# Порядок таблицы - приоритет, когда ключи заданы у нескольких провайдеров сразу.
PROVIDERS = {
    "anthropic":  ("anthropic", ANTHROPIC_URL, DEFAULT_ANTHROPIC_MODEL, ("ANTHROPIC_API_KEY",)),
    "deepseek":   ("openai", DEEPSEEK_URL, DEFAULT_DEEPSEEK_MODEL, ("DEEPSEEK_API_KEY",)),
    "openai":     ("openai", "https://api.openai.com/v1", "", ("OPENAI_API_KEY",)),
    "gemini":     ("openai", "https://generativelanguage.googleapis.com/v1beta/openai", "",
                   ("GEMINI_API_KEY",)),
    "openrouter": ("openai", "https://openrouter.ai/api/v1", "", ("OPENROUTER_API_KEY",)),
    "xai":        ("openai", "https://api.x.ai/v1", "", ("XAI_API_KEY",)),
    "groq":       ("openai", "https://api.groq.com/openai/v1", "", ("GROQ_API_KEY",)),
    "mistral":    ("openai", "https://api.mistral.ai/v1", "", ("MISTRAL_API_KEY",)),
    "perplexity": ("openai", "https://api.perplexity.ai", "", ("PERPLEXITY_API_KEY",)),
    "together":   ("openai", "https://api.together.xyz/v1", "", ("TOGETHER_API_KEY",)),
    "fireworks":  ("openai", "https://api.fireworks.ai/inference/v1", "", ("FIREWORKS_API_KEY",)),
    "deepinfra":  ("openai", "https://api.deepinfra.com/v1/openai", "", ("DEEPINFRA_API_KEY",)),
    "cerebras":   ("openai", "https://api.cerebras.ai/v1", "", ("CEREBRAS_API_KEY",)),
    "nebius":     ("openai", "https://api.studio.nebius.ai/v1", "", ("NEBIUS_API_KEY",)),
    "sambanova":  ("openai", "https://api.sambanova.ai/v1", "", ("SAMBANOVA_API_KEY",)),
    "hyperbolic": ("openai", "https://api.hyperbolic.xyz/v1", "", ("HYPERBOLIC_API_KEY",)),
    "moonshot":   ("openai", "https://api.moonshot.ai/v1", "", ("MOONSHOT_API_KEY",)),
    "zhipu":      ("openai", "https://open.bigmodel.cn/api/paas/v4", "",
                   ("ZAI_API_KEY", "ZHIPU_API_KEY")),
    "dashscope":  ("openai", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "",
                   ("DASHSCOPE_API_KEY",)),
    "minimax":    ("openai", "https://api.minimax.io/v1", "", ("MINIMAX_API_KEY",)),
    "stepfun":    ("openai", "https://api.stepfun.com/v1", "", ("STEPFUN_API_KEY",)),
    "ollama":     ("openai", "https://ollama.com/v1", "", ("OLLAMA_API_KEY",)),
    "github":     ("openai", "https://models.github.ai/inference", "", ("GITHUB_MODELS_TOKEN",)),
    "nvidia":     ("openai", "https://integrate.api.nvidia.com/v1", "", ("NVIDIA_API_KEY",)),
    "cohere":     ("openai", "https://api.cohere.ai/compatibility/v1", "", ("COHERE_API_KEY",)),
    "siliconflow": ("openai", "https://api.siliconflow.cn/v1", "", ("SILICONFLOW_API_KEY",)),
    "novita":     ("openai", "https://api.novita.ai/v3/openai", "", ("NOVITA_API_KEY",)),
}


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
    default_how: str = "default"   # откуда default: config | key | env | default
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


def provider_key_env(name):
    """Переменная с ключом провайдера: первая заданная из его списка, иначе главная."""
    envs = PROVIDERS[name][3]
    return next((e for e in envs if os.environ.get(e)), envs[0])


def provider_has_key(name):
    return any(os.environ.get(e) for e in PROVIDERS[name][3])


def provider_spec(name, env_price=(0.0, 0.0)):
    """BackendSpec встроенного провайдера. Свой [backend.имя] в config.toml его заменяет."""
    kind, url, model, _ = PROVIDERS[name]
    overrides = {"think_tags": False} if kind == "openai" else {}
    if "api.deepseek.com" in url.lower():
        # DeepSeek в режиме размышлений требует возвращать reasoning_content, когда есть tools
        overrides.update({"reasoning_history": True, "max_tokens": 0})
    return BackendSpec(name, kind, model=os.environ.get("VOLYA_MODEL") or model, base_url=url,
                       api_key_env=provider_key_env(name), price=env_price, overrides=overrides)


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
        overrides = {k: spec[k] for k in profiles.KEYS if k in spec}
        if kind == "openai" and "api.deepseek.com" in str(spec.get("base_url") or "").lower():
            # Старый или свой [backend.deepseek] тоже должен работать с thinking + tools.
            overrides.setdefault("reasoning_history", True)
            overrides.setdefault("think_tags", False)
        cfg.backends[name] = BackendSpec(
            name=name, kind=kind, model=spec.get("model", ""), base_url=spec.get("base_url", ""),
            api_key=spec.get("api_key", ""), api_key_env=spec.get("api_key_env", ""),
            price=_price(spec.get("price"), env_price), context=context,
            overrides=overrides)
    # встроенные облачные провайдеры, если не переопределены в config.toml
    for name in PROVIDERS:
        cfg.backends.setdefault(name, provider_spec(name, env_price))
    env_url = os.environ.get("VOLYA_BASE_URL", "").rstrip("/")
    if env_url:
        cfg.backends["local"] = BackendSpec(
            "local", "openai", model=os.environ.get("VOLYA_MODEL", ""), base_url=env_url,
            api_key=os.environ.get("VOLYA_API_KEY", ""), price=env_price,
            context=_int(os.environ.get("VOLYA_CONTEXT"), 0))
        cfg.default, cfg.default_how = "local", "env"
    else:
        configured = data.get("default")
        cfg.default_how = "config" if configured else "default"
        if not configured:                     # ключ в окружении сам выбирает бэкенд
            configured = next((n for n in PROVIDERS if provider_has_key(n)), "")
            if configured:
                cfg.default_how = "key"
        cfg.default = configured or "anthropic"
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
