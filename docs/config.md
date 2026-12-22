# Конфигурация

Файл `~/.volya/config.toml` (`C:\Users\<вы>\.volya\config.toml`). Он необязателен: без него есть бэкенды `anthropic` (ключ из `ANTHROPIC_API_KEY`) и `deepseek` (токен из `DEEPSEEK_API_KEY`). Приоритет: аргументы CLI, окружение, config.toml, значения по умолчанию.

```toml
default = "strata"               # бэкенд без -b
undo = false                     # откат хода, то же что --undo
# speed = true                   # в счётчике скорость чтения промпта и генерации (см. ниже)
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

## Скорость в счётчике

`speed = true` добавляет в счётчик `read` и `gen` — сколько токенов в секунду модель читает промпт и пишет ответ. Локальный сервер (Strata, llama.cpp) присылает их сам, в поле `timings`. Облачные API такого поля не отдают, поэтому Воля считает сама: `read` — входящие токены делить на время до первого чанка, `gen` — исходящие токены делить на остаток задержки. Такая оценка печатается с `~` (`~read 1200 ~gen 40 tok/s`): в неё входят сеть и очередь, а у DeepSeek и Anthropic во входящих токенах есть кэш, прочитанный почти мгновенно, — `~read` из-за этого завышен. Если ответ пришёл одним куском, `gen` нет; если сервер не прислал `usage` и токены оценены на глаз, скоростей нет вовсе. Замер сервера всегда важнее оценки и печатается без `~`.

## Встроенные провайдеры

Ключ в переменной окружения включает своего провайдера: `volya --providers` печатает список и помечает звёздочкой те, у которых ключ уже задан. Запуск: `volya -b имя`, модель: `-m`. Если в `config.toml` не задан `default`, основным становится первый по этому списку провайдер, у которого есть ключ.

| Имя | Переменная с ключом | `base_url` | Модель по умолчанию |
| --- | --- | --- | --- |
| `anthropic` | `ANTHROPIC_API_KEY` | `https://api.anthropic.com` | `claude-sonnet-5-5` |
| `deepseek` | `DEEPSEEK_API_KEY` | `https://api.deepseek.com` | `deepseek-flash` |
| `openai` | `OPENAI_API_KEY` | `https://api.openai.com/v1` | первая из `/models` |
| `gemini` | `GEMINI_API_KEY` | `https://generativelanguage.googleapis.com/v1beta/openai` | первая из `/models` |
| `openrouter` | `OPENROUTER_API_KEY` | `https://openrouter.ai/api/v1` | первая из `/models` |
| `xai` | `XAI_API_KEY` | `https://api.x.ai/v1` | первая из `/models` |
| `groq` | `GROQ_API_KEY` | `https://api.groq.com/openai/v1` | первая из `/models` |
| `mistral` | `MISTRAL_API_KEY` | `https://api.mistral.ai/v1` | первая из `/models` |
| `perplexity` | `PERPLEXITY_API_KEY` | `https://api.perplexity.ai` | первая из `/models` |
| `together` | `TOGETHER_API_KEY` | `https://api.together.xyz/v1` | первая из `/models` |
| `fireworks` | `FIREWORKS_API_KEY` | `https://api.fireworks.ai/inference/v1` | первая из `/models` |
| `deepinfra` | `DEEPINFRA_API_KEY` | `https://api.deepinfra.com/v1/openai` | первая из `/models` |
| `cerebras` | `CEREBRAS_API_KEY` | `https://api.cerebras.ai/v1` | первая из `/models` |
| `nebius` | `NEBIUS_API_KEY` | `https://api.studio.nebius.ai/v1` | первая из `/models` |
| `sambanova` | `SAMBANOVA_API_KEY` | `https://api.sambanova.ai/v1` | первая из `/models` |
| `hyperbolic` | `HYPERBOLIC_API_KEY` | `https://api.hyperbolic.xyz/v1` | первая из `/models` |
| `moonshot` | `MOONSHOT_API_KEY` | `https://api.moonshot.ai/v1` | первая из `/models` |
| `zhipu` | `ZAI_API_KEY`, `ZHIPU_API_KEY` | `https://open.bigmodel.cn/api/paas/v4` | первая из `/models` |
| `dashscope` | `DASHSCOPE_API_KEY` | `https://dashscope-intl.aliyuncs.com/compatible-mode/v1` | первая из `/models` |
| `minimax` | `MINIMAX_API_KEY` | `https://api.minimax.io/v1` | первая из `/models` |
| `stepfun` | `STEPFUN_API_KEY` | `https://api.stepfun.com/v1` | первая из `/models` |
| `ollama` | `OLLAMA_API_KEY` | `https://ollama.com/v1` | первая из `/models` |
| `github` | `GITHUB_MODELS_TOKEN` | `https://models.github.ai/inference` | первая из `/models` |
| `nvidia` | `NVIDIA_API_KEY` | `https://integrate.api.nvidia.com/v1` | первая из `/models` |
| `cohere` | `COHERE_API_KEY` | `https://api.cohere.ai/compatibility/v1` | первая из `/models` |
| `siliconflow` | `SILICONFLOW_API_KEY` | `https://api.siliconflow.cn/v1` | первая из `/models` |
| `novita` | `NOVITA_API_KEY` | `https://api.novita.ai/v3/openai` | первая из `/models` |

Все, кроме `anthropic`, — обычный `kind = "openai"`; отдельного кода в бэкендах нет, только таблица `PROVIDERS` в `config.py`. Пустая модель значит «первая из `/models`»: у агрегаторов (`openrouter`, `together`, `fireworks`, `deepinfra`, `siliconflow`, `novita`) модель лучше задать самому — `volya -b openrouter -m поставщик/модель`. Встроенным облачным бэкендам `think_tags` выключен: `<think>` в облачном ответе — обычный текст. Цены не зашиты — `price = [вход, выход]` в `[backend.имя]`, если нужен счётчик в долларах. Свой `[backend.имя]` заменяет встроенный бэкенд с тем же именем.

Azure OpenAI в таблицу не входит — адрес у каждого свой: `kind = "openai"`, `base_url = "https://<ресурс>.openai.azure.com/openai/v1"`, ключ уходит заголовком `api-key`. AWS Bedrock и Google Vertex не OpenAI-совместимы: их подключают через прокси вроде LiteLLM как обычный `kind = "openai"`.

### DeepSeek

Токен `DEEPSEEK_API_KEY` включает бэкенд `deepseek`: `kind = "openai"`, `base_url = "https://api.deepseek.com"`, `model = "deepseek-flash"`, `api_key_env = "DEEPSEEK_API_KEY"`. Запуск: `volya -b deepseek` или `volya -b deepseek -m deepseek-v4-pro`.

DeepSeek в режиме размышлений требует возвращать `reasoning_content` прошлых ответов, когда в запросе есть инструменты. Поэтому встроенный бэкенд задаёт `reasoning_history = true`, `think_tags = false` и `max_tokens = 0` (поле не отправляется, действует умолчание DeepSeek). Свой `[backend.deepseek]` заменяет встроенный; если его `base_url` указывает на `api.deepseek.com`, `reasoning_history` и `think_tags` подставляются автоматически, но их можно задать явно. `max_tokens` в своём описании задайте сами, если не устраивает умолчание сервера.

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
| `DEEPSEEK_API_KEY` | токен DeepSeek API для встроенного бэкенда `deepseek` |
| `VOLYA_BASE_URL` | OpenAI-совместимый сервер: создаёт бэкенд `local` и делает его основным |
| `VOLYA_API_KEY` | Bearer-ключ для этого сервера |
| `VOLYA_MODEL` | модель |
| `VOLYA_CONTEXT` | окно в токенах для бэкенда `local` |
| `VOLYA_PRICE` | `вход,выход` в $ за 1M токенов |
| `VOLYA_LANG` | язык сообщений `en` или `ru`, важнее `lang` из конфига |
| `VOLYA_HOME` | каталог состояния вместо `~/.volya` |

## Алиасы

`имя = "команда [аргументы]"`. Алиас не может перекрывать команду или ссылаться на другой алиас: о таком Volya предупредит при запуске.
