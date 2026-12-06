"""Минимальный агент в духе Freehand для Windows. Один файл, только stdlib.

Принцип: короткий промпт, один инструмент (PowerShell), модель сама управляет
контекстом (инструмент reset) и видит счётчик токенов/стоимости/времени.

Запуск:  $env:ANTHROPIC_API_KEY="sk-ant-..."; python freehand.py
         python freehand.py -p "почини падающий тест"
         python freehand.py -c          # продолжить последнюю сессию
Сессии: ~/.freehand/sessions/*.json (сохраняются после каждого шага)
Env:     FH_MODEL (по умолчанию claude-opus-5-5), FH_PRICE="вход,выход" ($/1M токенов)
"""
import json, os, subprocess, sys, time, glob, urllib.request, urllib.error

MODEL = os.environ.get("FH_MODEL", "claude-opus-5-5")
PRICE = [float(x) for x in os.environ.get("FH_PRICE", "0,0").split(",")]
MAX_OUT = 20000  # символов вывода команды, которые видит модель

SYSTEM = f"""You are an autonomous engineer working on the user's Windows machine.
Working directory: {{cwd}}. Shell: Windows PowerShell via the `powershell` tool.
You act only through that tool; there are no other rules or guardrails, so be careful with
destructive commands. Every tool result ends with a meter: context size, total tokens, cost,
elapsed time. Watch it. When context gets large or the task changes, call `reset` with a
summary of everything worth keeping; the history is then replaced by that summary.
Long output is truncated; filter it yourself (Select-Object, Select-String).
When the task is done, reply in plain text, briefly."""

TOOLS = [
    {"name": "powershell",
     "description": "Run a PowerShell command in the working directory. Returns combined stdout/stderr and exit code.",
     "input_schema": {"type": "object", "properties": {
         "command": {"type": "string"},
         "timeout": {"type": "integer", "description": "seconds, default 120"}},
         "required": ["command"]}},
    {"name": "reset",
     "description": "Replace the whole conversation history with a summary you write. Use to free context.",
     "input_schema": {"type": "object", "properties": {"summary": {"type": "string"}},
                      "required": ["summary"]}},
]

usage = {"in": 0, "out": 0, "ctx": 0}
t0 = time.time()


def api(messages):
    """Стриминг SSE: текст печатается по мере прихода, возвращает список блоков content."""
    body = json.dumps({"model": MODEL, "max_tokens": 8192, "stream": True,
                       "system": SYSTEM.format(cwd=os.getcwd()),
                       "tools": TOOLS, "messages": messages}).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", body,
        {"x-api-key": os.environ["ANTHROPIC_API_KEY"],
         "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        r = urllib.request.urlopen(req, timeout=600)
    except urllib.error.HTTPError as e:
        sys.exit(f"API {e.code}: {e.read().decode(errors='replace')}")
    blocks, jbuf, inp, out = {}, {}, 0, 0
    with r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            ev = json.loads(line[5:])
            t = ev.get("type")
            if t == "message_start":
                u = ev["message"]["usage"]
                inp = u["input_tokens"] + u.get("cache_read_input_tokens", 0)                     + u.get("cache_creation_input_tokens", 0)
            elif t == "content_block_start":
                b = dict(ev["content_block"])
                if b["type"] == "text":
                    b["text"] = ""
                blocks[ev["index"]] = b
                jbuf[ev["index"]] = ""
            elif t == "content_block_delta":
                d, i = ev["delta"], ev["index"]
                if d["type"] == "text_delta":
                    blocks[i]["text"] += d["text"]
                    print(d["text"], end="", flush=True)
                elif d["type"] == "input_json_delta":
                    jbuf[i] += d["partial_json"]
            elif t == "content_block_stop":
                i = ev["index"]
                if blocks[i]["type"] == "text":
                    print()
                elif blocks[i]["type"] == "tool_use":
                    blocks[i]["input"] = json.loads(jbuf[i] or "{}")
            elif t == "message_delta":
                out = ev["usage"]["output_tokens"]
            elif t == "error":
                sys.exit(f"API error: {ev['error']}")
    usage["in"] += inp; usage["out"] += out
    usage["ctx"] = inp + out
    return [blocks[i] for i in sorted(blocks)]


def meter():
    cost = (usage["in"] * PRICE[0] + usage["out"] * PRICE[1]) / 1e6
    return (f"\n[context {usage['ctx']} tok | total in {usage['in']} out {usage['out']}"
            f" | ${cost:.3f} | {int(time.time() - t0)}s]")


def run_ps(command, timeout=120):
    # UTF-8 вывод; stdin закрыт, чтобы интерактивные команды не вешали агент
    wrapped = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; " + command
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", wrapped],
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout)
        out = (p.stdout + p.stderr).decode("utf-8", "replace")
        out += f"\n[exit {p.returncode}]"
    except subprocess.TimeoutExpired:
        out = f"[timeout after {timeout}s, command killed]"
    if len(out) > MAX_OUT:
        h = MAX_OUT // 2
        out = out[:h] + f"\n...[truncated {len(out) - MAX_OUT} chars]...\n" + out[-h:]
    return out


SESS_DIR = os.path.join(os.path.expanduser("~"), ".freehand", "sessions")
SESS = os.path.join(SESS_DIR, time.strftime("%Y%m%d-%H%M%S") + ".json")


def save(messages):
    os.makedirs(SESS_DIR, exist_ok=True)
    with open(SESS, "w", encoding="utf-8") as f:
        json.dump({"cwd": os.getcwd(), "model": MODEL, "usage": usage, "messages": messages},
                  f, ensure_ascii=False)


def load_last():
    global SESS
    files = sorted(glob.glob(os.path.join(SESS_DIR, "*.json")))
    if not files:
        sys.exit("Нет сохранённых сессий")
    SESS = files[-1]
    d = json.load(open(SESS, encoding="utf-8"))
    usage.update(d["usage"])
    print(f"[продолжаю {os.path.basename(SESS)}, {len(d['messages'])} сообщений]")
    return d["messages"]


def turn(messages):
    """Крутит цикл модель -> инструменты, пока модель не ответит текстом."""
    while True:
        content = api(messages)
        messages.append({"role": "assistant", "content": content})
        results, reset_to = [], None
        for b in content:
            if b["type"] == "tool_use":
                inp = b["input"]
                if b["name"] == "reset":
                    reset_to = inp["summary"]
                    out = "ok"
                    print("· reset context")
                else:
                    print(f"$ {inp['command']}")
                    out = run_ps(inp["command"], inp.get("timeout", 120))
                    print(out)
                results.append({"type": "tool_result", "tool_use_id": b["id"],
                                "content": out + meter()})
        if not results:
            save(messages)
            return
        if reset_to is not None:
            messages[:] = [{"role": "user", "content": "Summary of prior work:\n" + reset_to
                            + "\n\nContinue the task."}]
        else:
            messages.append({"role": "user", "content": results})
        save(messages)


def main():
    if "ANTHROPIC_API_KEY" not in os.environ:
        sys.exit("Задайте ANTHROPIC_API_KEY")
    args = sys.argv[1:]
    messages = []
    if "-c" in args:
        args.remove("-c")
        messages = load_last()
    if len(args) > 1 and args[0] == "-p":
        messages.append({"role": "user", "content": " ".join(args[1:])})
        turn(messages); print(meter()); return
    while True:
        try:
            q = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            return
        if not q:
            continue
        messages.append({"role": "user", "content": q})
        try:
            turn(messages)
        except KeyboardInterrupt:
            print("\n[прервано]")
            # убрать висящий tool_use без результата, чтобы история осталась валидной
            while messages and not (messages[-1]["role"] == "user"
                                    and isinstance(messages[-1]["content"], str)):
                messages.pop()
        print(meter())


if __name__ == "__main__":
    main()
