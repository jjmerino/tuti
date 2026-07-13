"""A clip — a rectangle of screen, and what it is compared against."""

from __future__ import annotations

import difflib
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional, Sequence

from . import ansi
from .matchers import Matchable, coerce
from .runs import MISMATCH, MISSING, Case, Run, golden_path, saving_runs

#: What a clip with no golden is called, everywhere a human sees it.
NO_REFERENCE = "no reference"


class ClipMismatch(AssertionError):
    """A clip did not match its golden — or had no golden to match against."""


class BoundNotFound(AssertionError):
    """A clip bound never appeared on the screen it was supposed to bound."""


@dataclass(frozen=True)
class Clip:
    """Screen content captured from the terminal under test.

    ``text`` is what was on screen. When the clip is coloured it still carries
    the SGR escapes, so a golden records not just what the TUI wrote but how it
    looked — which is the whole point of rendering the same TUI in a light and a
    dark terminal and comparing.

    Trailing blanks are dropped from every line and from the end of the clip: a
    terminal pads with them, and no test means to assert on padding.
    """

    text: str
    goldens_dir: Path
    color: bool = False
    #: The size of the terminal it was drawn in, in columns and rows.
    size: tuple[int, int] = (0, 0)
    #: Whether a failing compare records a case for review. ``None`` defers to
    #: ``TUTI_SAVE_RUNS``; the default is that nothing is written to disk.
    save_runs: Optional[bool] = None

    @property
    def lines(self) -> list[str]:
        return self.text.split("\n")

    @property
    def plain(self) -> str:
        """The clip with all styling removed — what a human reads off the screen."""
        return ansi.strip(self.text)

    @classmethod
    def of(
        cls,
        lines: Sequence[str],
        goldens_dir: Path,
        bound: Optional[Sequence[Matchable]] = None,
        color: bool = False,
        size: tuple[int, int] = (0, 0),
        save_runs: Optional[bool] = None,
    ) -> "Clip":
        """Cut a clip out of a pane, optionally bounded by two matchers.

        Bounds are matched against the screen's TEXT — a bound looks for a word,
        never for a colour — but the rectangle they cut keeps whatever styling
        was inside it.

        The first bound anchors the TOP-LEFT corner (where its match starts) and
        the second the BOTTOM-RIGHT (where its match ends), so a bordered widget
        can be pinned exactly and the chrome around it ignored.
        """
        text_lines = ansi.plain(lines)

        if not bound:
            return cls(_tidy(lines, color), goldens_dir, color, size, save_runs)

        if len(bound) != 2:
            raise ValueError(
                f"bound takes exactly two matchers (top-left, bottom-right), got {len(bound)}"
            )

        top_left, bottom_right = coerce(bound[0]), coerce(bound[1])

        start = top_left.first_in(text_lines)
        if start is None:
            raise BoundNotFound(_missing_bound("top-left", top_left, text_lines))

        end = bottom_right.last_in(text_lines[start.row :])
        if end is None:
            raise BoundNotFound(
                _missing_bound(
                    f"bottom-right (searched at or below the top-left bound, row {start.row})",
                    bottom_right,
                    text_lines,
                )
            )

        left, right = min(start.start, end.start), max(start.end, end.end)
        rows = lines[start.row : start.row + end.row + 1]
        cut = [ansi.slice_line(row, left, right) if color else ansi.strip(row)[left:right] for row in rows]
        return cls(_tidy(cut, color), goldens_dir, color, size, save_runs)

    def scrub(self, pattern: str, replacement: str = "…") -> "Clip":
        """Replace everything matching ``pattern`` — for what changes on every run.

        A screen that shows a generated id, a duration, or today's date is
        different every time it is drawn, and a golden of it would never match
        twice. Scrub those out and the clip is about what the program *renders*,
        not about the run that happened to produce it::

            tut.clip().scrub(r"[0-9a-f]{12}", "<id>").compare("boxes")

        Matching is against the text, so styling around a scrubbed span survives.
        """
        return replace(self, text=re.sub(pattern, replacement, self.text))

    # ---- goldens --------------------------------------------------------

    def matches(self, key: str) -> bool:
        """Does this screen equal the golden? Asks quietly — files nothing, raises nothing.

        `compare` is the assertion and has consequences (a case, a failure). A retry
        loop needs to ask the same question without them, or every attempt on the way
        to success would be recorded as a failure.
        """
        path = self.golden_path(key)
        return path.exists() and path.read_text().rstrip("\n") == self.text

    def compare(self, key: str) -> "Clip":
        """Assert this clip equals the stored golden at ``key``.

        This never writes a golden — not even a missing one. A screen with no
        golden has never been looked at by anybody, so it fails like any other
        mismatch, and both it and a real mismatch are recorded as a case in the
        current run for a human to approve::

            tuti review --approve     # or: tuti web

        That separation is the point: a suite that records its own expectations
        on failure passes forever, and stops meaning anything.
        """
        path = self.golden_path(key)
        golden = path.read_text().rstrip("\n") if path.exists() else None

        if golden == self.text:
            return self

        similarity = _similarity(golden or "", self.text)
        saved = self._record(
            Case(
                key=key,
                status=MISMATCH if golden is not None else MISSING,
                actual=self.text,
                golden=golden or "",
                color=self.color,
                cols=self.size[0],
                rows=self.size[1],
                test=os.environ.get("PYTEST_CURRENT_TEST", "").split(" ")[0],
                similarity=similarity,
            )
        )

        if golden is None:
            raise ClipMismatch(_missing_golden_report(key, path, self.text, self.color, saved))
        raise ClipMismatch(_mismatch_report(key, path, golden, self.text, self.color, similarity, saved))

    def _record(self, case: Case) -> bool:
        """File the case for review — if this session is saving runs at all.

        Saving is opt-in (``save_runs=True`` or ``TUTI_SAVE_RUNS``). By default a
        failing compare fails and writes nothing, the same way a test that never
        clips leaves no screens behind.
        """
        saving = self.save_runs if self.save_runs is not None else saving_runs()
        if not saving:
            return False
        run = Run.open_current(self.goldens_dir)
        run.record(case)
        return True

    def golden_path(self, key: str) -> Path:
        return golden_path(self.goldens_dir, key)

    def __contains__(self, needle: Matchable) -> bool:
        return coerce(needle).matches(ansi.plain(self.lines))

    def __str__(self) -> str:
        return self.text


def _tidy(lines: Sequence[str], color: bool) -> str:
    kept = [ansi.rstrip_line(line) if color else ansi.strip(line).rstrip() for line in lines]
    while kept and not ansi.strip(kept[-1]).strip():
        kept.pop()
    return "\n".join(kept)


def _similarity(golden: str, actual: str) -> float:
    a, b = ansi.strip(golden), ansi.strip(actual)
    return difflib.SequenceMatcher(None, a, b).ratio() * 100.0


def _next_step(saved: bool) -> str:
    """How a failing comparison tells you what to do next — honestly.

    Pointing at `tuti review` when no case was filed would send someone to an
    empty queue.
    """
    if saved:
        return "Review it with `tuti review` (or `tuti web`), and `tuti review --approve` to accept it."
    return (
        "Nothing was recorded for review (saving runs is off). "
        "Run with TUTI_SAVE_RUNS=1 (or tuti.start(save_runs=True)) to file this for `tuti web`."
    )


def _missing_golden_report(key: str, path: Path, actual: str, color: bool, saved: bool) -> str:
    return (
        f"clip {key!r}: {NO_REFERENCE} — nothing has ever been approved for this key\n"
        f"(expected a golden at {path})\n"
        f"\n=== actual ===\n{actual}\n{ansi.RESET if color else ''}"
        f"\n{_next_step(saved)}\n"
    )


def _mismatch_report(
    key: str, path: Path, golden: str, actual: str, color: bool, similarity: float, saved: bool
) -> str:
    """Both screens, and the diff.

    A coloured clip is printed with its escapes intact — in a terminal the two
    screens render exactly as the TUI rendered them, so you SEE the regression
    instead of reading about it. The diff underneath is stripped, so it stays
    readable.
    """
    g_plain, a_plain = ansi.strip(golden), ansi.strip(actual)
    styling = "  (the TEXT is identical — only the styling changed)" if g_plain == a_plain else ""

    diff = "\n".join(
        difflib.unified_diff(
            g_plain.split("\n"),
            a_plain.split("\n"),
            fromfile=f"golden: {path}",
            tofile="actual: what the terminal drew",
            lineterm="",
        )
    ) or "(no textual difference)"

    return (
        f"clip {key!r} does not match its golden — {similarity:.1f}% of the text matches{styling}\n"
        f"\n=== golden ({path}) ===\n{golden}\n{ansi.RESET if color else ''}"
        f"\n=== actual ===\n{actual}\n{ansi.RESET if color else ''}"
        f"\n=== diff (text only) ===\n{diff}\n"
        f"\n{_next_step(saved)}\n"
    )


def _missing_bound(which: str, matcher, lines: Sequence[str]) -> str:
    screen = "\n".join(lines).rstrip()
    return f"clip {which} bound never appeared: expected {matcher}\n\n=== screen ===\n{screen}\n"
