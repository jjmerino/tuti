"""The trace — every call, every keystroke, and every screen the pane gave back.

A failing clip tells you the terminal ended up wrong. It does not tell you *when*
it went wrong, and for a TUI that is usually the only question worth asking: the
screen you are shown is the wreck, not the accident.

So tuti writes a line of JSONL for every call it makes — what was typed, what was
run, and the full pane content of every capture, with the time it happened. That
turns a test into frames, and frames into something you can scrub through: the
web reviewer replays a test as a video and you watch the terminal go wrong.

One file per run, each event tagged with the test that produced it, because a run
is what a person reviews and a test is how they want it sliced.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional


class Trace:
    """Appends events to one JSONL file. Safe to share across a session."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._origin = time.monotonic()
        self._lock = threading.Lock()

    def event(self, op: str, **fields: Any) -> None:
        """Record one call. ``screen``, when present, is the pane verbatim."""
        record = {
            # Milliseconds since the terminal opened: what the replay scrubs on.
            "t": round((time.monotonic() - self._origin) * 1000),
            "op": op,
            "test": _current_test(),
            **fields,
        }
        line = json.dumps(record, ensure_ascii=False)
        with self._lock:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")

    @staticmethod
    def read(path: Path) -> list[dict]:
        """Every event in a trace, in order. A truncated last line is ignored."""
        p = Path(path)
        if not p.is_file():
            return []
        events = []
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return events


class NullTrace(Trace):
    """A trace that records nothing — for using tuti without leaving a file behind."""

    def __init__(self) -> None:
        self.path = Path(os.devnull)
        self._origin = time.monotonic()
        self._lock = threading.Lock()

    def event(self, op: str, **fields: Any) -> None:
        return


def _current_test() -> Optional[str]:
    """Which test is running, when pytest is the one running it."""
    current = os.environ.get("PYTEST_CURRENT_TEST")
    return current.split(" ")[0] if current else None
