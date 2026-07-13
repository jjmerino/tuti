"""Runs — what a failing comparison leaves behind for a human to look at.

A comparison never writes a golden. If it did, the one thing a golden is for —
someone looked at this and said yes — would quietly stop being true, and a test
suite that rewrites its own expectations passes forever.

So a failing comparison fails, and records the screen it actually saw as a
*case* in a *run* under the goldens directory. The run is the queue of things
waiting on a human::

    tuti runs                 # what is pending
    tuti review               # the diffs, in the terminal
    tuti review --approve     # yes: these screens become the goldens
    tuti web                  # the same, side by side, with checkboxes

Nothing in this module is reachable from a test. A test can only ever add to the
queue; promoting a case is a thing a person does.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

#: Set by the pytest plugin so every case in one pytest session lands in one run.
RUN_ID_ENV = "TUTI_RUN_ID"

#: Whether anything is written to disk at all. Off by default: a test that only
#: compares gets a failure with a diff and leaves no file behind, the same way a
#: test that never clips gets no screens. Turn it on — ``TUTI_SAVE_RUNS=1`` or
#: ``tuti.start(save_runs=True)`` — and failing clips are recorded as cases, the
#: session is traced, and `tuti web` has something to show.
SAVE_RUNS_ENV = "TUTI_SAVE_RUNS"


def saving_runs() -> bool:
    """Is this process saving runs? The environment's say, when code said nothing."""
    return os.environ.get(SAVE_RUNS_ENV, "") not in ("", "0", "false", "no")

#: Where runs are kept, for every project on this machine.
#:
#: NOT in the project. A run is a working note — screens waiting on a person, and
#: the trace that replays them — while the goldens directory holds the approved
#: expectations you commit. Mixing the two means every project must remember to
#: gitignore the right subdirectory, and one that forgets commits megabytes of
#: pane captures. So runs live under the user's home, filed by which goldens
#: directory produced them.
RUNS_HOME_ENV = "TUTI_RUNS"
RUNS_HOME = Path.home() / ".tuti_testing"

MISSING = "missing"
MISMATCH = "mismatch"

#: Goldens directories this process wrote a case into. A suite's tests may each
#: keep goldens beside themselves, so "where do I review?" has more than one
#: answer, and the pytest summary needs all of them.
TOUCHED: set[Path] = set()


@dataclass
class Case:
    """One clip that did not match — or had nothing to match against."""

    key: str
    status: str
    #: What the terminal actually drew (may carry SGR escapes).
    actual: str
    #: The golden it was compared against; empty when there was none.
    golden: str = ""
    color: bool = False
    #: The terminal's size when the screen was drawn. A clip means nothing without
    #: it: "does this fit" is most of what a TUI gets wrong.
    cols: int = 0
    rows: int = 0
    test: str = ""
    similarity: float = 0.0
    #: A person looked at this screen and accepted it. Set by approving, never
    #: by a test.
    approved: bool = False
    #: A person looked at this screen and rejected it: the screen was wrong, so
    #: the golden stands. It stops nagging, but it is not erased.
    dismissed: bool = False

    @property
    def is_new(self) -> bool:
        return self.status == MISSING

    @property
    def settled(self) -> bool:
        """Someone has ruled on this case, one way or the other."""
        return self.approved or self.dismissed


@dataclass
class Run:
    """A batch of cases from one test session."""

    id: str
    goldens_dir: Path
    cases: list[Case] = field(default_factory=list)

    @property
    def dir(self) -> Path:
        return runs_root(self.goldens_dir) / self.id

    @property
    def manifest(self) -> Path:
        return self.dir / "run.json"

    @property
    def trace_path(self) -> Path:
        """Every call and every pane capture of this run, as JSONL — the replay."""
        return self.dir / "trace.jsonl"

    def duration_ms(self) -> int:
        """How long the whole run took, from its first event to its last."""
        from .trace import Trace

        events = Trace.read(self.trace_path)
        if not events:
            return 0
        return events[-1]["t"] - events[0]["t"]

    def frames(self) -> dict[str, list[dict]]:
        """The run's trace, sliced by test — what the reviewer replays.

        A frame is a moment worth showing: a screen the pane gave back, or an act
        that changed it (a keystroke, a command). Everything else in the trace is
        bookkeeping, and would only pad the timeline.
        """
        from .trace import Trace

        shown = {"capture", "send_keys", "press", "run", "resize", "reset", "expect"}
        by_test: dict[str, list[dict]] = {}
        for event in Trace.read(self.trace_path):
            if event.get("op") not in shown:
                continue
            by_test.setdefault(event.get("test") or "", []).append(event)
        return by_test

    # ---- writing ---------------------------------------------------------

    @property
    def pending(self) -> list[Case]:
        """The cases still waiting on a person."""
        return [c for c in self.cases if not c.settled]

    def record(self, case: Case) -> None:
        """Add a case, replacing any earlier one for the same key.

        The manifest is re-read first, so two terminals filing into the same run
        (parallel test workers share one run id) keep each other's cases instead
        of clobbering the whole file with their own view of it.
        """
        if self.manifest.exists():
            try:
                on_disk = Run.load(self.goldens_dir, self.id).cases
            except (json.JSONDecodeError, TypeError):
                on_disk = []
            known = {c.key for c in self.cases}
            self.cases += [c for c in on_disk if c.key not in known]
        self.cases = [c for c in self.cases if c.key != case.key] + [case]
        self.save()

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        payload = {"id": self.id, "cases": [asdict(c) for c in self.cases]}
        self.manifest.write_text(json.dumps(payload, indent=2, ensure_ascii=False))
        TOUCHED.add(self.goldens_dir)

    # ---- reading ---------------------------------------------------------

    @classmethod
    def load(cls, goldens_dir: Path, run_id: str) -> "Run":
        run = cls(id=run_id, goldens_dir=Path(goldens_dir))
        if not run.manifest.exists():
            raise FileNotFoundError(f"no such run: {run_id} (looked in {run.dir})")
        data = json.loads(run.manifest.read_text())
        run.cases = [Case(**c) for c in data.get("cases", [])]
        return run

    @classmethod
    def open_current(cls, goldens_dir: Path) -> "Run":
        """The run this test session writes to, loading it if it already exists."""
        run_id = current_run_id()
        try:
            return cls.load(goldens_dir, run_id)
        except FileNotFoundError:
            return cls(id=run_id, goldens_dir=Path(goldens_dir))

    # ---- approving -------------------------------------------------------

    def approve(self, keys: Optional[list[str]] = None) -> list[str]:
        """Promote cases to goldens. This is the only thing that writes a golden.

        The run is KEPT, and its cases marked approved rather than deleted. A run
        holds the trace that replays the test, and throwing that away the moment
        somebody accepts a screen would destroy the record of how the screen came
        to be — exactly when it has just become the thing everything else is
        measured against.
        """
        wanted = {c.key for c in self.pending} if keys is None else set(keys)
        approved = []
        for case in self.cases:
            if case.approved or case.key not in wanted:
                continue
            path = golden_path(self.goldens_dir, case.key)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(case.actual + "\n" if case.actual else "")
            case.approved = True
            approved.append(case.key)

        self.save()
        return approved

    def delete(self) -> None:
        """Erase this run from disk. Only ``tuti clean`` calls this."""
        if self.dir.exists():
            shutil.rmtree(self.dir)

    @property
    def settled(self) -> bool:
        """Nothing here is waiting on anybody."""
        return not self.pending

    def dismiss(self, keys: Optional[list[str]] = None) -> list[str]:
        """Reject screens: the terminal was wrong, so the goldens stand.

        The run is not deleted, and neither are the screens. A rejected rendering
        is evidence — it is the picture of a bug — and a run is the only record of
        how it was produced. Runs stay on disk and stay replayable; ruling on a
        case only stops it asking again.
        """
        wanted = {c.key for c in self.pending} if keys is None else set(keys)
        dismissed = []
        for case in self.cases:
            if case.settled or case.key not in wanted:
                continue
            case.dismissed = True
            dismissed.append(case.key)
        self.save()
        return dismissed


#: The run id this process settled on, when nothing set one in the environment.
_process_run_id: Optional[str] = None


def current_run_id() -> str:
    """The run everything in this process files into.

    The pytest plugin sets ``TUTI_RUN_ID`` so a whole session shares one run.
    Outside pytest there used to be a fallback run literally named ``latest``,
    which every ad-hoc script on the machine shared for ever — so a failure
    today silently replaced last month's case with the same key, in the one
    store whose promise is that runs are kept. Now each process without an id
    mints its own timestamped one, once.
    """
    global _process_run_id
    from_env = os.environ.get(RUN_ID_ENV)
    if from_env:
        return from_env
    if _process_run_id is None:
        _process_run_id = time.strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}"
    return _process_run_id


def golden_path(goldens_dir: Path, key: str) -> Path:
    """Where the golden for ``key`` lives.

    The suffix is APPENDED, never substituted. `with_suffix` would read a dot in
    the key as a file extension and replace it — so `menu.open` and `menu.close`
    would both land on `menu.txt`, two different screens silently sharing one
    golden. Keys are names a person chose, not filenames.
    """
    if not key or key.startswith("/") or ".." in Path(key).parts:
        raise ValueError(f"not a usable golden key: {key!r}")
    return Path(goldens_dir) / f"{key}.txt"


def runs_home() -> Path:
    """The root of every run on this machine."""
    return Path(os.environ.get(RUNS_HOME_ENV) or RUNS_HOME)


def _slug(goldens_dir: Path) -> str:
    """A goldens directory, as one filesystem-safe name.

    The absolute path is kept whole rather than hashed: you should be able to
    look in ~/.tuti_testing and see which project a run belongs to.
    """
    parts = [p for p in Path(goldens_dir).resolve().parts if p not in ("/", "\\")]
    return "-".join(parts).replace(":", "")


def runs_root(goldens_dir: Path) -> Path:
    """Where this project's runs live."""
    return runs_home() / _slug(goldens_dir)


def list_runs(goldens_dir: Path) -> list[Run]:
    """Every run ever recorded, newest last (ids sort chronologically)."""
    root = runs_root(goldens_dir)
    if not root.is_dir():
        return []
    found = []
    for d in sorted(root.iterdir()):
        if (d / "run.json").exists():
            found.append(Run.load(goldens_dir, d.name))
    return found


def latest_run(goldens_dir: Path) -> Optional[Run]:
    """The most recent run, whether or not anything in it is still pending."""
    runs = list_runs(goldens_dir)
    return runs[-1] if runs else None


def latest_pending(goldens_dir: Path) -> Optional[Run]:
    """The most recent run that still has something waiting on a person."""
    for run in reversed(list_runs(goldens_dir)):
        if run.pending:
            return run
    return None
