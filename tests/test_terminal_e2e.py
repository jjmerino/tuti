"""tuti against a real terminal, driving a real TUI.

The unit tests take screens apart without ever opening one. These open one: a
tmux pane, a program drawing into it, keys going the other way. If tuti's promise
is that a clip is what the terminal actually drew, this is the only place it is
tested rather than asserted.

The program under test is ``tui/demo.py`` — tuti's own, so these tests need
nothing installed but tmux, touch nothing outside the pane, and are safe to run on
the machine you are sitting at.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tuti import ansi, contains, line_starting_with
from tuti.trace import Trace

#: The demo, relative to this suite — which is where the pane already stands.
#
# Relative, deliberately. Whatever is typed at the pane is ON the pane, so a clip
# that catches the command line catches the path with it — and goldens are the one
# thing here that gets committed. This demo happens to clear the screen, so its own
# goldens could not have carried a path either way; the habit is what matters, and
# it is cheap.
#
# (Traces and runs also keep every keystroke, but those live in ~/.tuti_testing and
# never leave the machine. Relative paths keep them readable, not secret.)
DEMO = "tui/demo.py"

pytestmark = [
    pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is not installed"),
    pytest.mark.skipif(shutil.which("python3") is None, reason="python3 is not on PATH"),
    # A failing clip here is a real screen a person should look at (`tuti web`),
    # not tmp-dir noise like the unit tests' runs.
    pytest.mark.real_runs,
]


@pytest.fixture
def demo(tut):
    """The demo TUI, drawn and waiting for a key."""
    # No cwd= here: tuti already runs tmux FROM this suite's directory (the `tut`
    # fixture anchors TUTI_CWD there), so the pane's shell starts in it. Passing an
    # absolute path would only put it back into the trace.
    tut.resize(60, 12).reset()
    tut.send_keys(f"python3 {DEMO}")
    tut.wait_until(contains("Delete 3 files?"))
    tut.wait_until_settled()
    return tut


def test_it_photographs_what_the_terminal_actually_drew(demo):
    demo.expect("dialog", bound=[contains("┌"), contains("┘")])


def test_the_clip_keeps_the_colour_the_tui_drew(demo):
    """A golden of a TUI records how it LOOKED, not merely what it said."""
    clip = demo.expect("dialog-coloured", bound=[contains("┌"), contains("┘")], color=True)

    assert "\x1b[" in clip.text, "the escapes are gone — the clip is not a rendering"
    assert ansi.strip(clip.text) == demo.clip(bound=[contains("┌"), contains("┘")]).text


def test_keys_move_the_selection(demo):
    """Press what a user would press, and photograph what they would see.

    No wait between the keypress and the assertion: `expect` keeps looking until the
    screen is the one that was approved. Naming a moment to wait for is what used to
    make these tests race.
    """
    demo.press("Right")

    demo.expect("dialog-no-selected", bound=[contains("┌"), contains("┘")], color=True)


def test_the_program_reacts_and_says_so(demo):
    """Drive it to the end: the choice the TUI reports is the one we made."""
    demo.press("Right")
    demo.press("Enter")

    demo.wait_until(contains("you chose: No"))

    assert contains("you chose: No") in demo.clip()
    assert contains("you chose: Yes") not in demo.clip()


def test_a_bound_pins_the_widget_and_drops_the_chrome(demo):
    """The shell prompt and the hint line are not the widget."""
    whole = demo.clip()
    assert contains("←/→ move") in whole, "the hint line is on the screen"

    widget = demo.clip(bound=[contains("┌"), contains("┘")])

    assert contains("←/→ move") not in widget, "but the bound cut it away"
    assert contains("Delete 3 files?") in widget
    assert widget.lines[0].startswith("┌")
    assert widget.lines[-1].endswith("┘")


def test_the_terminal_is_the_size_the_test_asked_for(tut):
    """Size is what a TUI lays itself out against, so tuti must actually pin it.

    Asked with `stty`, not `tput`: tput reads a terminfo database, which a slim
    image does not ship, so the test would be asserting that ncurses is installed.
    stty asks the tty itself and is in coreutils. A test for tuti should need what
    tuti needs, and nothing more.
    """
    tut.resize(100, 30).reset()
    tut.send_keys("stty size")          # prints "<rows> <cols>"
    tut.wait_until(contains("30 100"))


def test_attach_drives_a_pane_somebody_else_made(tmp_path):
    """`attach` looks at an existing pane; it never owns one.

    The "somebody else" here is a tmux server this test makes by hand — standing
    in for the user's own — so the test proves the two promises that matter:
    tuti can drive a pane it did not create, and letting go harms nothing.
    """
    import os
    import subprocess

    import tuti

    sock = f"tuti-attach-test-{os.getpid()}"
    tmux = f"tmux -f /dev/null -L {sock}"
    subprocess.run(f"{tmux} new-session -d -s theirs -x 50 -y 10 sh", shell=True, check=True)
    try:
        tut = tuti.attach("theirs:0.0", socket=sock, cwd=str(tmp_path))

        # Drive it: the marker only appears once the command has RUN (the typed
        # line shows the unexpanded %s, so this cannot match its own echo).
        tut.send_keys("printf 'attached-%s\\n' ok")
        tut.wait_until(contains("attached-ok"))
        assert tut.clip().size == (50, 10), "the clip reports THEIR size, not a default"

        # The pane is not ours to manage.
        with pytest.raises(tuti.NotOurPane):
            tut.resize(80, 24)
        with pytest.raises(tuti.NotOurPane):
            tut.reset()

        # Letting go closes nothing: their session survives our down().
        tut.down()
        alive = subprocess.run(f"{tmux} has-session -t theirs", shell=True)
        assert alive.returncode == 0, "down() on an attached pane must not touch it"

        # And attaching to nothing is an error, never a creation.
        with pytest.raises(tuti.ShellError):
            tuti.attach("no-such-session:0.0", socket=sock, cwd=str(tmp_path))
    finally:
        subprocess.run(f"{tmux} kill-server", shell=True)


def test_nothing_tuti_records_carries_a_developer_path(demo):
    """A path typed at the pane is on the pane — and a golden of the pane is committed.

    The guard is really about goldens: they are the only artefact here that leaves
    the machine. Traces and runs keep every keystroke too, but they live outside the
    project and are never committed, so a path in one is untidy rather than exposed.
    Keeping the command relative covers both, and costs nothing.
    """
    home = str(Path.home())

    assert home not in demo.clip().text, "the screen shows a developer path"

    trace = demo.trace.path
    if trace.exists():
        assert home not in trace.read_text(), "the trace kept a developer path"

    typed = [e for e in Trace.read(trace) if e.get("op") == "send_keys"]
    assert any("python3 tui/demo.py" == e["keys"] for e in typed), (
        "the demo should be launched by a path relative to the suite"
    )
