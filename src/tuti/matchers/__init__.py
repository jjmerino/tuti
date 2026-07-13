"""Matchers — the things tuti looks for on a screen, in English.

Every matcher searches ONE line at a time and reports the span it matched, so
it works both as a predicate ("has this appeared yet?") and as a coordinate
("where is the corner of the box?"). Nothing matches across lines — see
``base.py`` for why, and for how to write a matcher of your own (one file per
matcher, in this package).

A bare ``str`` is accepted anywhere a Matcher is, and means ``contains(s)``.
"""

from __future__ import annotations

from .base import Matchable, Matcher, Span, coerce
from .contains import contains
from .equals import equals
from .regex import regex
from .line_starting_with import line_starting_with
from .line_ending_with import line_ending_with
from .anything import anything
from .all_on_one_line import all_on_one_line
from .any_of import any_of

__all__ = [
    "Matcher",
    "Matchable",
    "Span",
    "coerce",
    "contains",
    "equals",
    "regex",
    "line_starting_with",
    "line_ending_with",
    "anything",
    "all_on_one_line",
    "any_of",
]
