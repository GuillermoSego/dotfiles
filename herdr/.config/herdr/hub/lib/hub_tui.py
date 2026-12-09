"""herdr-hub: minimal ANSI TUI helpers (no curses, no deps). Cyberdream palette."""
import os
import re
import select
import sys
import termios
import time
import tty
import unicodedata

PALETTE = {
    "fg": (255, 255, 255), "grey": (123, 132, 150), "blue": (94, 161, 255),
    "green": (94, 255, 108), "cyan": (94, 241, 255), "red": (255, 110, 94),
    "yellow": (241, 255, 94), "magenta": (189, 94, 255), "orange": (255, 189, 94),
    "bg_sel": (30, 33, 36),
}
STATUS_COLOR = {"working": "yellow", "blocked": "red", "done": "green", "idle": "grey",
                "unknown": "grey", "gone": "grey"}
STATUS_ICON = {"working": "●", "blocked": "▲", "done": "✔", "idle": "○", "unknown": "?", "gone": "·"}
RESET, BOLD, DIM = "\x1b[0m", "\x1b[1m", "\x1b[2m"
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def c(name, text, bold=False, dim=False):
    r, g, b = PALETTE[name]
    return "%s%s\x1b[38;2;%d;%d;%dm%s%s" % (BOLD if bold else "", DIM if dim else "", r, g, b, text, RESET)


def width(s):
    s = _ANSI.sub("", s)
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)


def fit(s, n):
    """Truncate a (possibly colored) string to n visible columns, then pad."""
    if n <= 0:
        return ""
    total = width(s)
    if total <= n:
        return s + RESET + " " * (n - total)
    out, w, i = [], 0, 0
    while i < len(s):
        m = _ANSI.match(s, i)
        if m:
            out.append(m.group())
            i = m.end()
            continue
        cw = 2 if unicodedata.east_asian_width(s[i]) in "WF" else 1
        if w + cw > n - 1:
            break
        out.append(s[i])
        w += cw
        i += 1
    return "".join(out) + "…" + RESET + " " * (n - 1 - w)


def ago(ts):
    if not ts:
        return ""
    d = max(0, time.time() - ts)
    if d < 60:
        return "%ds" % d
    if d < 3600:
        return "%dm" % (d // 60)
    if d < 86400:
        return "%dh" % (d // 3600)
    return "%dd" % (d // 86400)


class Screen:
    """Alternate screen + cbreak input; render() redraws without flicker."""

    def __init__(self):
        self.fd = sys.stdin.fileno()
        self.saved = None

    def __enter__(self):
        if os.isatty(self.fd):
            self.saved = termios.tcgetattr(self.fd)
            tty.setcbreak(self.fd)
        sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[H\x1b[2J")
        sys.stdout.flush()
        return self

    def __exit__(self, *exc):
        sys.stdout.write("\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()
        if self.saved:
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self.saved)

    @staticmethod
    def size():
        try:
            sz = os.get_terminal_size()
            return sz.columns, sz.lines
        except OSError:
            return 100, 30

    def render(self, lines):
        cols, rows = self.size()
        buf = ["\x1b[H"]
        for i in range(rows):
            line = lines[i] if i < len(lines) else ""
            buf.append(fit(line, cols))
            if i < rows - 1:
                buf.append("\r\n")
        sys.stdout.write("".join(buf))
        sys.stdout.flush()

    def key(self, timeout):
        if not os.isatty(self.fd):
            time.sleep(timeout)
            return None
        r, _, _ = select.select([self.fd], [], [], timeout)
        if r:
            ch = os.read(self.fd, 8).decode("utf-8", "ignore")
            return ch[:1] if not ch.startswith("\x1b[") else ch
        return None
