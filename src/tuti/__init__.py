"""tuti — screenshot testing for terminal programs.

Drive a TUI in a real terminal, clip what it drew — colour included — and compare
that against a golden a human approved::

    import tuti
    from tuti import contains

    with tuti.start() as tut:
        tut.send_keys("my-tui")
        tut.wait_until(contains("Ready"))
        tut.clip(color=True).compare("home")

A comparison never writes a golden. When it fails — including the first time,
when there is *no reference* yet — it records the screen in a run, and a human
approves it with the ``tuti`` CLI (``tuti review --approve``, or ``tuti web``).

tuti does not sandbox anything. Test code does not sandbox itself; it gets
sandboxed, by whatever started it — a CI container, a `docker run`, or nothing at
all. tuti drives a tmux pane right where the test is already running, so the
isolation is yours to choose and tmux is the only thing tuti needs installed.

Built for pytest (there is a ``tut`` fixture), but nothing here needs it.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Union

from .shell import Result, Shell, ShellError
from .clip import NO_REFERENCE, BoundNotFound, Clip, ClipMismatch
from .matchers import (
    Matcher,
    all_on_one_line,
    any_of,
    anything,
    contains,
    equals,
    line_ending_with,
    line_starting_with,
    regex,
)
from .runs import (
    RUN_ID_ENV,
    RUNS_HOME_ENV,
    SAVE_RUNS_ENV,
    Case,
    Run,
    current_run_id,
    list_runs,
    runs_home,
    runs_root,
    saving_runs,
)
from .session import DEFAULT_SIZE, NeverAppeared, NeverSettled, Tut
from .trace import NullTrace, Trace

__all__ = [
    "start",
    "Tut",
    "Clip",
    "Shell",
    "Result",
    "Matcher",
    "DEFAULT_SIZE",
    "ShellError",
    "ClipMismatch",
    "BoundNotFound",
    "NeverAppeared",
    "NeverSettled",
    "NO_REFERENCE",
    "contains",
    "equals",
    "regex",
    "line_starting_with",
    "line_ending_with",
    "anything",
    "all_on_one_line",
    "any_of",
    "Run",
    "Case",
    "Trace",
    "list_runs",
    "CWD_ENV",
    "GOLDENS_ENV",
    "RUN_ID_ENV",
    "RUNS_HOME_ENV",
    "SAVE_RUNS_ENV",
]

#: Where relative fixture paths resolve from. Defaults to the calling test's directory.
CWD_ENV = "TUTI_CWD"
#: Where goldens live. Defaults to ``<TUTI_CWD>/tuti/``.
GOLDENS_ENV = "TUTI_GOLDENS"


def start(
    *,
    size: tuple[int, int] = DEFAULT_SIZE,
    env: Optional[dict[str, str]] = None,
    color: bool = False,
    cwd: Optional[Union[str, Path]] = None,
    goldens: Optional[Union[str, Path]] = None,
    shell: str = "sh",
    save_runs: Optional[bool] = None,
) -> Tut:
    """Open a terminal under test.

    It runs a tmux pane wherever this test is running. tuti builds no container
    and requires none: whatever sandboxed the test — a CI job's image, a `docker
    run`, or nothing — has already sandboxed the terminal, because
    they are the same process tree. If the program under test lives elsewhere,
    say so the way you would by hand: ``tut.send_keys("docker exec box my-tui")``.

    The terminal is exactly what your code declares. ``size`` pins the geometry;
    ``env`` is what programs in the pane see — set ``COLORFGBG``, ``NO_COLOR``,
    ``TERM``, whatever your TUI reads. tuti templates nothing on top: to test a
    light and a dark rendering, open two terminals with the env you mean and
    compare against the golden paths you wrote::

        with tuti.start(env={"COLORFGBG": "0;15"}) as tut:
            ...
            tut.clip(color=True).compare("light/home")

    ``cwd`` anchors relative fixture paths — the argument, else ``TUTI_CWD``,
    else the process's working directory. (The pytest ``tut`` fixture passes the
    test file's own directory.) ``goldens`` says where approved clips live — the
    argument, else ``TUTI_GOLDENS``, else ``<cwd>/tuti``. A compare key is used
    verbatim under that directory: ``compare("light/home")`` reads
    ``<goldens>/light/home.txt``, and tuti never inserts a path segment you did
    not write.

    ``save_runs`` decides whether anything is written to disk. Off by default:
    a failing compare fails with a diff and leaves no file behind, the same way
    a test that never clips gets no screens. Turn it on (or set
    ``TUTI_SAVE_RUNS=1``) and failing clips are filed as cases, the session is
    traced for replay, and ``tuti web`` has something to review. In CI that
    directory (``TUTI_RUNS``) is plain JSON/JSONL a sidecar can archive.
    """
    root = Path(cwd or os.environ.get(CWD_ENV) or Path.cwd()).resolve()
    golden_dir = Path(goldens or os.environ.get(GOLDENS_ENV) or (root / "tuti")).resolve()

    saving = save_runs if save_runs is not None else saving_runs()
    # The trace lands in the run a review will look at, so replaying a failing
    # test is a matter of opening the run. When runs are not being saved, the
    # trace is not either — nothing gets written.
    tracer: Trace
    if saving:
        tracer = Trace(runs_root(golden_dir) / current_run_id() / "trace.jsonl")
    else:
        tracer = NullTrace()

    return Tut(
        Shell(shell=shell, cwd=root),
        cwd=root,
        goldens=golden_dir,
        size=size,
        env=env,
        color=color,
        shell=shell,
        trace=tracer,
        save_runs=saving,
    )
