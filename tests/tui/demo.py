"""A tiny TUI, so tuti has something of its own to drive.

Everything tuti claims to do needs a real terminal to be proven against: colour
that survives a clip, a bordered widget a bound can pin, keys that a program
actually reacts to. This is that program. It is deliberately small, has no
dependencies, and does nothing but draw and read keys — so tuti's own tests need
no container, no network, and nothing installed.

    python3 demo.py

Left/right (or h/l) move the selection; enter confirms.
"""

from __future__ import annotations

import sys
import termios
import tty

RESET = "\x1b[0m"
BOLD = "\x1b[1m"
DIM = "\x1b[2m"
RED = "\x1b[31m"
GREEN = "\x1b[32m"
BLUE = "\x1b[38;5;39m"
INVERT = "\x1b[7m"

WIDTH = 44


def draw(selected: int) -> None:
    def option(label: str, index: int, colour: str) -> str:
        if index == selected:
            return f"{INVERT}{colour}{BOLD} {label} {RESET}"
        return f"{DIM} {label} {RESET}"

    # The width a row OCCUPIES, not the length of the string that draws it: the
    # escapes are zero columns wide, and padding computed from len() puts the
    # border in the wrong place.
    shown = 3 + len(" Yes ") + 3 + len(" No ")

    body = [
        f"{BLUE}┌{'─' * WIDTH}┐{RESET}",
        f"{BLUE}│{RESET} {BOLD}Delete 3 files?{RESET}{' ' * (WIDTH - 16)}{BLUE}│{RESET}",
        f"{BLUE}│{RESET}{' ' * WIDTH}{BLUE}│{RESET}",
        f"{BLUE}│{RESET}   {option('Yes', 0, RED)}   {option('No', 1, GREEN)}"
        f"{' ' * (WIDTH - shown)}{BLUE}│{RESET}",
        f"{BLUE}└{'─' * WIDTH}┘{RESET}",
        f"{DIM}←/→ move · enter confirm{RESET}",
    ]
    # Redraw in place: home the cursor and repaint, rather than scrolling the
    # pane. A clip is a screen, and a screen that scrolls is a different screen.
    #
    # CRLF, not LF: raw mode turns off the terminal's newline translation, so a
    # bare \n drops a line without returning to column 0 and the box comes out
    # drawn diagonally down the screen.
    sys.stdout.write("\x1b[H\x1b[2J" + "\r\n".join(body) + "\r\n")
    sys.stdout.flush()


def main() -> int:
    selected = 0
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        draw(selected)
        while True:
            key = sys.stdin.read(1)
            if key == "\x1b":  # an arrow key arrives as ESC [ C/D
                if sys.stdin.read(1) == "[":
                    arrow = sys.stdin.read(1)
                    if arrow == "C":
                        selected = 1
                    elif arrow == "D":
                        selected = 0
            elif key in ("l", "\t"):
                selected = 1
            elif key == "h":
                selected = 0
            elif key in ("\r", "\n"):
                break
            elif key in ("q", "\x03"):
                return 1
            draw(selected)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)

    answer = "Yes" if selected == 0 else "No"
    print(f"\r\nyou chose: {answer}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
