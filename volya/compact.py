"""Сжатие контекста: что сохранить при reset, как урезать историю и не пропустить испорченный текст.

Решает по-прежнему модель (резюме пишет она). Здесь только то, чтобы она не потеряла главное:
запрос пользователя и последние шаги дословно, а при переполнении - урезанная копия истории.
"""
from __future__ import annotations

import json
import re

COMPACT_PROMPT = ("Context is getting full. Call the `reset` tool now with a summary of everything worth keeping: "
                  "the task, decisions made, current state of the work, file paths, and what remains to do.")
OVERFLOW_PROMPT = ("The conversation no longer fits the context window, so this copy of it was cut down. "
                   "Do not run commands. " + COMPACT_PROMPT)

HEAD = "Summary of prior work:\n"
REQUEST = "\n\nThe user's request, verbatim:\n"
STEPS = "\n\nLatest steps, verbatim:\n"
NOTES = "\n\nUser notes written while you worked, verbatim:\n"
TAIL = "\n\nContinue the task."

# (предел символов на кусок текста, выбрасывать ли старые шаги) - от мягкого к жёсткому
LEVELS = ((4000, False), (1000, False), (600, True), (200, True))
KEEP_UNITS = 3

# U+FFFD или "?" между двумя нелатинскими буквами: так выглядят потерянные буквы (URL и тернарники не задевает)
_BROKEN = re.compile(r"\w*(?:�|(?<=[^\W\d_a-zA-Z])\?(?=[^\W\d_a-zA-Z]))[\w?�]*")

# счётчик и просьба сделать reset, приписанные к выводу: в новой истории они уже неправда
_NOTES = re.compile(r"\n\[context [^\n]*s\](?:\n\[volya: context is [^\n]*\])?\Z")


def cut(text, limit):
    """Начало и конец длинного текста."""
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n...[cut {len(text) - 2 * half} chars to save context]...\n{text[-half:]}"


def damaged(summary, history):
    """Испорченные слова резюме, которых не было в самой истории."""
    source = json.dumps(history, ensure_ascii=False)
    return sorted({w for w in _BROKEN.findall(summary) if w not in source})[:5]


def last_request(messages):
    """Последний настоящий запрос пользователя (в том числе перенесённый из прошлого reset)."""
    for m in reversed(messages):
        text = m.get("content")
        if m.get("role") != "user" or not isinstance(text, str) or text in (COMPACT_PROMPT, OVERFLOW_PROMPT):
            continue
        if not text.startswith(HEAD):
            return text
        _, mark, rest = text.partition(REQUEST)
        if mark:
            return rest.split(STEPS)[0].split(TAIL)[0]
    return ""


def _step(call, output, limit):
    command = (call.get("input") or {}).get("command")
    return f"$ {cut(str(command), limit)}\n{cut(_NOTES.sub('', output), limit)}"


def steps_of(reply_blocks, results, limit):
    """Вызовы (кроме reset) одного ответа модели вместе с их выводом."""
    outputs = {r["tool_use_id"]: r["content"] for r in results if r.get("type") == "tool_result"}
    return [_step(b, str(outputs.get(b["id"], "")), limit) for b in reply_blocks
            if b.get("type") == "tool_use" and b.get("name") != "reset"]


def last_step(messages, limit=1500):
    """Последний выполненный шаг из истории."""
    for i in range(len(messages) - 1, 0, -1):
        m, prev = messages[i], messages[i - 1]
        if m["role"] == "user" and isinstance(m["content"], list) and prev["role"] == "assistant":
            found = steps_of(prev["content"], m["content"], limit)
            if found:
                return found
    return []


def summary_message(summary, request, steps, notes=()):
    text = HEAD + summary
    if request:
        text += REQUEST + cut(request, 4000)
    if steps:
        text += STEPS + "\n\n".join(steps)
    if notes:                                   # заметки, написанные во время хода: после шагов, перед "продолжай"
        text += NOTES + "\n".join(notes)
    return {"role": "user", "content": text + TAIL}


def _units(messages):
    """Неделимые куски истории: вызов инструмента всегда вместе со своим результатом."""
    units = []
    for m in messages:
        prev = units[-1][-1] if units else None
        if prev and prev["role"] == "assistant" and m["role"] == "user" and isinstance(m["content"], list):
            units[-1].append(m)
        else:
            units.append([m])
    return units


def _cut_block(block, limit):
    if block.get("type") == "tool_use":
        args = {k: cut(v, limit) if isinstance(v, str) else v for k, v in (block.get("input") or {}).items()}
        return {**block, "input": args}
    if block.get("type") == "thinking":
        return {**block, "thinking": cut(block.get("thinking") or "", limit)}
    key = "content" if block.get("type") == "tool_result" else "text"
    return {**block, key: cut(block[key], limit)} if isinstance(block.get(key), str) else block


def _cut_message(m, limit):
    content = m["content"]
    new = cut(content, limit) if isinstance(content, str) else [_cut_block(b, limit) for b in content]
    return m if new == content else {**m, "content": new}


def shrink(messages, level):
    """Урезанная копия истории. Сама история не меняется."""
    limit, drop_old = level
    units = _units(messages)
    if drop_old and len(units) > KEEP_UNITS + 1:
        units = units[:1] + units[-KEEP_UNITS:]
    return [_cut_message(m, limit) for unit in units for m in unit]


def trim_old(messages, limit=1500):
    """Режет длинные выводы всех шагов, кроме двух последних. Нетронутые сообщения остаются теми же объектами."""
    units = _units(messages)
    out = []
    for i, unit in enumerate(units):
        for m in unit:
            old = i < len(units) - 2
            old_result = old and m["role"] == "user" and isinstance(m["content"], list)
            old_thinking = old and m["role"] == "assistant" and isinstance(m["content"], list) and \
                any(b.get("type") == "thinking" for b in m["content"])
            if old_thinking:
                out.append({**m, "content": [_cut_block(b, limit) for b in m["content"]]})
            else:
                out.append(_cut_message(m, limit) if old_result else m)
    return out
