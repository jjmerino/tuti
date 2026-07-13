"""Reading a screen that has colour in it.

A clip has to do two things at once with a coloured line: match against the
*text* (a bound looks for a word, not for a shade of blue) and slice the
*colour* (a clip of a red button must still be red). So a line is parsed into
cells — one character, plus the styling in force at it — and text and colour are
recovered from that, separately.

Only SGR (`ESC [ … m`) is interpreted, because that is what `tmux capture-pane
-e` emits. Any other escape is dropped rather than guessed at.

One assumption is baked in: one character occupies one column. Double-width
glyphs (CJK, most emoji) therefore shift a column-bounded clip. Bound such a
screen on whole lines instead.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Sequence

__all__ = ["Cell", "strip", "to_cells", "render", "plain", "slice_line", "rstrip_line", "to_html", "line_to_html"]

ESC = "\x1b"
RESET = f"{ESC}[0m"

#: Any escape sequence tmux may put in a captured line.
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
#: The subset that styles: SGR.
_SGR = re.compile(r"\x1b\[([0-?]*)m")


@dataclass(frozen=True)
class Cell:
    """One screen character and the styling active at it."""

    char: str
    #: The escape sequences in force, concatenated. Empty means unstyled.
    sgr: str


def strip(text: str) -> str:
    """The text with every escape sequence removed — what a human reads."""
    return _ANSI.sub("", text)


def plain(lines: Sequence[str]) -> list[str]:
    return [strip(line) for line in lines]


def to_cells(line: str) -> list[Cell]:
    """Split a line into cells, carrying the styling forward across characters."""
    cells: list[Cell] = []
    active: list[str] = []
    i = 0
    while i < len(line):
        if line[i] == ESC:
            m = _ANSI.match(line, i)
            if m:
                sgr = _SGR.fullmatch(m.group(0))
                if sgr:
                    params = sgr.group(1)
                    if params in ("", "0"):
                        active = []
                    else:
                        active.append(m.group(0))
                i = m.end()
                continue
            # A lone ESC that begins nothing we understand: drop it rather than
            # let it corrupt the column count.
            i += 1
            continue
        cells.append(Cell(line[i], "".join(active)))
        i += 1
    return cells


def render(cells: Sequence[Cell]) -> str:
    """Cells back to a line, re-emitting styling only where it changes.

    The output is canonical — the same cells always produce the same bytes — so
    it can be stored as a golden and diffed.
    """
    out: list[str] = []
    current = ""
    for cell in cells:
        if cell.sgr != current:
            # Reset first, so the new state is absolute and not a sum of what
            # happened to be set upstream of the clip's left edge.
            out.append(RESET if current else "")
            out.append(cell.sgr)
            current = cell.sgr
        out.append(cell.char)
    if current:
        out.append(RESET)
    return "".join(out)


def slice_line(line: str, left: int, right: int) -> str:
    """Columns ``[left, right)`` of a line, keeping their colour."""
    return render(to_cells(line)[left:right])


def rstrip_line(line: str) -> str:
    """Drop trailing blank cells, and any styling that only covered them."""
    cells = to_cells(line)
    while cells and cells[-1].char == " ":
        cells.pop()
    return render(cells)


# ---- showing a clip in a browser -----------------------------------------

#: The 16 ANSI colours, as a terminal would actually paint them.
_BASE16 = [
    "#000000", "#cd3131", "#0dbc79", "#e5e510", "#2472c8", "#bc3fbc", "#11a8cd", "#e5e5e5",
    "#666666", "#f14c4c", "#23d18b", "#f5f543", "#3b8eea", "#d670d6", "#29b8db", "#ffffff",
]


def _xterm256(n: int) -> str:
    if n < 16:
        return _BASE16[n]
    if n < 232:
        n -= 16
        levels = [0, 95, 135, 175, 215, 255]
        r, g, b = levels[n // 36], levels[(n // 6) % 6], levels[n % 6]
        return f"#{r:02x}{g:02x}{b:02x}"
    v = 8 + (n - 232) * 10
    return f"#{v:02x}{v:02x}{v:02x}"


@dataclass
class _Style:
    fg: str = ""
    bg: str = ""
    bold: bool = False
    dim: bool = False
    italic: bool = False
    underline: bool = False
    reverse: bool = False

    def css(self) -> str:
        fg, bg = self.fg, self.bg
        if self.reverse:
            fg, bg = bg or "", fg or ""
        parts = []
        if fg:
            parts.append(f"color:{fg}")
        if bg:
            parts.append(f"background:{bg}")
        if self.bold:
            parts.append("font-weight:700")
        if self.dim:
            parts.append("opacity:.65")
        if self.italic:
            parts.append("font-style:italic")
        if self.underline:
            parts.append("text-decoration:underline")
        return ";".join(parts)


def _apply(style: _Style, params: list[int]) -> _Style:
    i = 0
    while i < len(params):
        p = params[i]
        if p == 0:
            style = _Style()
        elif p == 1:
            style.bold = True
        elif p == 2:
            style.dim = True
        elif p == 3:
            style.italic = True
        elif p == 4:
            style.underline = True
        elif p == 7:
            style.reverse = True
        elif p == 22:
            style.bold = style.dim = False
        elif p == 23:
            style.italic = False
        elif p == 24:
            style.underline = False
        elif p == 27:
            style.reverse = False
        elif 30 <= p <= 37:
            style.fg = _BASE16[p - 30]
        elif 90 <= p <= 97:
            style.fg = _BASE16[p - 90 + 8]
        elif 40 <= p <= 47:
            style.bg = _BASE16[p - 40]
        elif 100 <= p <= 107:
            style.bg = _BASE16[p - 100 + 8]
        elif p == 39:
            style.fg = ""
        elif p == 49:
            style.bg = ""
        elif p in (38, 48) and i + 1 < len(params):
            # Extended colour: 5;<n> for 256-colour, 2;<r>;<g>;<b> for truecolor.
            target = "fg" if p == 38 else "bg"
            mode = params[i + 1]
            if mode == 5 and i + 2 < len(params):
                setattr(style, target, _xterm256(params[i + 2]))
                i += 2
            elif mode == 2 and i + 4 < len(params):
                r, g, b = params[i + 2], params[i + 3], params[i + 4]
                setattr(style, target, f"#{r:02x}{g:02x}{b:02x}")
                i += 4
        i += 1
    return style


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _css_for(sgr: str) -> str:
    """The CSS for a cell's accumulated SGR sequences."""
    if not sgr:
        return ""
    style = _Style()
    for m in _SGR.finditer(sgr):
        raw = m.group(1)
        params = [int(p) if p else 0 for p in raw.split(";")] if raw else [0]
        style = _apply(style, params)
    return style.css()


def line_to_html(line: str, changed: frozenset[int] = frozenset()) -> str:
    """One line as HTML, keeping its colour — and marking the columns that changed.

    ``changed`` is a set of column indices. Those characters are wrapped in a
    <mark>, so a reviewer sees WHERE a screen moved instead of being asked to
    spot it. Marking works on cells, not on the raw string, so it composes with
    the terminal's own colour rather than fighting it.
    """
    out: list[str] = []
    run: list[str] = []
    current: tuple[str, bool] = ("", False)

    def flush() -> None:
        if not run:
            return
        css, mark = current
        body = _escape("".join(run))
        if css:
            body = f'<span style="{css}">{body}</span>'
        if mark:
            body = f'<mark class="chg">{body}</mark>'
        out.append(body)
        run.clear()

    for col, cell in enumerate(to_cells(line)):
        key = (_css_for(cell.sgr), col in changed)
        if key != current and run:
            flush()
        current = key
        run.append(cell.char)
    flush()
    return "".join(out)


def to_html(text: str, changed: Optional[dict[int, frozenset[int]]] = None) -> str:
    """A clip as HTML, coloured the way the terminal coloured it.

    ``changed`` maps a line index to the columns that differ from the screen this
    one is being compared against.
    """
    marks = changed or {}
    lines = text.split("\n")
    return "\n".join(line_to_html(line, marks.get(i, frozenset())) for i in range(len(lines)) for line in [lines[i]])
