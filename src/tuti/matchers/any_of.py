from __future__ import annotations

from typing import Optional

from .base import Matchable, Matcher, coerce


def any_of(*ms: Matchable) -> Matcher:
    """A single line that satisfies at least one of the matchers."""
    parts = [coerce(m) for m in ms]

    def find(line: str) -> Optional[tuple[int, int]]:
        for p in parts:
            hit = p.find_in_line(line)
            if hit is not None:
                return hit
        return None

    return Matcher(" or ".join(str(p) for p in parts), find)
