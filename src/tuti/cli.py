"""The tuti CLI — where a screen becomes a golden, because a person said so.

Tests never write goldens; they only leave failing screens behind in a run. This
is the other half: look at what the terminal drew, and decide.

    tuti runs                    what is waiting
    tuti review                  every pending case, side by side, in the terminal
    tuti review --approve        accept them all — these screens are now the goldens
    tuti review --approve KEY…   accept only these
    tuti review --dismiss        the screens were wrong; the goldens stand
    tuti web                     the same review, in a browser, with checkboxes
    tuti clean                   delete runs nobody is waiting on

Runs are never deleted. Approving or dismissing a case rules on it; the screen,
and the trace that replays how it was drawn, stay on disk for good.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Optional

from . import ansi
from .clip import NO_REFERENCE
from .runs import Run, latest_pending, latest_run, list_runs, runs_root

GOLDENS_ENV = "TUTI_GOLDENS"


def _goldens(args: argparse.Namespace) -> Path:
    if args.goldens:
        return Path(args.goldens).resolve()
    if os.environ.get(GOLDENS_ENV):
        return Path(os.environ[GOLDENS_ENV]).resolve()
    return (Path.cwd() / "tuti").resolve()


def _pick(goldens: Path, run_id: Optional[str]) -> Optional[Run]:
    """The run asked for, else the latest one that still needs a person."""
    if run_id:
        return Run.load(goldens, run_id)
    return latest_pending(goldens) or latest_run(goldens)


def cmd_runs(args: argparse.Namespace) -> int:
    goldens = _goldens(args)
    runs = list_runs(goldens)
    if not runs:
        print(f"no pending runs in {goldens}")
        return 0
    for run in runs:
        pending = run.pending
        new = sum(1 for c in pending if c.is_new)
        changed = len(pending) - new
        state = (
            f"{len(pending)} pending [{new} {NO_REFERENCE}, {changed} mismatched]"
            if pending
            else "all approved"
        )
        print(f"{run.id}  {len(run.cases)} case(s)  — {state}")
        for case in run.cases:
            if case.approved:
                label = "approved"
            elif case.is_new:
                label = NO_REFERENCE
            else:
                label = f"{case.similarity:.0f}% match"
            print(f"    {case.key}  — {label}")
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    goldens = _goldens(args)
    run = _pick(goldens, args.run)
    if run is None or not run.pending:
        print(f"nothing to review in {goldens}")
        return 0

    if args.dismiss is not None:
        dismissed = run.dismiss(args.dismiss or None)
        for key in dismissed:
            print(f"dismissed {key} — the golden stands; the screen is kept in run {run.id}")
        return 0

    if args.approve is not None:
        keys = args.approve or None
        approved = run.approve(keys)
        if not approved:
            print("nothing matched — no goldens written")
            return 1
        for key in approved:
            print(f"approved {key} → {goldens / key}.txt")
        return 0

    for case in run.pending:
        _show(case, goldens)
    print(f"\n{len(run.pending)} case(s) pending in run {run.id}")
    print("approve with:  tuti review --approve            (all)")
    print("               tuti review --approve <key>…     (some)")
    print("or look at it: tuti web")
    return 1


def _show(case, goldens: Path) -> None:
    bar = "─" * 72
    size = f"  [{case.cols}×{case.rows}]" if case.cols else ""
    print(f"\n{bar}\n{case.key}{size}")
    if case.is_new:
        print(f"{NO_REFERENCE} — nothing has ever been approved for this key\n")
        print("--- actual ---")
        print(case.actual + (ansi.RESET if case.color else ""))
        return

    print(f"{case.similarity:.0f}% of the text matches\n")
    print(f"--- golden ({goldens / case.key}.txt) ---")
    print(case.golden + (ansi.RESET if case.color else ""))
    print("--- actual ---")
    print(case.actual + (ansi.RESET if case.color else ""))


def cmd_clean(args: argparse.Namespace) -> int:
    """Delete runs. The one command that erases them, and it never runs by itself.

    By default it only takes runs nobody is waiting on — everything in them
    approved or dismissed. A run with a pending case is an unreviewed failure,
    and sweeping those away by default is how you lose a bug.
    """
    goldens = _goldens(args)
    runs = list_runs(goldens)
    if not runs:
        print(f"no runs for {goldens}")
        return 0

    doomed = runs if args.all else [r for r in runs if r.settled]
    if args.keep:
        doomed = doomed[: max(0, len(doomed) - args.keep)]

    kept = [r for r in runs if r not in doomed]
    if not doomed:
        print(f"nothing to clean — {len(kept)} run(s) kept")
        if not args.all and any(r.pending for r in kept):
            print("(runs with pending cases are kept; --all takes those too)")
        return 0

    for run in doomed:
        left = len(run.pending)
        note = f"{left} PENDING" if left else "settled"
        print(f"{'would delete' if args.dry_run else 'delete'} {run.id}  ({note})")

    if args.dry_run:
        return 0

    if not args.yes:
        pending = sum(len(r.pending) for r in doomed)
        warn = f" — {pending} of them never reviewed" if pending else ""
        answer = input(f"delete {len(doomed)} run(s){warn}? [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            print("nothing deleted")
            return 1

    for run in doomed:
        run.delete()
    print(f"deleted {len(doomed)} run(s); {len(kept)} kept in {runs_root(goldens)}")
    return 0


def cmd_web(args: argparse.Namespace) -> int:
    from .web import serve

    goldens = _goldens(args)
    if not list_runs(goldens):
        print(f"no runs in {goldens} — nothing to review")
        return 0
    # The server resolves the run per request, so the page can switch between runs
    # (and see one approved from another window) without being restarted.
    serve(
        goldens,
        run_id=args.run,
        host=args.host,
        port=args.port,
        open_browser=not args.no_open,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tuti", description=__doc__.split("\n")[0])
    p.add_argument(
        "-g",
        "--goldens",
        help=f"goldens directory (default: ${GOLDENS_ENV}, else ./tuti)",
    )
    sub = p.add_subparsers(dest="command", required=True)

    runs = sub.add_parser("runs", help="list pending runs")
    runs.set_defaults(func=cmd_runs)

    review = sub.add_parser("review", help="review pending cases in the terminal")
    review.add_argument("run", nargs="?", help="run id (default: the latest)")
    review.add_argument(
        "--approve",
        nargs="*",
        metavar="KEY",
        help="accept these screens as the goldens (no keys: all of them)",
    )
    review.add_argument(
        "--dismiss",
        nargs="*",
        metavar="KEY",
        help="reject these screens; the goldens stand (no keys: all of them). The run is kept.",
    )
    review.set_defaults(func=cmd_review)

    clean = sub.add_parser("clean", help="delete runs (settled ones by default)")
    clean.add_argument(
        "--all", action="store_true", help="delete pending runs too — unreviewed failures included"
    )
    clean.add_argument("--keep", type=int, metavar="N", help="keep the newest N of what would go")
    clean.add_argument("-n", "--dry-run", action="store_true", help="say what would go, delete nothing")
    clean.add_argument("-y", "--yes", action="store_true", help="do not ask")
    clean.set_defaults(func=cmd_clean)

    web = sub.add_parser("web", help="review pending cases in a browser")
    web.add_argument("run", nargs="?", help="run id (default: the latest)")
    web.add_argument("--host", default="127.0.0.1")
    web.add_argument("--port", type=int, default=8737)
    web.add_argument("--no-open", action="store_true", help="do not open a browser")
    web.set_defaults(func=cmd_web)

    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except FileNotFoundError as e:
        print(f"tuti: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
