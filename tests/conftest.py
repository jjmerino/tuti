"""Keep tuti's own tests off the user's machine.

Runs are stored under ``~/.tuti_testing`` — which is right for a real project and
wrong for a test suite whose goldens directory is a throwaway ``tmp_path``. Left
alone, every test here would file a run against a directory that ceases to exist
a moment later, and the user's home would fill with them.

So the tests get their own runs home, in the same tmp the rest of the test lives
in, and the real one is never touched.
"""

from __future__ import annotations

import pytest

from tuti.runs import RUNS_HOME_ENV, SAVE_RUNS_ENV


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "real_runs: file runs where a human can review them, instead of in a tmp dir",
    )


@pytest.fixture(autouse=True)
def isolated_runs_home(request, tmp_path, monkeypatch):
    """Unit tests file their runs into tmp; terminal tests file them for real.

    A unit test's goldens directory is a `tmp_path` that stops existing a moment
    later, so its runs are noise — and left alone they pile up in the developer's
    home. The terminal tests are different: their goldens are real files in the
    repo, and a failing clip there is something a person is meant to open with
    `tuti web`. Marking them `real_runs` lets that happen.
    """
    # tuti's own tests exercise the run lifecycle, so they save runs — the
    # opposite of the library's default, which is that nothing gets written.
    monkeypatch.setenv(SAVE_RUNS_ENV, "1")
    if request.node.get_closest_marker("real_runs"):
        return
    monkeypatch.setenv(RUNS_HOME_ENV, str(tmp_path / "runs-home"))
