"""The parts of tuti that need no box: matching, bounding, and the golden lifecycle."""

from __future__ import annotations

from pathlib import Path

import pytest

import tuti
from tuti import ansi, contains, line_starting_with, regex
from tuti.clip import Clip, ClipMismatch, BoundNotFound
from tuti.runs import Run

SCREEN = [
    "$ files --list",
    "  ┌── Files ─────────┐  ",
    "  │ notes.txt        │  ",
    "  │ report.pdf       │  ",
    "  └──────────────────┘  ",
    "$ ",
    "",
]


def test_whole_pane_drops_padding(tmp_path):
    clip = Clip.of(SCREEN, tmp_path)
    assert clip.lines[0] == "$ files --list"
    assert clip.lines[-1] == "$"  # trailing blank line and blank columns are gone


def test_bounds_cut_a_rectangle(tmp_path):
    """Anchor the corners, and the widget comes out without the chrome around it."""
    clip = Clip.of(SCREEN, tmp_path, bound=[contains("┌"), contains("┘")])
    assert clip.text == "\n".join(
        [
            "┌── Files ─────────┐",
            "│ notes.txt        │",
            "│ report.pdf       │",
            "└──────────────────┘",
        ]
    )


def test_the_bottom_right_bound_decides_the_right_edge(tmp_path):
    """A bound that stops short of the corner cuts short — that is how a sub-region is pinned."""
    clip = Clip.of(SCREEN, tmp_path, bound=[contains("┌"), contains("└────")])
    assert clip.lines[0] == "┌── F"


def test_a_bound_that_never_appears_says_so(tmp_path):
    with pytest.raises(BoundNotFound, match="a line containing 'Folders'"):
        Clip.of(SCREEN, tmp_path, bound=[contains("Folders"), contains("└")])


def test_bounds_match_text_but_the_cut_keeps_colour(tmp_path):
    screen = ["  \x1b[31m┌─ Err ─┐\x1b[0m  ", "  \x1b[31m└───────┘\x1b[0m  "]
    clip = Clip.of(screen, tmp_path, bound=[contains("┌"), contains("┘")], color=True)
    assert "\x1b[31m" in clip.text
    assert ansi.strip(clip.text) == "┌─ Err ─┐\n└───────┘"


def test_by_default_a_failing_compare_writes_nothing(tmp_path, monkeypatch):
    """Saving runs is opt-in. Off — the default — a compare fails with a diff
    and leaves no file behind, like a test that never clips leaves no screens."""
    monkeypatch.delenv("TUTI_SAVE_RUNS", raising=False)
    runs_home = tmp_path / "runs-home"
    monkeypatch.setenv("TUTI_RUNS", str(runs_home))

    with pytest.raises(ClipMismatch, match="Nothing was recorded"):
        Clip.of(SCREEN, tmp_path / "goldens").compare("home")

    assert not runs_home.exists(), "saving is off, yet a run was written"


def test_save_runs_on_the_clip_beats_the_environment(tmp_path, monkeypatch):
    monkeypatch.delenv("TUTI_SAVE_RUNS", raising=False)
    monkeypatch.setenv("TUTI_RUNS", str(tmp_path / "runs-home"))

    with pytest.raises(ClipMismatch, match="tuti review"):
        Clip.of(SCREEN, tmp_path / "goldens", save_runs=True).compare("home")

    assert [c.key for c in Run.open_current(tmp_path / "goldens").cases] == ["home"]


def test_matchers_read_as_english():
    assert str(contains("x")) == "a line containing 'x'"
    assert str(line_starting_with("$")) == "a line starting with '$'"
    assert str(regex(r"\d+")) == "a line matching /\\d+/"
    assert contains("report").matches(SCREEN)
    assert not contains("nope").matches(SCREEN)


# ---- the golden lifecycle -------------------------------------------------


def test_no_reference_fails_and_writes_no_golden(tmp_path):
    clip = Clip.of(SCREEN, tmp_path)

    with pytest.raises(ClipMismatch, match=tuti.NO_REFERENCE):
        clip.compare("home")

    assert not (tmp_path / "home.txt").exists(), "a comparison must never write a golden"
    run = Run.open_current(tmp_path)
    assert [c.key for c in run.cases] == ["home"]
    assert run.cases[0].is_new


def test_approving_is_what_writes_the_golden(tmp_path):
    clip = Clip.of(SCREEN, tmp_path)
    with pytest.raises(ClipMismatch):
        clip.compare("home")

    approved = Run.open_current(tmp_path).approve()

    assert approved == ["home"]
    assert (tmp_path / "home.txt").read_text().rstrip("\n") == clip.text
    clip.compare("home")  # now it passes, because a person said so


def test_a_changed_screen_fails_against_its_golden(tmp_path):
    with pytest.raises(ClipMismatch):
        Clip.of(SCREEN, tmp_path).compare("home")
    Run.open_current(tmp_path).approve()

    changed = [line.replace("report.pdf", "report.docx") for line in SCREEN]
    with pytest.raises(ClipMismatch, match="does not match its golden"):
        Clip.of(changed, tmp_path).compare("home")

    run = Run.open_current(tmp_path)
    assert run.cases[0].status == "mismatch"
    assert 80 < run.cases[0].similarity < 100


def test_dismissing_keeps_the_old_golden_and_keeps_the_evidence(tmp_path):
    """Rejecting a screen leaves the golden standing — and leaves the screen on disk.

    A rejected rendering is the picture of a bug. Deleting it the moment someone
    says "that's wrong" throws away the only record of what was wrong.
    """
    with pytest.raises(ClipMismatch):
        Clip.of(SCREEN, tmp_path).compare("home")
    Run.open_current(tmp_path).approve()
    before = (tmp_path / "home.txt").read_text()

    changed = [line.replace("notes.txt", "WRONG") for line in SCREEN]
    with pytest.raises(ClipMismatch):
        Clip.of(changed, tmp_path).compare("home")
    Run.open_current(tmp_path).dismiss()

    run = Run.open_current(tmp_path)
    assert (tmp_path / "home.txt").read_text() == before, "the golden must stand"
    assert not run.pending, "a dismissed case stops asking"
    assert [c.key for c in run.cases] == ["home"], "but the run keeps it"
    assert "WRONG" in run.cases[0].actual, "including the screen that was rejected"


def test_an_approved_case_stays_in_its_run(tmp_path):
    """A run is a record. Approving rules on a case; it does not erase it."""
    with pytest.raises(ClipMismatch):
        Clip.of(SCREEN, tmp_path).compare("home")

    Run.open_current(tmp_path).approve()

    run = Run.open_current(tmp_path)
    assert [c.key for c in run.cases] == ["home"]
    assert run.cases[0].approved
    assert not run.pending


def test_styling_alone_is_a_regression(tmp_path):
    """A TUI that silently loses its colour has broken, and the text will not say so."""
    coloured = ["\x1b[32mOK\x1b[0m done"]
    with pytest.raises(ClipMismatch):
        Clip.of(coloured, tmp_path, color=True).compare("status")
    Run.open_current(tmp_path).approve()

    drained = ["OK done"]
    with pytest.raises(ClipMismatch, match="only the styling changed"):
        Clip.of(drained, tmp_path, color=True).compare("status")


# ---- driving a terminal, wherever the test happens to be running ----


def test_the_status_bar_is_off_before_the_window_is_sized():
    """While tmux's status bar is up it eats a row, so a resize to 24 with the
    bar still showing leaves the pane at 23 — and every clip one row short.
    The bar must be gone before the geometry is pinned.
    """
    from tuti.session import Tut
    from tuti.shell import Result

    issued = []

    class RecordingShell:
        def run(self, command, *, timeout=120.0, check=False):
            issued.append(command)
            return Result(command, 0, "", "")

    tut = Tut(RecordingShell(), cwd=Path("."), goldens=Path("."))
    tut._open_terminal()

    setup = "\n".join(issued)
    assert setup.index("status off") < setup.index("resize-window")
    assert "window-size manual" in setup, "without it, an attached client's size wins"
    assert "-f /dev/null" in setup, (
        "without it, the developer's ~/.tmux.conf configures the terminal under test"
    )
