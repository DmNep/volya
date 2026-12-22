"""Тексты для человека на двух языках: ключ -> (английский, русский).

Язык: VOLYA_LANG -> `lang` в config.toml -> язык интерфейса Windows (русский - ru, остальное - en).
Новый язык - ещё один элемент в LANGS и в каждом кортеже. Тексты для модели сюда не входят: они английские.
"""
from __future__ import annotations

import os

LANGS = ("en", "ru")
_current = None


def system_lang():
    if os.name == "nt":
        import ctypes
        primary = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
        return "ru" if primary == 0x19 else "en"
    return "ru" if os.environ.get("LANG", "").lower().startswith("ru") else "en"


def setup(preference=""):
    """Выбрать язык; preference - из config.toml. -> непонятое значение или ""."""
    global _current
    wanted = str(os.environ.get("VOLYA_LANG") or preference or "").strip().lower()
    _current = wanted if wanted in LANGS else system_lang()
    return "" if wanted in ("", "auto", _current) else wanted


def lang():
    if _current is None:
        setup()
    return _current


def t(key, /, **values):
    text = STRINGS[key][LANGS.index(lang())]
    return text.format(**values) if values else text


STRINGS = {
    # --- запуск и командная строка ---
    "hint": ("""
Volya needs a model. Pick either way and run volya again (lines are for PowerShell)

Local model, no key needed (LM Studio, Ollama, llama.cpp or any OpenAI-compatible server):
  $env:VOLYA_BASE_URL = "http://127.0.0.1:1234/v1"     # address of your server

Cloud with a token: volya --providers lists every built-in one (Anthropic, DeepSeek, OpenAI,
Gemini, Groq, Mistral, OpenRouter, xAI, Kimi, GLM, Qwen and more). For example DeepSeek:
  $env:DEEPSEEK_API_KEY = "sk-..."
  volya -b deepseek

These variables last for the current window. To avoid setting them every time, describe a backend in
{path}
Example: https://github.com/DmNep/volya#configuration""", """
Volya нужна модель. Выберите любой путь и запустите volya снова (строки для PowerShell).

Локальная модель, ключ не нужен (LM Studio, Ollama, llama.cpp и любой OpenAI-совместимый сервер):
  $env:VOLYA_BASE_URL = "http://127.0.0.1:1234/v1"     # адрес вашего сервера

Облако с токеном: `volya --providers` печатает всех встроенных (Anthropic, DeepSeek, OpenAI,
Gemini, Groq, Mistral, OpenRouter, xAI, Kimi, GLM, Qwen и другие). Например DeepSeek:
  $env:DEEPSEEK_API_KEY = "sk-..."
  volya -b deepseek

Переменные действуют в текущем окне. Чтобы не задавать их каждый раз, опишите бэкенд в
{path}
Пример: https://github.com/DmNep/volya/blob/master/docs/config.md"""),
    "error": ("[error] {error}", "[ошибка] {error}"),
    "banner": ("[volya {version} | {backend}: {model} | session {session}{extra}]",
               "[volya {version} | {backend}: {model} | сессия {session}{extra}]"),
    "about.title": ("[volya {version} | a full agent harness for Windows - with a philosophy of its own]",
                    "[volya {version} | полноценный харнесс для агента под Windows - со своей философией]"),
    "about.philosophy": ("[the philosophy: a minimal tool and no restrictions; the model is responsible for its part of the work, the human for theirs]",
                         "[философия: минималистичный инструмент и никаких ограничений; модель отвечает за свою часть работы, человек - за свою]"),
    "about.tool": ("[one tool: the console; no sandbox and no behaviour rules; stdlib only]",
                   "[инструмент один: консоль; песочницы и правил поведения нет; только stdlib]"),
    "about.providers": ("[{n} cloud providers built in: volya --providers | local server: VOLYA_BASE_URL]",
                        "[{n} облачных провайдеров встроены: volya --providers | локальный сервер: VOLYA_BASE_URL]"),
    "about.docs": ("[docs: https://github.com/DmNep/volya | MIT license | author DmNep]",
                   "[документация: https://github.com/DmNep/volya | лицензия MIT | автор DmNep]"),
    "doctor.head": ("[doctor: volya {version} | Python {python} | {platform} | console {encoding}]",
                    "[doctor: volya {version} | Python {python} | {platform} | консоль {encoding}]"),
    "doctor.cwd": ("[folder: {path}]", "[папка: {path}]"),
    "doctor.config": ("[config: {path} - found{warnings}]", "[конфиг: {path} - найден{warnings}]"),
    "doctor.no_config": ("[config: {path} - none, defaults are in use]",
                         "[конфиг: {path} - нет, работают умолчания]"),
    "doctor.warnings": ("warnings: {n}", "предупреждений: {n}"),
    "doctor.keys": ("[keys in the environment: {names}]", "[ключи в окружении: {names}]"),
    "doctor.no_keys": ("[keys in the environment: none (the list: volya --providers)]",
                       "[ключи в окружении: нет (список: volya --providers)]"),
    "doctor.backend": ("[backend: {name}{how}]", "[бэкенд: {name}{how}]"),
    "doctor.how_key": (" (chosen by the {env} key)", " (выбран по ключу {env})"),
    "doctor.how_config": (" (default in config.toml)", " (default из config.toml)"),
    "doctor.how_env": (" (VOLYA_BASE_URL)", " (по VOLYA_BASE_URL)"),
    "doctor.how_default": (" (the default of defaults)", " (умолчание)"),
    "doctor.model": ("[model: {model} @ {url}]", "[модель: {model} @ {url}]"),
    "doctor.no_key": ("[key {env} is not set - the server was not checked]",
                      "[ключ {env} не задан - сервер не проверялся]"),
    "doctor.server_ok": ("[server: responds | context window {window}]",
                         "[сервер: отвечает | окно {window}]"),
    "doctor.server_fail": ("[server: does not respond - {error}]", "[сервер: не отвечает - {error}]"),
    "doctor.window_unknown": ("unknown", "неизвестно"),
    "doctor.git": ("[git: {version}]", "[git: {version}]"),
    "doctor.no_git": ("[git: not found - /undo and folder snapshots are unavailable]",
                      "[git: не найден - /undo и снимки папки недоступны]"),
    "doctor.sessions": ("[sessions: {n} in {path}]", "[сессии: {n} в {path}]"),
    "model.current": ("current: {backend} ({model})", "текущий: {backend} ({model})"),
    "model.backends": ("backends: {names}", "бэкенды: {names}"),
    "providers.title": ("built-in cloud providers (* - the key is in the environment): -b NAME, key from the variable",
                        "встроенные облачные провайдеры (* - ключ есть в окружении): -b ИМЯ, ключ из переменной"),
    "providers.hint": ('Any other server: [backend.NAME] in config.toml. Azure OpenAI: kind = "openai" and its own base_url. Model: -m ID.',
                       'Любой другой сервер: [backend.ИМЯ] в config.toml. Azure OpenAI: kind = "openai" и свой base_url. Модель: -m ID.'),
    "effort.current": ("thinking level: {level}", "уровень размышления: {level}"),
    "effort.set": ("thinking level: {level} (the server checks it on the next request)",
                   "уровень размышления: {level} (сервер проверит его при следующем запросе)"),
    "effort.none": ("thinking level is not sent, the server or model default applies",
                    "уровень размышления не отправляется, действует умолчание сервера или модели"),
    "model.set": ("[model: {model}]", "[модель: {model}]"),
    "session.none_such": ("no session {name!r} (list: {how})", "нет сессии {name!r} (список: {how})"),
    "session.no_saved": ("no saved sessions", "нет сохранённых сессий"),
    "session.row_count": ("{n:>4} msg.", "{n:>4} сообщ."),
    "cli.description": ("Volya: a full agent harness for {platform}, with a philosophy of its own - a minimal tool and no restrictions.",
                        "Volya: полноценный харнесс для агента ({platform}) со своей философией - минималистичный инструмент и никаких ограничений."),
    "cli.docs": ("Documentation: https://github.com/DmNep/volya#readme",
                 "Документация: https://github.com/DmNep/volya/blob/master/README.ru.md"),
    "cli.task": ("TASK", "ЗАДАЧА"),
    "cli.tasks_file": ("TASKS-FILE", "ФАЙЛ-ЗАДАЧ"),
    "cli.queue": ("run tasks from a file, one per line (or @file.txt as one task)",
                  "выполнить задачи из файла: по строке на задачу (или @файл.txt как одну задачу)"),
    "queue.start": ("[queue: {n} tasks, one session]", "[очередь: шт. {n}, одна сессия]"),
    "queue.item": ("[task {i}/{n}: {text}]", "[задача {i}/{n}: {text}]"),
    "queue.done": ("[queue finished, exit {code}]", "[очередь завершена, код выхода {code}]"),
    "queue.empty": ("[queue file is empty]", "[файл очереди пуст]"),
    "queue.no_file": ("[no such queue file: {path}]", "[нет такого файла очереди: {path}]"),
    "cli.name": ("NAME", "ИМЯ"),
    "cli.share": ("SHARE", "ДОЛЯ"),
    "cli.prompt": ("run one task and exit; `-p -` reads the task from stdin",
                   "выполнить одну задачу и выйти; `-p -` читает задачу из stdin"),
    "note.prompt": ("note> ", "заметка> "),
    "cli.quiet": ("with -p print only the final answer (on failure, the error)",
                  "с -p печатать только итоговый ответ (при сбое - ошибку)"),
    "cli.empty_task": ("the task from stdin is empty", "задача из stdin пустая"),
    "cli.continue": ("continue the last session", "продолжить последнюю сессию"),
    "cli.session": ("continue the session with this name or create it",
                    "продолжить сессию с этим именем или создать её"),
    "cli.nocwd": ("with -s, do not jump to the session folder",
                  "с -s, не переходить в папку сессии"),
    "cli.list": ("show saved sessions and exit", "показать сохранённые сессии и выйти"),
    "cli.fork": ("copy a session SOURCE [NEW_NAME] and work in the copy",
                 "скопировать сессию ИСТОЧНИК [НОВОЕ_ИМЯ] и работать в копии"),
    "cli.undo": ("enable turn undo (/undo): snapshot the folder before each turn",
                 "включить откат хода (/undo): снимок папки перед каждым ходом"),
    "cli.autocompact": ("ask the model to reset when the window is this full (0.8)",
                        "при заполнении окна на эту долю (0.8) просить модель сделать reset"),
    "cli.sound": ("play a short sound signal after the answer",
                  "короткий звуковой сигнал после ответа"),
    "cli.trace_thinking": ("write the model's thinking to the trace file",
                  "писать размышления модели в файл trace"),
    "cli.max_steps": ("stop the turn after this many model calls",
                     "остановить ход после этого числа обращений к модели"),
    "cli.no_subagents": ("do not give the subagent tool (subagents cannot nest)",
                         "не выдавать инструмент subagent (субагенты не вкладываются)"),
    "cli.about": ("print the emblem, version and links, then exit",
                  "напечатать эмблему, версию и ссылки, затем выйти"),
    "cli.doctor": ("self-check: config, keys, backend, server, git, and exit",
                   "самопроверка: конфиг, ключи, бэкенд, сервер, git, затем выйти"),
    "cli.providers": ("list the built-in cloud providers and their key variables, then exit",
                      "показать встроенных облачных провайдеров и их переменные с ключом, затем выйти"),
    "cli.probe": ("check the server of the selected backend and exit",
                  "проверить сервер выбранного бэкенда и выйти"),
    "cli.backend": ("backend name from config.toml", "имя бэкенда из config.toml"),
    "cli.model": ("model id", "id модели"),
    "cli.no_backend": ("no backend {name!r}; available: {names}", "нет бэкенда {name!r}; есть: {names}"),
    "cli.for_config": ("\nfor config.toml:\n", "\nдля config.toml:\n"),
    "cli.undo_off": ("[undo not enabled: {reason}]", "[откат не включён: {reason}]"),
    "cli.resume": ("[resuming {name}, messages: {n}]", "[продолжаю {name}: {n} сообщений]"),
    # --- слэш-команды ---
    "alias.bad_name": ("alias {key!r}: invalid name", "алиас {key!r}: недопустимое имя"),
    "alias.shadows": ("alias {key!r} hides a real command, skipped", "алиас {key!r} перекрывает настоящую команду, пропущен"),
    "alias.no_target": ("alias {key!r} -> {value!r}: no command {target!r} (an alias to an alias is not supported)",
                        "алиас {key!r} -> {value!r}: нет команды {target!r} (алиас на алиас не поддерживается)"),
    "cmd.ambiguous": ("/{word}: several commands match: {names}", "/{word}: подходит несколько команд: {names}"),
    "cmd.unknown": ("unknown command /{word} (list: /help)", "неизвестная команда /{word} (список: /help)"),
    "cmd.quit": ("exit (the session is already saved)", "выйти (сессия уже сохранена)"),
    "cmd.help": ("list of commands", "список команд"),
    "cmd.version": ("version of this running Volya", "версия этой запущенной Воли"),
    "cmd.about": ("what this is: version, providers, docs", "что это: версия, провайдеры, документация"),
    "cmd.doctor": ("self-check: config, keys, backend, server, git", "самопроверка: конфиг, ключи, бэкенд, сервер, git"),
    "cmd.redact": ("mask passwords and tokens on screen: /redact on | off",
                   "маскировать пароли и токены на экране: /redact вкл | выкл"),
    "cmd.redact.usage": ("usage: /redact on | off", "использование: /redact вкл | выкл"),
    "cmd.redact.on": ("passwords are masked on screen (redact on)", "пароли маскируются на экране (redact вкл)"),
    "cmd.redact.off": ("passwords are shown as-is (redact off)", "пароли показываются как есть (redact выкл)"),
    "cmd.effort": ("show or set thinking level: /effort [level | default]",
                   "показать или задать уровень размышления: /effort [уровень | default]"),
    "cmd.model": ("show or change model/backend: /model [backend | model id]",
                  "показать или сменить модель/бэкенд: /model [бэкенд | id модели]"),
    "cmd.meter": ("detailed context, token and cost counter", "подробный счётчик контекста, токенов и стоимости"),
    "cmd.clear": ("clear the conversation history", "очистить историю диалога"),
    "cmd.cwd": ("show or change the working folder: /cwd [path]", "показать или сменить рабочую папку: /cwd [путь]"),
    "cmd.session": ("list sessions or switch: /session [number | name]",
                    "список сессий или переход: /session [номер | имя]"),
    "cmd.new": ("start a new session: /new [name]", "начать новую сессию: /new [имя]"),
    "cmd.rename": ("rename the session: /rename [name]", "переименовать сессию: /rename [имя]"),
    "cmd.fork": ("copy the current session and work in the copy: /fork [name]",
                 "скопировать текущую сессию и работать в копии: /fork [имя]"),
    "cmd.copy": ("copy the last answer to the clipboard", "скопировать последний ответ в буфер обмена"),
    "copy.done": ("[copied: {n} chars]", "[скопировано: {n} симв.]"),
    "copy.nothing": ("nothing to copy: the last turn had no text", "нечего копировать: в последнем ходе не было текста"),
    "copy.failed": ("could not access the clipboard", "не удалось обратиться к буферу обмена"),
    "cmd.undo": ("undo the last turn: files and history (needs --undo)",
                 "откатить последний ход: файлы и историю (нужен флаг --undo)"),
    "cmd.remember": ("standing notes for every session: /remember [text | - to clear]",
                     "постоянные заметки для каждой сессии: /remember [текст | - убрать]"),
    "remember.cleared": ("[reminders cleared]", "[напоминания убраны]"),
    "remember.empty": ("[nothing remembered yet; try: /remember always use the venv]",
                       "[пока ничего нет; попробуй: /remember всегда используй venv]"),
    "remember.global_head": ("[global ({n}):]", "[глобальные ({n}):]"),
    "remember.project_head": ("[this project ({n}):]", "[этого проекта ({n}):]"),
    "remember.hint": ("[applies from the next request; /remember g|p - show one; /remember -g|-p|off - clear]",
                      "[применится со следующего запроса; /remember g|p - показать одно; -g|-p|off - убрать]"),
    "remember.duplicate": ("[already remembered]", "[уже есть в заметках]"),
    "remember.too_long": ("[too long: reminders are capped at {n} characters]",
                          "[слишком длинно: лимит заметок {n} символов]"),
    "remember.saved": ("[remembered -> {path} ({n} chars)]", "[запомнил -> {path} ({n} симв.)]"),
    "cmd.sound": ("sound signal after answers: /sound [on | off]",
                  "звуковой сигнал после ответов: /sound [включить | выключить]"),
    "sound.on": ("[sound on: I will chime when the answer is ready]",
                 "[звук включён: сигнал после ответа]"),
    "sound.off": ("[sound off]", "[звук выключен]"),
    "cmd.compact": ("ask the model to summarize and reset the context",
                    "попросить модель сделать резюме и сбросить контекст (reset)"),
    "cmd.trace": ("where the trace and session files are", "где лежат трассировка и файл сессии"),
    "cmd.probe": ("check the connected server: tools, Cyrillic, usage, window, speed",
                  "проверить подключённый сервер: инструменты, кириллица, usage, окно, скорость"),
    "cmd.skills": ("list skills (markdown instructions for the model)", "список навыков (markdown-инструкции для модели)"),
    "help.aliases": ("  aliases: {names}", "  алиасы: {names}"),
    "help.custom": ("  your commands:", "  свои команды:"),
    "help.keys": ('  Shift+Enter - new line, Enter - send, """ - text block, Tab - complete a command',
                  '  Shift+Enter - новая строка, Enter - отправить, """ - блок текста, Tab - дополнить команду'),
    "meter.speed": (" | last reply {tps:.1f} tok/s", " | последний ответ {tps:.1f} ток/с"),
    "meter.read": ("read {approx}{tps:.0f}", "read {approx}{tps:.0f}"),
    "meter.gen": ("gen {approx}{tps:.0f} tok/s", "gen {approx}{tps:.0f} tok/s"),
    "meter.history": ("[messages in history: {n} | session: {session}{speed}]",
                      "[сообщений в истории: {n} | сессия: {session}{speed}]"),
    "clear.done": ("[history cleared]", "[история очищена]"),
    "cwd.other": ("[created in {then}, but that folder no longer exists; to move: /cwd]",
                  "[создана в папке {then}, но её уже нет; перейти: /cwd]"),
    "cwd.returned": ("[folder: {then}]", "[папка: {then}]"),
    "age.days": ("{n} d ago", "{n} д назад"),
    "age.hours": ("{n} h ago", "{n} ч назад"),
    "age.minutes": ("{n} min ago", "{n} мин назад"),
    "age.now": ("just now", "только что"),
    "session.opened": ("[session {name}, messages: {n}]", "[сессия {name}: {n} сообщений]"),
    "session.new": ("[new session {name}]", "[новая сессия {name}]"),
    "session.current": ("session {name}", "сессия {name}"),
    "session.renamed": ("[session {old} is now {name}]", "[сессия {old} теперь {name}]"),
    "session.bad_name": ("empty session name", "пустое имя сессии"),
    "session.forked": ("[copy {name}, messages: {n}]", "[копия {name}: {n} сообщений]"),
    "session.exists": ("session {name} already exists", "сессия {name} уже есть"),
    "session.not_saved": ("[session is not being saved: {error}]", "[сессия не сохраняется: {error}]"),
    "undo.done": ("[undone: new files removed {created}, changed files restored {changed}]",
                  "[откат: удалено новых файлов {created}, восстановлено изменённых {changed}]"),
    "undo.request": ("the request was: {text}", "запрос был: {text}"),
    "undo.disabled": ("undo is off: start volya with --undo", "откат выключен: запустите volya с флагом --undo"),
    "undo.turned_off": ("[undo is off: {reason}]", "[откат выключен: {reason}]"),
    "undo.follows": ("[undo now follows this folder]", "[откат теперь следит за этой папкой]"),
    "undo.no_git": ("git is not found in PATH", "git не найден в PATH"),
    "undo.too_big": ("{path} is too big for snapshots (drive root or home folder)",
                     "{path} слишком велика для снимков (корень диска или домашняя папка)"),
    "undo.timeout": ("git {command}: timed out ({seconds}s), the folder is too big",
                     "git {command}: превышено время ({seconds}с), папка слишком большая"),
    "undo.nothing": ("nothing to undo", "нечего откатывать"),
    "undo.other_session": ("another session worked in this folder after that turn, undo would touch its changes",
                           "после этого хода в этой папке работала другая сессия, откат задел бы её изменения"),
    "compact.not_called": ("[the model did not call reset; history is not compacted]",
                           "[модель не вызвала reset; история не сжата]"),
    "trace.trace": ("trace:   {path}", "трассировка: {path}"),
    "trace.session": ("session: {path}", "сессия:      {path}"),
    "skills.none": ("no skills. Put .md files into ~/.volya/skills/ or .volya/skills/ of the project",
                    "навыков нет. Положите .md в ~/.volya/skills/ или .volya/skills/ проекта"),
    "skills.project": ("project", "проект"),
    "skills.global": ("global", "общий"),
    # --- конфиг ---
    "config.unreadable": ("config.toml was not read: {error}", "config.toml не прочитан: {error}"),
    "config.kind": ("backend.{name}: unknown kind {kind!r} (anthropic or openai)",
                    "backend.{name}: неизвестный kind {kind!r} (нужен anthropic или openai)"),
    "config.default": ("default = {name!r}: no such backend, using anthropic",
                       "default = {name!r}: такого backend нет, беру anthropic"),
    "config.profile": ("profile.{mask}: unknown fields {names}", "profile.{mask}: неизвестные поля {names}"),
    "config.context_type": ("backend.{name}: context = {value} is not a positive number of tokens, ignoring it",
                            "backend.{name}: context = {value} не число токенов, игнорирую"),
    "config.profile_price": ("profile.{mask}: price must be a pair of numbers, ignoring it",
                             "profile.{mask}: price должен быть парой чисел, игнорирую"),
    "config.profile_context": ("profile.{mask}: context must be a positive number of tokens, ignoring it",
                               "profile.{mask}: context должен быть числом токенов, игнорирую"),
    "config.autocompact_type": ("autocompact: a number from 0 to 1 is needed", "autocompact: нужно число от 0 до 1"),
    "config.autocompact_range": ("autocompact must be between 0 and 1 (for example 0.8), turning it off",
                                 "autocompact должен быть в диапазоне от 0 до 1 (например 0.8), выключаю"),
    "config.lang": ("lang = {value!r}: unknown language (en, ru or auto)",
                    "lang = {value!r}: неизвестный язык (en, ru или auto)"),
    # --- бэкенды ---
    "backend.no_url": ("backend {name}: base_url is not set", "backend {name}: не задан base_url"),
    "backend.kind": ("backend {name}: unknown kind {kind!r}", "backend {name}: неизвестный kind {kind!r}"),
    "backend.no_key_env": ("{var} is not set", "не задан {var}"),
    "backend.cut": ("the response stream ended before completion", "поток ответа оборван до завершения"),
    "backend.unreachable": ("server is unreachable ({url}): {reason}", "сервер недоступен ({url}): {reason}"),
    "backend.network": ("network error ({url}): {error}", "сетевая ошибка ({url}): {error}"),
    "backend.broken": ("stream broke: {error}", "обрыв потока: {error}"),
    "backend.no_models": ("server {url} is unreachable or returned no models: {error}",
                          "сервер {url} недоступен или не вернул модели: {error}"),
    # --- ход ---
    "turn.interrupted": ("[interrupted]", "[прервано]"),
    "turn.overflow": ("[context overflow] {error}\n  Compaction failed. Start over (/new, this session is kept) "
                      "or clear the history (/clear); check context in config.toml.",
                      "[контекст переполнен] {error}\n  Сжать не удалось. Начните заново (/new, прежняя сессия "
                      "сохранится) или очистите историю (/clear); проверьте context в config.toml."),
    "turn.full": ("[context {percent}%: /compact frees space]", "[контекст {percent}%: /compact освободит место]"),
    "image.too_big": ("[{name} is over 1.5 MB, so only the path was sent]",
                      "[{name} больше 1,5 МБ, поэтому ушёл только путь]"),
    "turn.retry": ("[retry {n}/{total} in {wait}s: {error}]", "[повтор {n}/{total} через {wait}с: {error}]"),
    "turn.compacting": ("[context overflow: compacting history]", "[контекст переполнен: сжимаю историю]"),
    "turn.no_summary": ("the model gave no usable summary", "модель не дала пригодного резюме"),
    "turn.damaged": ("[damaged text in the summary: {words}; asking to rewrite]",
                     "[в резюме испорчен текст: {words}; прошу переписать]"),
    "turn.stopped": ("[stopped: {steps} model calls in one turn]", "[остановлено: {steps} обращений к модели за ход]"),
    "turn.empty_retry": ("[empty model reply, retrying]", "[пустой ответ модели, повторяю]"),
    "turn.empty": ("[empty model reply]", "[пустой ответ модели]"),
    # --- проверка сервера ---
    "probe.server": ("server: {model}", "сервер: {model}"),
    "probe.window": ("  context window: {window}", "  окно контекста: {window}"),
    "probe.no_window": ("not reported (set context in config.toml)", "не сообщается (задайте context в config.toml)"),
    "probe.no": ("NO", "НЕТ"),
    "probe.text": ("text reply", "текстовый ответ"),
    "probe.usage": ("usage from the server", "usage от сервера"),
    "probe.tokens": ("in {tin}, out {tout}", "вход {tin}, выход {tout}"),
    "probe.no_usage": ("not sent, the counter will be approximate", "не присылает, счётчик будет приблизительным"),
    "probe.call": ("tool call", "вызов инструмента"),
    "probe.answered_text": ("the model answered with text", "модель ответила текстом"),
    "probe.args": ("arguments (Cyrillic and backslashes)", "аргументы (кириллица и обратные слеши)"),
    "probe.result": ("tool result reaches the model", "результат инструмента доходит до модели"),
    "probe.speed": ("  speed (including prompt processing): {tps:.1f} tok/s",
                    "  скорость (с учётом обработки промпта): {tps:.1f} ток/с"),
    "probe.thinking": ("  thinking: {state}", "  размышления: {state}"),
    "probe.thinking_yes": ("sent separately", "приходят отдельно"),
    "probe.thinking_no": ("not seen", "не замечены"),
    "probe.silent_window": ("# context = 32768   # the server does not report its window",
                            "# context = 32768   # сервер окно не сообщает"),
    # --- субагенты ---
    "subagent.need_task": ("[error: subagent start needs a non-empty string argument `task`]",
                           "[ошибка: subagent start требует строковый аргумент `task`]"),
    "subagent.task_too_long": ("[error: task is longer than {n} characters; put it in a file and "
                               "send \"Read <path> and do what it says\"]",
                               "[ошибка: задача длиннее {n} символов; положите её в файл и отправьте "
                               "\"Прочитай <путь> и сделай, как там написано\"]"),
    "subagent.limit": ("[error: {n} subagents are already running; wait for one to finish]",
                       "[ошибка: уже работает {n} субагентов; дождитесь завершения одного]"),
    "subagent.name_taken": ("[error: a subagent with the name {name!r} is already running]",
                            "[ошибка: субагент с именем {name!r} уже работает]"),
    "subagent.no_cwd": ("[error: no such folder: {path}]", "[ошибка: нет такой папки: {path}]"),
    "subagent.spawn_failed": ("[error: could not start the subagent: {error}]",
                              "[ошибка: не удалось запустить субагента: {error}]"),
    "subagent.started": ("[subagent id={sid} pid={pid}]\nlog: {log}\n"
                         "wait for it with: subagent wait id={sid}",
                         "[субагент id={sid} pid={pid}]\nлог: {log}\n"
                         "ждите его: subagent wait id={sid}"),
    "subagent.running": ("[subagent {sid}: running for {age}]\nlog tail:\n{tail}",
                         "[субагент {sid}: работает {age}]\nхвост лога:\n{tail}"),
    "subagent.no_log": ("(no log yet)", "(лога пока нет)"),
    "subagent.finished": ("[subagent {sid}: finished]\nfinal answer:\n{answer}\n{usage}",
                          "[субагент {sid}: завершён]\nфинальный ответ:\n{answer}\n{usage}"),
    "subagent.no_answer": ("(the subagent ended without a text answer; check its session)",
                           "(субагент закончил без текстового ответа; проверьте его сессию)"),
    "subagent.usage": ("usage: in {tin}, out {tout}", "расход: вход {tin}, выход {tout}"),
    "subagent.no_usage": ("usage: unknown", "расход: неизвестен"),
    "subagent.no_such": ("[error: no subagent {id!r}; see subagent list]",
                         "[ошибка: нет субагента {id!r}; см. subagent list]"),
    "subagent.none": ("no live subagents", "живых субагентов нет"),
    "subagent.header": ("live subagents:", "живые субагенты:"),
    "subagent.state.running": ("running", "работает"),
    "subagent.state.dead": ("finished", "завершён"),
    "subagent.need_text": ("[error: subagent send needs a non-empty string argument `text`]",
                           "[ошибка: subagent send требует непустой строковый аргумент `text`]"),
    "subagent.text_too_long": ("[error: the message is longer than {n} characters]",
                               "[ошибка: сообщение длиннее {n} символов]"),
    "subagent.sent": ("[message sent to subagent {sid}]", "[сообщение отправлено субагенту {sid}]"),
    "subagent.dead": ("[error: subagent {sid} is not running; the message was not written]",
                      "[ошибка: субагент {sid} не работает; сообщение не записано]"),
    "subagent.send_failed": ("[error: could not write to the mailbox: {error}]",
                             "[ошибка: не удалось записать в ящик: {error}]"),
    "subagent.no_mail": ("no new mail", "новых писем нет"),
    "cli.inbox": ("mailbox of this agent (<session>.inbox of a subagent): mail from the parent",
                  "ящик этого агента (<сессия>.inbox субагента): письма от родителя"),
    "subagent.unknown": ("[error: unknown subagent action {action!r}; actions: start, send, wait, list, help]",
                         "[ошибка: неизвестное действие субагента {action!r}; действия: start, send, wait, list, help]"),
}
