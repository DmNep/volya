"""python -m evals -b strata [-b sonnet] [--only fix_bug] [--repeat 3]

Модель выполняет команды на этой машине без песочницы; каждая задача идёт в своей временной папке.
"""
import argparse
import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from volya import cli, config
from volya.backends import BackendError
from volya.session import Session
from volya.trace import path_for
from volya.ui import Console

from .tasks import TASKS

MAX_STEPS = 15
RESULTS = Path(__file__).resolve().parent / "results"


def run_task(cfg, backend_name, task, max_steps=MAX_STEPS):
    """Одна задача в чистой папке и чистом VOLYA_HOME (чтобы не мешали ваши навыки и сессии)."""
    old_cwd, old_home = os.getcwd(), os.environ.get("VOLYA_HOME")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        work = Path(tmp) / "work"
        work.mkdir()
        os.environ["VOLYA_HOME"] = str(Path(tmp) / "home")
        try:
            os.chdir(work)
            task.setup(work)
            log = io.StringIO()
            agent = cli.build_agent(cfg, backend_name, None, Console(log), Session("eval"))
            agent.max_steps = max_steps
            started = time.time()
            finished = agent.ask(task.prompt)
            seconds = time.time() - started
            answer = ""
            for m in reversed(agent.messages):
                if m["role"] == "assistant":
                    answer = "".join(b.get("text", "") for b in m["content"] if b["type"] == "text")
                    break
            trace_file = path_for("eval")
            events = [json.loads(x) for x in trace_file.read_text(encoding="utf-8").splitlines()] \
                if trace_file.exists() else []
            ok = bool(finished) and bool(task.check(work, answer))
            return {"task": task.name, "backend": backend_name, "model": agent.backend.model, "ok": ok,
                    "seconds": round(seconds, 1), "model_calls": sum(e["t"] == "model" for e in events),
                    "tool_calls": sum(e["t"] == "tool" for e in events),
                    "errors": sum(e["t"] == "error" for e in events),
                    "tokens_in": agent.usage["in"], "tokens_out": agent.usage["out"],
                    "answer": answer[:500], "log": "" if ok else log.getvalue()[-3000:]}
        finally:
            os.chdir(old_cwd)
            if old_home is None:
                os.environ.pop("VOLYA_HOME", None)
            else:
                os.environ["VOLYA_HOME"] = old_home


def summary(rows):
    out = []
    for name in dict.fromkeys(r["backend"] for r in rows):
        mine = [r for r in rows if r["backend"] == name]
        passed = sum(r["ok"] for r in mine)
        out.append(f"{name} ({mine[0]['model']}): {passed}/{len(mine)} задач, "
                   f"{sum(r['seconds'] for r in mine):.0f} с, токены {sum(r['tokens_in'] for r in mine)}/"
                   f"{sum(r['tokens_out'] for r in mine)}")
    return "\n".join(out)


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m evals")
    p.add_argument("-b", "--backend", action="append", help="имя бэкенда; можно несколько раз")
    p.add_argument("--only", action="append", help="только эти задачи")
    p.add_argument("--repeat", type=int, default=1)
    args = p.parse_args(argv)
    for stream in (sys.stdout,):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    cfg = config.load()
    names = args.backend or [cfg.default]
    unknown = [n for n in names if n not in cfg.backends]
    if unknown:
        print(f"нет бэкенда {unknown}; есть: {', '.join(sorted(cfg.backends))}")
        return 2
    tasks = [t for t in TASKS if not args.only or t.name in args.only]
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    rows = []
    for name in names:
        for task in tasks:
            for _ in range(args.repeat):
                try:
                    row = run_task(cfg, name, task)
                except BackendError as e:
                    print(f"{name}: {e}")
                    return 1
                rows.append(row)
                with open(path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                print(f"[{'ok ' if row['ok'] else 'НЕТ'}] {name:<10} {row['task']:<12} {row['seconds']:>6} с  "
                      f"вызовов {row['model_calls']}  токены {row['tokens_in']}/{row['tokens_out']}", flush=True)
    print("\n" + summary(rows))
    print(f"результаты: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
