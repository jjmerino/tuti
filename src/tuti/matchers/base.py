"""What every matcher is: a search over ONE line of screen.

The line is the unit, deliberately. A matcher doubles as a coordinate — "where
is the corner of the box?" — and a coordinate is a row and a column span, which
only means something within a line. Nothing here matches across lines; a
matcher that needs two lines to say yes is a different tool, and does not exist
in tuti yet.

Writing a new matcher is one file in this package::

    # src/tuti/matchers/shouting.py
    from .base import Matcher

    def shouting() -> Matcher:
        \"\"\"A line in all capitals.\"\"\"
        def find(line):
            s = line.strip()
            if s and s == s.upper() and s != s.lower():
                start = line.find(s)
                return (start, start + len(s))
            return None

        return Matcher("a line in all capitals", find)

Three rules: ``find`` returns the matched ``(start, end)`` columns or ``None``
(the span is what makes the matcher usable as a clip bound); the description
reads as English, because it is what a failing wait prints; and the file is
named after the matcher, one per file, exported from ``__init__``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, Optional, Union


@dataclass(frozen=True)
class Span:
    """Where a matcher hit, within one line: ``[start, end)`` in columns."""

    row: int
    start: int
    end: int


class Matcher:
    """Searches a single line. ``find`` returns the matched span, or None."""

    def __init__(self, description: str, find_in_line: Callable[[str], Optional[tuple[int, int]]]):
        self._description = description
        self._find_in_line = find_in_line

    def find_in_line(self, line: str) -> Optional[tuple[int, int]]:
        return self._find_in_line(line)

    def first_in(self, lines: Iterable[str]) -> Optional[Span]:
        """The topmost line this matches, and where in it."""
        for row, line in enumerate(lines):
            hit = self._find_in_line(line)
            if hit is not None:
                return Span(row, hit[0], hit[1])
        return None

    def last_in(self, lines: Iterable[str]) -> Optional[Span]:
        """The bottommost line this matches, and where in it."""
        found = None
        for row, line in enumerate(lines):
            hit = self._find_in_line(line)
            if hit is not None:
                found = Span(row, hit[0], hit[1])
        return found

    def matches(self, lines: Iterable[str]) -> bool:
        return self.first_in(lines) is not None

    def __str__(self) -> str:
        return self._description

    def __repr__(self) -> str:
        return f"<Matcher {self._description}>"


#: Anything a caller may pass where a Matcher is expected.
Matchable = Union[Matcher, str]


def coerce(m: Matchable) -> Matcher:
    """A bare string means ``contains(...)``; a Matcher passes through."""
    from .contains import contains

    if isinstance(m, Matcher):
        return m
    if isinstance(m, str):
        return contains(m)
    raise TypeError(f"not a matcher or string: {m!r}")
