from __future__ import annotations

from .base import Matcher


def anything() -> Matcher:
    """Matches every line — as a bound, means "from the very top/to the very bottom"."""
    return Matcher("any line", lambda line: (0, len(line)))
