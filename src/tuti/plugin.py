"""The pytest side of tuti: a ``tut`` fixture, and one run per test session.

tuti works without pytest. This spares a test the bookkeeping — TUTI_CWD lands on
the test file's own directory, so fixtures and goldens sit next to the test that
uses them; every failing clip in one pytest session collects into one run; and
the terminal is closed when the test ends.

There is deliberately no ``--update-goldens`` here. A golden is written by a
person, through the ``tuti`` CLI, and a flag that let a test suite bless its own
output would put that back.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

import tuti
from tuti.runs import RUN_ID_ENV, TOUCHED, latest_run


def pytest_configure(config: pytest.Config) -> None:
    # One run per pytest session, so a review shows everything that failed
    # together rather than one run per assertion.
    os.environ.setdefault(RUN_ID_ENV, time.strftime("%Y%m%d-%H%M%S"))


@pytest.fixture(scope="session")
def tuti_run_id() -> str:
    return os.environ[RUN_ID_ENV]


@pytest.fixture
def tuti_cwd(request: pytest.FixtureRequest) -> Path:
    """Where this test's relative fixture paths resolve from.

    The test file's own directory — unless ``TUTI_CWD`` says otherwise. The
    environment wins so a CI job (or a developer with an unusual layout) can
    repoint every test without touching one.
    """
    return Path(os.environ.get(tuti.CWD_ENV) or Path(request.path).parent)


@pytest.fixture
def tut(tuti_cwd):
    """A terminal under test, closed when the test ends."""
    with tuti.start(cwd=tuti_cwd) as t:
        yield t


def pytest_terminal_summary(terminalreporter, exitstatus, config) -> None:
    """Point at the review, when there is something to review."""
    pending = [(d, latest_run(d)) for d in sorted(TOUCHED)]
    pending = [(d, r) for d, r in pending if r and r.cases]
    if not pending:
        return

    total = sum(len(r.cases) for _, r in pending)
    new = sum(1 for _, r in pending for c in r.cases if c.is_new)
    terminalreporter.write_sep("─", "tuti", bold=True)
    terminalreporter.write_line(
        f"{total} clip(s) need a human: {new} with {tuti.NO_REFERENCE}, {total - new} changed."
    )
    for d, _ in pending:
        where = "" if len(pending) == 1 else f" -g {d}"
        terminalreporter.write_line(f"  tuti{where} web               review side by side, approve by checkbox")
        terminalreporter.write_line(f"  tuti{where} review --approve  accept them all")
