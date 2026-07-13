from __future__ import annotations

from typing import Optional

from .base import Matcher


def equals(text: str) -> Matcher:
    """A single line that is exactly ``text``, once stripped of its blanks."""

    def find(line: str) -> Optional[tuple[int, int]]:
        return (0, len(line)) if line.strip() == text else None

    return Matcher(f"a line equal to {text!r}", find)
