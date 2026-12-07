# Конфигурация

Файл `~/.volya/config.toml` (`C:\Users\<вы>\.volya\config.toml`). Он необязателен: без него есть бэкенд `anthropic` (ключ из `ANTHROPIC_API_KEY`). Приоритет: аргументы CLI, окружение, config.toml, значения по умолчанию.

```toml
default = "strata"               # бэкенд без -b
undo = false                     # откат хода, то же что --undo
# lang = "en"                    # язык сообщений: en, ru, auto (по умолчанию язык Windows)
# autocompact = 0.8              # порог сжатия; без строки - авто, 0 - выключено

[backend.strata]
kind = "openai"                  # openai (любой совместимый сервер) или anthropic
base_url = "http://127.0.0.1:8094/v1"
context = 32768

[backend.sonnet]
kind = "anthropic"
model = "claude-sonnet-5-5"
api_key_env = "ANTHROPIC_API_KEY"
price = [3, 15]

[alias]
ds = "model strata"              # /ds == /model strata
```

## Поля бэкенда

| Поле | Назначение |
| --- | --- |
| `kind` | `openai` или `anthropic`, обязательно |
| `base_url` | адрес сервера |
| `model` | id модели; у локального сервера по умолчанию первая загруженная |
| `api_key_env` | имя переменной окружения с ключом (предпочтительно) |
| `api_key` | сам ключ; не кладите такой файл в репозиторий |
| `price` | `[вход, выход]` в $ за 1M токенов, только для счётчика |
| `context` | окно в токенах, если сервер его не сообщает или завышает |

Здесь же можно задать любое поле [профиля](profiles.md).

## Переменные окружения

| Переменная | Назначение |
| --- | --- |
| `ANTHROPIC_API_KEY` | ключ Anthropic |
| `VOLYA_BASE_URL` | OpenAI-совместимый сервер: создаёт бэкенд `local` и делает его основным |
| `VOLYA_API_KEY` | Bearer-ключ для этого сервера |
| `VOLYA_MODEL` | модель |
| `VOLYA_CONTEXT` | окно в токенах для бэкенда `local` |
| `VOLYA_PRICE` | `вход,выход` в $ за 1M токенов |
| `VOLYA_LANG` | язык сообщений `en` или `ru`, важнее `lang` из конфига |
| `VOLYA_HOME` | каталог состояния вместо `~/.volya` |

## Алиасы

`имя = "команда [аргументы]"`. Алиас не может перекрывать команду или ссылаться на другой алиас: о таком Volya предупредит при запуске.
