from __future__ import annotations

from typing import Optional

from .base import Matchable, Matcher, coerce


def all_on_one_line(*ms: Matchable) -> Matcher:
    """ONE line that satisfies every matcher — the name is the warning.

    This does not mean "all of these appear somewhere on the screen". A dialog
    with Yes on one line and No on the next does NOT match
    ``all_on_one_line("Yes", "No")``; only a line carrying both does. For
    "each appears somewhere", wait for each one separately.

    The span covers all the hits, which is what makes it useful as a bound:
    ``all_on_one_line("│", "Total")`` pins the row where both sit.
    """
    parts = [coerce(m) for m in ms]

    def find(line: str) -> Optional[tuple[int, int]]:
        hits = [p.find_in_line(line) for p in parts]
        if any(h is None for h in hits):
            return None
        return (min(h[0] for h in hits), max(h[1] for h in hits))

    return Matcher("one line with " + " and ".join(str(p) for p in parts), find)
