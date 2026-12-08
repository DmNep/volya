---
name: subagent
description: Run another Volya as a subagent - `volya -p "task"` with timeout 3600. Read before splitting work between agents.
---

# Subagents

A subagent is another Volya started with an ordinary command. There is no need to look for how.

## Wait for the answer

```powershell
volya -p "task"
```

Call the `powershell` tool with `timeout` 3600: the default 120 seconds kills the subagent half way.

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
- Keep quotes out of the task text. A long task goes into a file: `volya -p "Read task.md and do what it says"`.
- Ask for a short final answer. Its thinking and commands are printed too and take your context.

## Another model

`volya -b backend -p "task"` uses a backend from `~/.volya/config.toml`.

## Limits

- Use as many subagents as the user allowed, no more.
- Files are shared: give tasks that do not overlap, or separate folders.
- A local server with one slot runs requests one after another: parallel agents will not be faster.
- Check the result yourself before reporting it.
