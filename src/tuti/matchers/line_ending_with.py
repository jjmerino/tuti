from __future__ import annotations

from typing import Optional

from .base import Matcher


def line_ending_with(suffix: str) -> Matcher:
    """A single line whose visible text ends with ``suffix``."""

    def find(line: str) -> Optional[tuple[int, int]]:
        stripped = line.rstrip()
        if not stripped.endswith(suffix):
            return None
        return (len(line) - len(line.lstrip()), len(stripped))

    return Matcher(f"a line ending with {suffix!r}", find)
