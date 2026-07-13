from __future__ import annotations

from typing import Optional

from .base import Matcher


def line_starting_with(prefix: str) -> Matcher:
    """A single line whose visible text begins with ``prefix``.

    Leading blanks are ignored; the span runs from the prefix to the last
    visible character, so as a bound this pins the whole entry.
    """

    def find(line: str) -> Optional[tuple[int, int]]:
        stripped = line.lstrip()
        if not stripped.startswith(prefix):
            return None
        start = len(line) - len(stripped)
        return (start, len(line.rstrip()))

    return Matcher(f"a line starting with {prefix!r}", find)
