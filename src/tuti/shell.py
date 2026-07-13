"""Running a command — wherever the test itself happens to be running.

tuti does not sandbox anything, and this is the whole of why. Test code does not
sandbox itself: it *gets* sandboxed, by the thing that started it — a CI job's
container, a `docker run`, or nothing at all on your laptop. Whatever
that environment is, the test process is already inside it, and so is the terminal
tuti drives. There is no boundary left to reach across.

A tuti that booted its own container would put the terminal on the far side of a
boundary from the test driving it: every keystroke a round trip, and a
docker-in-docker problem the moment it hit CI. Pinning the environment is the
CI system's job, and it does it better — it pins the program's dependencies too.

If the program under test lives somewhere else, that needs no abstraction either.
It is a command you type at the terminal::

    tut.send_keys("docker exec my-container my-tui")

which is exactly what you would type by hand.
"""

from __future__ import annotations

import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence


class ShellError(RuntimeError):
    """A command tuti needed to run did not."""


@dataclass
class Result:
    """What a command printed, and how it exited."""

    command: str
    exit_code: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    @property
    def output(self) -> str:
        """stdout and stderr, as a human would have seen them."""
        return (self.stdout + self.stderr).strip()

    def raise_for_status(self) -> "Result":
        if not self.ok:
            raise ShellError(
                f"command failed (exit {self.exit_code}): {self.command}\n"
                f"--- stdout ---\n{self.stdout}\n--- stderr ---\n{self.stderr}"
            )
        return self

    def __str__(self) -> str:
        return self.output


class Shell:
    """Runs commands here — in whatever environment the test was started in."""

    def __init__(self, shell: str = "sh", cwd: Optional[Path] = None):
        self._shell = shell
        self._cwd = Path(cwd) if cwd else None

    def run(self, command: str, *, timeout: float = 120.0, check: bool = False) -> Result:
        """A shell command line, so pipes, globs and `&&` work."""
        r = _run([self._shell, "-c", command], cwd=self._cwd, timeout=timeout)
        r.command = command
        return r.raise_for_status() if check else r

    def exec(self, argv: Sequence[str], *, timeout: float = 120.0, check: bool = False) -> Result:
        """An exact argv, with no shell in the way."""
        r = _run(list(argv), cwd=self._cwd, timeout=timeout)
        return r.raise_for_status() if check else r

    def write_file(self, contents: bytes, dest: str) -> None:
        path = Path(dest)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)


def _run(argv: Sequence[str], *, cwd: Optional[Path], timeout: float) -> Result:
    try:
        p = subprocess.run(
            list(argv),
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError as e:
        raise ShellError(f"`{argv[0]}` is not on PATH") from e
    except subprocess.TimeoutExpired as e:
        raise ShellError(f"`{shlex.join(argv)}` did not finish within {timeout}s") from e
    return Result(shlex.join(argv), p.returncode, p.stdout, p.stderr)
