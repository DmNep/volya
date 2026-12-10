"""Крошечный эмулятор терминала: проверяет, что ANSI-вывод редактора даёт нужную картинку и положение курсора."""
import re

from volya.lineedit import cell_width

CSI = re.compile(r"\x1b\[(\d*)([ABCDGJK])")
SGR = re.compile(r"\x1b\[[0-9;]*m")


class Term:
    def __init__(self, cols):
        self.cols, self.rows = cols, {}
        self.r = self.c = 0
        self.pending = False

    def _put(self, ch):
        if self.pending:
            self.r, self.c, self.pending = self.r + 1, 0, False
        self.rows.setdefault(self.r, {})[self.c] = ch
        w = cell_width(ch)
        if w == 2:
            self.rows[self.r][self.c + 1] = ""
        self.c += w
        if self.c >= self.cols:
            self.c, self.pending = self.cols - 1, True

    def feed(self, s):
        i = 0
        while i < len(s):
            color = SGR.match(s, i)
            if color:
                i = color.end()
                continue
            m = CSI.match(s, i)
            if m:
                n = int(m.group(1)) if m.group(1) else 1
                f = m.group(2)
                self.pending = False
                if f == "A":
                    self.r -= n
                elif f == "B":
                    self.r += n
                elif f == "C":
                    self.c += n
                elif f == "G":
                    self.c = n - 1
                elif f == "J":
                    for r in [r for r in self.rows if r > self.r]:
                        del self.rows[r]
                    row = self.rows.get(self.r, {})
                    for c in [c for c in row if c >= self.c]:
                        del row[c]
                i = m.end()
                continue
            ch = s[i]
            if ch == "\r":
                self.c, self.pending = 0, False
            elif ch == "\n":
                self.r += 1
                self.pending = False
            else:
                self._put(ch)
            i += 1

    def lines(self):
        out = []
        for r in range(max(self.rows, default=-1) + 1):
            row = self.rows.get(r, {})
            out.append("".join(row.get(c, " ") for c in range(max(row, default=-1) + 1)).rstrip())
        return out
