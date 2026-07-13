from __future__ import annotations

from typing import Optional

from .base import Matcher


def contains(text: str) -> Matcher:
    """A single line with ``text`` somewhere in it. What a bare ``str`` means."""

    def find(line: str) -> Optional[tuple[int, int]]:
        i = line.find(text)
        return None if i < 0 else (i, i + len(text))

    return Matcher(f"a line containing {text!r}", find)
