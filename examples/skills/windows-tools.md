---
name: windows-tools
description: Windows tools for precise work - editing files (non-ASCII, quotes, JSON, CSV), search, git, processes, COM. Read before editing files.
---

# Precise work on Windows

The shell is Windows PowerShell 5.1.

## Edit files with Python

Encodings and quoting in PowerShell 5.1 easily damage a file. Edit like this:

```powershell
$OutputEncoding = New-Object Text.UTF8Encoding $false
@'
from pathlib import Path
p = Path("file.py")
s = p.read_text(encoding="utf-8")
old, new = 'before', 'after'
assert s.count(old) == 1, s.count(old)
p.write_text(s.replace(old, new), encoding="utf-8", newline="")
'@ | python -X utf8 -
```

- Nothing needs escaping inside `@'...'@`; the closing `'@` goes at the start of a line.
- The `assert` stops you from silently replacing nothing or too much.
- If the file has a BOM, read and write `utf-8-sig`. `read_text` turns CRLF into LF; to keep CRLF use `read_bytes().decode()` and `write_bytes()`.

## Reading and writing from PowerShell

- Read: `Get-Content -Encoding UTF8 file` (without `-Encoding` non-ASCII text breaks).
- `Set-Content -Encoding utf8` adds a BOM and `>` writes UTF-16. Without a BOM:
  `[IO.File]::WriteAllText("$PWD\file", $text, (New-Object Text.UTF8Encoding $false))`
- Give .NET methods a full path (`$PWD\...`): after `Set-Location` their current folder differs from PowerShell's.

## Search

- In a git repository: `git grep -n --untracked -I "what"` (fast, skips `.gitignore`).
- If `rg` is installed: `rg -n "what"`.
- Otherwise: `Get-ChildItem -Recurse -File | Select-String -Pattern "what" -Encoding UTF8`.

## Blank rows instead of output

Two selections with different columns in one command (`... | Select-Object Mode, Name; ... | Select-Object FullName, Length`) are drawn in the table of the first one: the second looks empty although the files are there. Run them as separate commands or add `| Format-Table -AutoSize` to each. Blank rows under a table do not mean the folder is empty.

## Check after editing

`git diff` shows what really changed. Then run the test or the file itself.

## System

- Processes and ports: `Get-Process`, `Get-NetTCPConnection -LocalPort 8080`.
- Hardware and services: `Get-CimInstance`, `Get-Service`; events: `Get-WinEvent -MaxEvents 20 -LogName System`.
- JSON: `Get-Content -Raw -Encoding UTF8 x.json | ConvertFrom-Json`; to edit a file prefer Python.
- Excel, Word and other COM applications: `New-Object -ComObject`; call `Quit()` when done.
- Long processes and servers: the `background=true` parameter of the `powershell` tool.
