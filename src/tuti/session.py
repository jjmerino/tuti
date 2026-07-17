"""The terminal under test: a tmux pane, and the handle on it."""

from __future__ import annotations

import itertools
import os
import shlex
import time
from pathlib import Path
from typing import Optional, Sequence

from . import ansi
from .clip import Clip
from .matchers import Matchable, coerce
from .shell import Result, Shell, ShellError
from .trace import NullTrace, Trace

#: The tmux session tuti drives. A test gets one terminal.
SESSION = "tuti"
PANE = f"{SESSION}:0.0"

#: Hands out a fresh tmux socket per terminal, within this process.
_sockets = itertools.count()

#: The size a terminal has when nobody says otherwise: the classic 80x24.
DEFAULT_SIZE = (80, 24)


class NeverAppeared(AssertionError):
    """A ``wait_until`` timed out. Prints what was expected and what was on screen."""


class NeverSettled(AssertionError):
    """A ``wait_until_settled`` timed out — the screen never stopped changing.

    It used to return as though it had succeeded, so the test clipped a moving
    screen and failed three lines later on a mismatch nobody could explain. A wait
    that gives up must say so.
    """


class Tut:
    """A Terminal Under Test.

    One tmux pane, running wherever the test itself is running. Everything a
    test does — typing, waiting, clipping — happens against that pane.

    The terminal is whatever you say it is, in your code: ``size`` pins the
    geometry, ``env`` is what programs in the pane see (``TERM``, ``NO_COLOR``,
    ``COLORFGBG`` — whatever your TUI reads). tuti decides none of it for you.

    tuti does not isolate it. Whatever sandboxed the test sandboxes the terminal,
    because they are the same process tree: a CI container, a `docker run`, or
    nothing at all. If the program under test lives elsewhere, you reach it the
    way you would by hand — ``tut.send_keys("docker exec box my-tui")``.

    Get one from :func:`tuti.start`::

        with tuti.start(env={"COLORFGBG": "0;15"}) as tut:
            tut.send_keys("my-tui")
            tut.wait_until("Ready")
            tut.clip(color=True).compare("light/home")
    """

    def __init__(
        self,
        sh: Shell,
        *,
        cwd: Path,
        goldens: Path,
        size: tuple[int, int] = DEFAULT_SIZE,
        env: Optional[dict[str, str]] = None,
        color: bool = False,
        shell: str = "sh",
        trace: Optional[Trace] = None,
        save_runs: bool = False,
    ):
        self.sh = sh
        self.cwd = Path(cwd)
        self.goldens = Path(goldens)
        self.env = dict(env or {})
        self.color = color
        self.trace = trace or NullTrace()
        self.save_runs = save_runs
        self._shell = shell
        self._size = size
        #: Which pane the driving commands aim at. Tut owns its own; Attached
        #: points this at somebody else's.
        self._pane = PANE
        self._started = False
        # A PRIVATE tmux server, not the user's.
        #
        # tuti used to run `tmux new-session -s tuti` on the default socket, which
        # meant: two tests in parallel typed into one pane, two projects collided,
        # and `down()` would kill a developer's own session if they happened to have
        # one called "tuti". It also inherited the size of whatever client was
        # attached to that server — the bug that made every clip come out 191x51.
        #
        # Its own socket makes the terminal genuinely tuti's: nothing else can be in
        # it, nothing of the user's can be harmed by it, and `pytest -n` works.
        self._socket = f"tuti-{os.getpid()}-{next(_sockets)}"
        # The last screen proved stable by wait_until_settled. Nothing has been
        # typed since, so a clip may reuse it instead of paying another round trip.
        self._settled: Optional[list[str]] = None
        self._last_frame: Optional[str] = None

    # ---- lifecycle -------------------------------------------------------

    @property
    def _tmux(self) -> str:
        """`tmux`, aimed at this terminal's own server rather than the user's.

        `-f /dev/null` because a private SOCKET is not a private CONFIG: a new
        server still reads the developer's ~/.tmux.conf, and one line in it —
        a `pane-border-status top` — silently costs every pane a row, so a
        30-row terminal hands the TUI 29 and every clip is laid out one short.
        The terminal a test drives must be the same terminal on every machine.
        """
        return f"tmux -f /dev/null -L {shlex.quote(self._socket)}"

    def _open_terminal(self) -> None:
        """Start the tmux session, dressed as the terminal this test is about.

        The whole setup goes in as one shell command rather than six. Each one is
        a process start, and tmux itself does no work worth speaking of — so the
        cost of driving a terminal is the number of times you reach for it, not
        what you ask when you get there.
        """
        if self._started:
            return

        w, h = self._size
        # TERM must exist for a TUI to render at all; everything else about the
        # terminal is the user's to declare, verbatim, through `env`.
        pane_env = {"TERM": "xterm-256color", **self.env}
        env = " ".join(f"-e {shlex.quote(f'{k}={v}')}" for k, v in pane_env.items())
        setup = (
            "command -v tmux >/dev/null || { echo no-tmux >&2; exit 66; }; "
            f"{self._tmux} new-session -d -s {SESSION} -x {w} -y {h} {env} {shlex.quote(self._shell)} && "
            # `manual` first, then resize. Both are needed, and neither is enough.
            #
            # tmux's default policy sizes a window to the LATEST attached client —
            # so a tmux server already running on the machine (the developer's own)
            # hands the new session ITS client's size, and `new-session -x/-y` is
            # quietly ignored. Nothing about that is visible: the pane simply comes
            # up 191x51 instead of the 80x24 the test asked for, and every clip is
            # laid out against a size that came from somebody's window.
            #
            # `manual` stops tmux tracking clients; the explicit resize is what
            # actually applies the geometry, because by the time the option is set
            # the window has already been made at the wrong size.
            f"{self._tmux} set-option -t {SESSION} window-size manual && "
            # tmux gets out of the way entirely: a clip shows the program under
            # test, so every row or bell tmux would spend on itself is taken back.
            # These are not a theme or a policy — they are what makes the pane a
            # plain terminal of exactly the size the test asked for.
            #
            # Status BEFORE resize: while the bar is up it eats a row, so a resize
            # to h with the bar still showing leaves the pane at h-1.
            f"{self._tmux} set-option -t {SESSION} status off && "
            f"{self._tmux} resize-window -t {SESSION} -x {w} -y {h} && "
            f"{self._tmux} set-option -t {SESSION} default-terminal {shlex.quote(pane_env['TERM'])} && "
            f"{self._tmux} set-option -t {SESSION} bell-action none && "
            f"{self._tmux} set-option -t {SESSION} visual-bell off && "
            f"{self._tmux} set-option -t {SESSION} mouse off && "
            # 24-bit escapes pass through, so a clip records the colours the TUI
            # actually emitted rather than tmux's 256-colour approximation.
            f"{self._tmux} set-option -sa terminal-overrides ',xterm-256color:Tc' && "
            # An Escape key that behaves under a test the way it does under a hand.
            f"{self._tmux} set-option -s escape-time 10"
        )

        result = self.sh.run(setup)
        if result.exit_code == 66:
            raise ShellError(
                "tmux is not installed here — tuti drives a tmux pane, and that is its "
                "one requirement. Install tmux in the environment your tests run in "
                "(apt-get install tmux / brew install tmux)."
            )
        result.raise_for_status()
        self._started = True

    def reset(self, cwd: Optional[str] = None) -> "Tut":
        """Give the terminal a fresh shell and an empty screen.

        ``cwd`` starts the shell in a directory. Prefer it over typing ``cd`` —
        a typed command leaves its own echo on the screen, and that line ends up
        in every golden the test takes.

        Tests share the environment they were handed — tuti does not build one
        per test — so a fresh SCREEN is what keeps them from reading each other's
        output. State the program leaves behind on disk is yours to manage, the
        way you would in any other test suite.

        This kills whatever the pane was running and respawns the shell, rather
        than typing ``clear`` into it. Typing ``clear`` only works if the shell is
        already at its prompt — and if the last test left a program still exiting,
        the word sits unread in the input buffer while the old screen stays up,
        so the next test photographs the previous one's output. Respawning cannot
        race: the pane is gone and remade.
        """
        self._open_terminal()
        self.trace.event("reset", cwd=cwd)
        self._dirty()
        where = f"-c {shlex.quote(cwd)} " if cwd else ""
        self.sh.run(
            f"{self._tmux} respawn-pane -k {where}-t {self._pane} {shlex.quote(self._shell)} "
            f"\\; clear-history -t {self._pane}",
            check=True,
        )
        return self.wait_until_settled()

    def down(self) -> None:
        """Close the terminal — the whole private server, which only ever held this one.

        `kill-server` rather than `kill-session`, and safe precisely because the
        server is tuti's own. On the shared socket this would have been a
        catastrophe; that is the point of not being on the shared socket.
        """
        self.sh.run(f"{self._tmux} kill-server 2>/dev/null || true")
        self._started = False

    def __enter__(self) -> "Tut":
        return self

    def __exit__(self, *exc) -> None:
        self.down()

    # ---- setting the stage ------------------------------------------------

    def resize(self, x: int, y: int) -> "Tut":
        """Set the terminal to x columns by y rows."""
        self._size = (x, y)
        self.trace.event("resize", x=x, y=y)
        if self._started:
            self._dirty()
            self.sh.run(f"{self._tmux} resize-window -t {SESSION} -x {x} -y {y}", check=True)
        return self

    def run(self, command: str, *, timeout: float = 120.0, check: bool = True) -> Result:
        """Run a command around the terminal, not in it. For setup, not for driving."""
        self.trace.event("run", command=command)
        self._dirty()
        result = self.sh.run(command, timeout=timeout, check=check)
        self.trace.event("ran", command=command, exit_code=result.exit_code, output=result.output)
        return result

    # ---- driving the terminal ---------------------------------------------

    def send_keys(self, text: str, *, enter: bool = True, literal: bool = True) -> "Tut":
        """Type into the pane. By default sends the text literally, then Enter.

        For key names rather than text — ``C-c``, ``Down``, ``Escape`` — use
        :meth:`press`.
        """
        self._open_terminal()
        flag = "-l " if literal else ""
        # The text and the Enter go in as one tmux invocation: two would cost two
        # round-trips into the box, and the round-trip is what is expensive.
        send = f"{self._tmux} send-keys -t {self._pane} {flag}-- {shlex.quote(text)}"
        if enter:
            send += f" \\; send-keys -t {self._pane} Enter"
        self.trace.event("send_keys", keys=text, enter=enter, literal=literal)
        self._dirty()
        self.sh.run(send, check=True)
        return self

    def press(self, *keys: str) -> "Tut":
        """Send key names to the pane: ``tut.press('C-c')``, ``tut.press('Down', 'Enter')``."""
        self._open_terminal()
        joined = " ".join(shlex.quote(k) for k in keys)
        self.trace.event("press", keys=list(keys))
        self._dirty()
        self.sh.run(f"{self._tmux} send-keys -t {self._pane} {joined}", check=True)
        return self

    def wait_until(self, expected: Matchable, timeout: int = 3000, poll: int = 50) -> "Tut":
        """Block until the screen shows ``expected``. ``timeout`` and ``poll`` are milliseconds.

        Matches against the screen's text, never its colour.

        Prefer :meth:`expect` — it waits for the screen the golden already
        describes, instead of asking you to name a moment that means "done".

        A timeout prints the screen it gave up on — the point of a terminal test
        is that you can see what happened, and that is truest when it fails.
        """
        self._open_terminal()
        matcher = coerce(expected)
        self.trace.event("wait_until", expected=str(matcher), timeout=timeout)
        deadline = time.monotonic() + timeout / 1000.0
        screen: list[str] = []
        while True:
            screen = self._capture()
            if matcher.matches(ansi.plain(screen)):
                self.trace.event("appeared", expected=str(matcher))
                return self
            if time.monotonic() >= deadline:
                break
            if poll:
                time.sleep(poll / 1000.0)

        self.trace.event("never_appeared", expected=str(matcher), timeout=timeout)
        raise NeverAppeared(
            f"expected {matcher} within {timeout / 1000:g}s, and it never appeared\n"
            "\n=== screen when it gave up ===\n" + ansi.strip("\n".join(screen)).rstrip() + "\n"
        )

    def wait_until_settled(self, timeout: int = 3000) -> "Tut":
        """Block until the screen stops changing — for output with no line worth waiting on.

        "Stopped changing" means two consecutive reads agree. Each read is a
        round trip into the box, so those two reads are already hundreds of
        milliseconds apart; a quiet-period timer on top of that would only add
        latency without adding certainty.

        The screen it settled on is kept, so a ``clip()`` straight after costs
        nothing: nothing has been typed since, and the screen was just proved
        stable, so reading it again would only buy a second copy of the same
        bytes.

        Prefer :meth:`wait_until`. This one cannot tell "finished" from "not
        started yet", so it is for output with nothing specific to wait for.
        """
        self._open_terminal()
        self.trace.event("wait_until_settled", timeout=timeout)
        deadline = time.monotonic() + timeout / 1000.0
        last = None
        while time.monotonic() < deadline:
            now = self._capture()
            if now == last:
                self._settled = now
                self.trace.event("settled")
                return self
            last = now
        self.trace.event("never_settled", timeout=timeout)
        raise NeverSettled(
            f"the screen was still changing after {timeout / 1000:g}s\n"
            "\n=== the last screen seen ===\n" + ansi.strip("\n".join(last or [])).rstrip() + "\n"
            "\nA screen that never stops moving is not a screen to photograph. If the "
            "program is simply slow, raise the timeout; if it is animating, clip a "
            "region that holds still, or use expect() and let the golden say when it "
            "is done."
        )

    # ---- reading the terminal ----------------------------------------------

    def clip(
        self, bound: Optional[Sequence[Matchable]] = None, *, color: Optional[bool] = None
    ) -> Clip:
        """Capture the pane. With ``bound=[top_left, bottom_right]``, just that rectangle.

        ``color=True`` keeps the styling, so the golden records how the TUI
        looked and not merely what it said — which is what makes a light-mode and
        a dark-mode run tell you different things.
        """
        self._open_terminal()
        colored = self.color if color is None else color
        screen = self._settled if self._settled is not None else self._capture()
        clip = Clip.of(screen, self.goldens, bound, colored, self._size, self.save_runs)
        self.trace.event("clip", bound=[str(coerce(b)) for b in bound] if bound else None, color=colored)
        return clip

    def expect(
        self,
        key: str,
        bound: Optional[Sequence[Matchable]] = None,
        *,
        color: Optional[bool] = None,
        timeout: int = 3000,
        poll: int = 50,
    ) -> Clip:
        """Wait for the terminal to show what ``key`` was approved as, then assert it.

        This is the one to reach for. `wait_until(...)` then `clip().compare(...)`
        makes you name a moment — some string that means "done" — and you will get it
        wrong, in one of two ways that have both already happened here:

        - You wait for text that YOUR OWN command put on the screen. `wait_until` reads
          the pane, and the pane contains what you typed, so it matches instantly and
          the test runs on before the program has drawn anything.
        - You wait for the right text, but the screen is not finished: a prompt redraws
          a beat later, and the golden flickers on whether it had.

        There is no need to name the moment. The golden already says what the finished
        screen looks like — so capture, compare, and keep capturing until it matches or
        the deadline passes. A screen that never arrives fails with the last one seen,
        exactly as it would have anyway.

        The retry cannot paper over a real regression: a screen that is genuinely wrong
        stays wrong for the whole timeout, and fails with the same diff. It only removes
        the failures that were about TIMING rather than about the terminal.
        """
        self._open_terminal()
        colored = self.color if color is None else color
        self.trace.event("expect", key=key, timeout=timeout)

        deadline = time.monotonic() + timeout / 1000.0
        while True:
            clip = Clip.of(self._capture(), self.goldens, bound, colored, self._size, self.save_runs)
            if clip.matches(key):
                self.trace.event("expected", key=key)
                return clip
            if time.monotonic() >= deadline:
                # Out of time: assert for real, so the case is filed and the diff shown.
                return clip.compare(key)
            time.sleep(poll / 1000.0)

    @property
    def screen(self) -> str:
        """What is on the pane right now, as plain text."""
        return self.clip(color=False).text

    def _dirty(self) -> None:
        """Something was typed or run: the settled screen no longer describes the pane."""
        self._settled = None

    def _capture(self) -> list[str]:
        """Read the pane, styling and all — and record the frame.

        Always captured with ``-e``, so ONE read serves both jobs: matchers strip
        it to text, clips keep the colour, and the trace gets a frame it can
        replay in colour. Reading twice would double the cost of the only
        expensive thing tuti does.
        """
        screen = self.sh.run(f"{self._tmux} capture-pane -p -e -t {self._pane}", check=True).stdout.split("\n")
        frame = "\n".join(screen).rstrip()
        # A poll loop reads the same unchanged screen many times over. Recording each
        # one bloats the trace and gives the replay long stretches of dead air to
        # scrub through — a frame is only worth keeping when something moved.
        if frame != self._last_frame:
            self._last_frame = frame
            self.trace.event("capture", screen=frame)
        return screen


class NotOurPane(RuntimeError):
    """An attached pane was asked to do something only tuti's own terminal may."""


class Attached(Tut):
    """A pane that already exists on YOUR tmux server — attached, never owned.

    Everything observational works exactly as on a :class:`Tut`: ``clip``,
    ``wait_until``, ``expect``, and — with care, they are real keystrokes into
    your real session — ``send_keys`` and ``press``.

    Everything lifecycle does not, because the pane's lifecycle is yours:
    ``down()`` closes NOTHING, and ``resize``/``reset`` refuse outright. tuti
    did not create this pane, so it does not get to destroy, respawn, or
    reshape it.

    Nothing here is pinned the way a test terminal is: the pane has your size,
    your config, your running program. That makes ``clip()`` a faithful look at
    your machine and ``compare()`` a shaky promise across machines — attach is
    for looking, not for goldens meant to hold everywhere.
    """

    def __init__(
        self,
        sh: Shell,
        *,
        target: str,
        socket: Optional[str] = None,
        cwd: Path,
        goldens: Path,
        color: bool = False,
        trace: Optional[Trace] = None,
        save_runs: bool = False,
    ):
        super().__init__(
            sh, cwd=cwd, goldens=goldens, color=color, trace=trace, save_runs=save_runs
        )
        self._pane = target
        self._server_socket = socket
        self._started = True  # it is not tuti's to start — it must already exist
        probe = self.sh.run(
            f"{self._tmux} display-message -p -t {shlex.quote(target)} "
            "'#{pane_width} #{pane_height}'"
        )
        # Judged by its OUTPUT, not its exit code: `display-message -t <missing>`
        # prints "can't find pane" to stderr and still exits 0 (tmux 3.5a). The
        # only trustworthy sign of a real pane is that it has a width and a height.
        try:
            w, h = (int(n) for n in probe.stdout.split())
        except ValueError:
            raise ShellError(
                f"no such pane to attach to: {target!r}"
                + (f" on socket {socket!r}" if socket else " on the default tmux server")
                + f"\n{probe.output.strip()}"
            ) from None
        self._size = (w, h)
        self.trace.event("attach", target=target, cols=w, rows=h)

    @property
    def _tmux(self) -> str:
        """The server the pane lives on — the user's own, unless a socket is named.

        Deliberately NO ``-f /dev/null`` here: the server is already running
        with the user's config, and that is the point. You are looking at THEIR
        terminal, as it really is.
        """
        return "tmux" if self._server_socket is None else f"tmux -L {shlex.quote(self._server_socket)}"

    def _open_terminal(self) -> None:
        return  # already open — it is the user's

    def down(self) -> None:
        """Let go of the pane. Closes NOTHING — the pane was never tuti's."""
        return

    def resize(self, x: int, y: int) -> "Tut":
        raise NotOurPane(
            "this pane is not tuti's to resize — it is a real terminal someone is using. "
            "For a terminal whose geometry a test controls, use tuti.start()."
        )

    def reset(self, cwd: Optional[str] = None) -> "Tut":
        raise NotOurPane(
            "this pane is not tuti's to respawn — killing what it is running would be "
            "killing the user's program. For a disposable terminal, use tuti.start()."
        )
