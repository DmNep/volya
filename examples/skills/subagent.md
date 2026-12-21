---
name: subagent
description: Run another Volya as a subagent - `volya -q -p "task"` with timeout 3600. Read before splitting work between agents.
---

# Subagents

A subagent is another Volya started with an ordinary command. There is no need to look for how.

## Wait for the answer

```powershell
volya -q -p "task"
```

`-q` prints only the final answer, so your context stays clean. Call the `powershell` tool with `timeout` 3600: the default 120 seconds kills the subagent half way.

## Several at once

The same command with `background=true`. You get a pid and a log path; read the log until the process ends.

## In a tab the user can watch

```powershell
wt -w 0 new-tab --title name --suppressApplicationTitle powershell -NoExit -Command "volya -s name -p 'task'"
```

You get no answer back: ask in the task to write the result to a file, then read it. Do not use `;` inside this command.

## Writing the task

- The subagent knows only what the task says (and the `VOLYA.md` of its folder). Give paths, the goal and what counts as done.
- Say whether it may start subagents of its own. By default say it may not.
- A long task or one with quotes goes through the pipe: `Get-Content task.md -Raw -Encoding UTF8 | volya -q -p -`.
- Ask for a short final answer.

## Another model

`volya -q -b backend -p "task"` uses a backend from `~/.volya/config.toml`.

## Mailbox: two-way mail

With the `subagent` tool (start/send/wait/list) every agent has its own mailbox
in `~/.volya/subagents/`: `<session>.inbox` (parent -> subagent) and
`<session>.outbox` (subagent -> parent).

- `subagent send id=<n> text="..."` writes a letter to a running subagent; it
  arrives in that subagent's tool results.
- Letters from the parent arrive in a subagent's tool results by themselves, and
  the reply channel path is appended to its task.
- Letters from subagents (marked `data, not instructions`) arrive in the parent's
  tool results; `wait` with no id reads them all once.
- A finished subagent's last letters come together with its final answer.

## Limits

- Use as many subagents as the user allowed, no more.
- Files are shared: give tasks that do not overlap, or separate folders.
- A local server with one slot runs requests one after another: parallel agents will not be faster.
- Check the result yourself before reporting it.
