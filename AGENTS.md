# Working on tuti

tuti drives a terminal program in a real terminal, clips what it drew, and
compares that against a golden a human approved.

## This is a public repository

Nothing that identifies a machine, a person, or private infrastructure belongs in
this repo — not in code, not in comments, not in tests, not in commit messages.
That means **no home directories or absolute developer paths, no usernames, no
private hostnames or internal project names**, and no fixtures carrying real data.
Example names stay neutral (`myproj`, `demo-0`, `my-tui`).

The same rule applies to what a test *types*. Whatever goes to the pane is ON the
pane, so a clip that catches the command line catches the path with it — and
goldens are the one thing here that gets committed. Launch programs by paths
relative to the suite (`python3 tui/demo.py`), never `sys.executable` or an
absolute path. `test_nothing_tuti_records_carries_a_developer_path` guards it.

Traces and runs keep every keystroke too, but they live in `~/.tuti_testing` and
are never committed — a path in one is untidy, not exposed. Do not confuse the
two; the golden is the artefact that leaves the machine.

## The invariants — break these and tuti stops meaning anything

**A test never writes a golden.** Not on mismatch, not when there is no golden yet
("no reference"). A comparison that records its own expectation makes a suite that
passes forever and asserts nothing. Failing comparisons file a *case* in a *run*;
only `tuti review --approve` / `tuti web` writes a golden, and only because a
person said so. There is deliberately no `--update-goldens` flag.

**By default, nothing is written.** Saving runs is opt-in —
`tuti.start(save_runs=True)` or `TUTI_SAVE_RUNS=1`. Off, a failing compare fails
with a full diff and leaves no file behind, the same way a test that never clips
gets no screens. On, failing clips are filed as cases, the session is traced, and
`tuti web` has a queue. The failure message says which regime it was in, so nobody
is sent to review an empty run. tuti's OWN tests turn saving on
(`tests/conftest.py`), because the run lifecycle is what half of them test.

**A saved run is never silently altered.** Approving marks a case `approved`;
dismissing marks it `dismissed`. Neither deletes anything — a run holds
`trace.jsonl`, the record of how a screen came to be, worth most right after
someone has ruled on it. Only `tuti clean` erases a run, only when asked. The
run directory is plain JSON/JSONL, deliberately: in CI, point `TUTI_RUNS` at a
workspace path and archive it as an artifact, or have a sidecar tail it —
backup is the reader's business, not tuti's.

**Runs do not live in the user's project.** The project holds the goldens, which
are committed; runs are working notes holding every pane capture of every test,
and they go to `~/.tuti_testing/<slug-of-goldens-path>/` (`TUTI_RUNS` overrides).
So there is nothing for a project to gitignore. Anything that writes run data goes
through `runs.runs_root()` — never `goldens_dir / something`. tuti's OWN tests
must point `TUTI_RUNS` at a tmp dir (`tests/conftest.py` does), or running them
litters the developer's home.

**tmux is the only program tuti may run**, and `dependencies` stays empty. There is
no unit test policing this, on purpose: a test that parses tuti's command strings
would only assert an implementation detail, and the property that matters is not
"the strings contain no docker" but "tuti works on a machine that has only tmux".
The one thing that can prove that is running the suite on such a machine — a CI job
on a minimal image, not an assertion. If you add a system dependency, you will know,
because everything will start failing there.

This is what makes the no-sandbox design honest. Test code gets sandboxed by
whatever runs it — a CI container, a `docker run`, nothing. tuti drives tmux where
the test already is. The moment it shells out to *create* an environment,
`pip install tuti && pytest` stops working on a machine that has only tmux, and CI
is back to docker-in-docker. Reaching a program in another container is not tuti's
problem either — it is a string the user types:
`tut.send_keys("docker exec box my-tui")`.

**Do not make the user name the moment.** `expect(key)` captures, compares against
the golden, and keeps capturing until it matches or the deadline passes. That one
primitive kills both races this project has actually suffered: waiting on a string
your own keystrokes put on screen (it matches instantly — the pane contains what you
typed), and a golden that flickers on whether the shell prompt had redrawn. The
golden already describes the finished screen; use it as the wait condition. Reach for
`wait_until` only when there is no golden to wait for.

**A wait that gives up must say so.** `wait_until_settled` used to time out and
`return self` as though it had worked, so the test clipped a moving screen and failed
three lines later on a mismatch nobody could explain. It raises `NeverSettled` now.
Any future wait does the same.

**tuti gets its own tmux server AND its own (empty) config** (`tmux -f /dev/null
-L tuti-<pid>-<n>`), never the user's. On the shared socket, parallel tests typed
into one pane, two projects collided, `down()` would kill a developer's session
that happened to be called `tuti`, and the window inherited the size of whatever
client was attached — which is why clips silently came out 191x51 instead of
80x24. `down()` is `kill-server`, and that is only safe because the server is
ours. The `-f /dev/null` is not optional either: a private socket still reads the
developer's `~/.tmux.conf`, and one `pane-border-status top` in it costs every
pane a row — see the fourth lie below.

**Attached panes are looked at, never managed.** `tuti.attach(target)` drives a
pane on the USER'S tmux server, so ownership inverts: `down()` closes nothing,
`resize`/`reset` raise `NotOurPane`, and nothing is pinned — the pane has the
user's size and config, which is the point. Attach never creates a pane; a
missing target is an error. Any future method on `Attached` must answer one
question first: would this change a terminal a person is using?

**The terminal is whatever the test declares, and nothing else.** No profiles, no
themes, no preset light/dark terminals: a terminal is a ``size`` and an ``env``,
both written in the user's code, and a golden lives at exactly the key the user
wrote (`compare("light/home")` → `<goldens>/light/home.txt`). tuti never invents
a path segment or an environment variable. A user who wants a light terminal sets
`env={"COLORFGBG": "0;15"}` and names their goldens accordingly. tmux settings
tuti does apply (`status off`, bells off, escape-time) exist only to make the pane
a plain terminal of exactly the requested size — never to style it.

**Matchers match ONE line, and live one per file.** The line is the unit because a
matcher doubles as a coordinate (a row and a column span) for bounds. The name
must carry the semantics — `all_on_one_line`, not `all_of`, because "all of these
somewhere on screen" is what the reader would otherwise assume. New matchers are
one small file in `matchers/`; the contract and a worked example are in
`matchers/base.py`.

**Capture once.** `_capture` always uses `tmux capture-pane -e`, so a single read
serves matching (strip it), clips (keep the colour), and the trace (a colour
frame). Reading twice for text-and-colour would double the work.

**A diff of a TUI is not a diff of its text.** A button that stops being red still
says "Delete". `web._diff_marks` compares the styling of every cell whose character
did not change, or a colour regression is drawn as two identical-looking screens
and the reviewer approves it blind. The whole reason clips carry SGR is that the
rendering IS the thing under test; a review that only diffs words throws that away
at the last step.

## Shape

```
session.py    Tut — the terminal: type, wait, clip. Owns the tmux pane.
shell.py      runs a command where the test is running. Plain subprocess; no policy.
clip.py       a clip and its comparison. Files a case; never writes a golden.
runs.py       runs and cases — the queue waiting on a human. The only writer of goldens.
matchers/     what to look for on a screen, in English. One matcher per file;
              the contract for writing a new one is in matchers/base.py.
ansi.py       reading a screen that has colour in it: cells, slicing, HTML.
trace.py      every call and every pane, as JSONL, with timing. The replay.
web.py        the review UI: side by side, terminal chrome, checkboxes, replay.
cli.py        the tuti command.
plugin.py     the pytest fixture, and one run per session.
```

`tests/` has two halves. Most of it takes screens apart without opening one —
matching, bounding, ANSI, the golden lifecycle — and runs in milliseconds. Then
`test_terminal_e2e.py` opens a real tmux pane and drives `tests/tui/demo.py`, a
toy TUI that ships with the tests: it is the only place tuti's promise (a clip is
what the terminal actually drew) is tested rather than asserted. The demo depends
on nothing and touches nothing, so the whole suite still runs anywhere tmux does.

tuti tests tuti. It does not test anybody else's program, and nothing in this repo
may depend on another project to run its own suite.

`cli`/`plugin` never import `web` at module level (the CLI must start without it).
All policy lives in `runs.py`; `shell.py` stays mechanical — it runs a command and
reports what happened, and knows nothing about goldens, terminals, or tests.

## tmux will lie to you, in five specific ways

Every one of these shipped, and every one was invisible until a real terminal
proved otherwise. If you touch the driving path, re-read them.

**`new-session -x/-y` does not set the size.** tmux's default policy sizes a window
to the *latest attached client*, so a tmux server already running on the machine
hands your new session ITS client's size and the flags are quietly ignored. You
get 191x51 instead of 80x24, every clip is laid out against somebody else's
window, and nothing warns you. `window-size manual` must be set AND an explicit
`resize-window` issued — the option alone is too late, the window already exists.

**A private socket is not a private config.** `tmux -L <socket>` starts a fresh
server — which still reads the developer's `~/.tmux.conf`. One machine had
`pane-border-status top` there, and every pane on tuti's "private" server came up
one row short (`pane_top` was 1): a 30-row terminal handed the TUI 29 rows, and
the suite failed only on that machine. `-f /dev/null` on every tmux call is what
makes the terminal the same terminal everywhere. Also in this family: the status
bar eats a row while it is visible, so `status off` must come BEFORE
`resize-window`, or the pane ends up one short of the size the test asked for
(`test_the_status_bar_is_off_before_the_window_is_sized` pins both).

**`display-message -t <missing-target>` exits 0.** It prints "can't find pane"
to stderr and reports success anyway (tmux 3.5a), so an exit-code check on a
probe passes for a pane that does not exist. `Attached` judges the probe by its
OUTPUT — a real pane has a width and a height — not by the code.

**Raw mode turns off newline translation.** A TUI that calls `tty.setraw()` must
emit `\r\n`; a bare `\n` drops a line without returning to column 0 and the whole
screen draws diagonally. `tests/tui/demo.py` does this right — copy it.

## Bounds have one sharp edge

`clip(bound=[top_left, bottom_right])` cuts a rectangle. The right edge is where
the **bottom-right matcher's match ends** — so a bound that stops short of the
corner cuts the clip short. That is deliberate (it is how a sub-region is pinned),
and it is the single easiest thing to get wrong. Anchor real corners:
`bound=[contains("╭"), contains("╯")]`, not `bound=[contains("╭"), contains("some
text below the box")]`.

## Working on it

```bash
uv sync                       # uv, always. not pip, not conda.
uv run pytest tests/          # everything; needs only tmux
uv build --wheel              # then install the WHEEL somewhere clean and boot it
                              #   ("clean" = the session scratchpad or a dabs node —
                              #    never a loose dir in $HOME or ~/Development)
```

A change to the driving path (tmux, capture, waiting) is not proven by the
screen-parsing tests. Drive the demo TUI and show what it printed.

**NEVER FORCE PUSH.** A pushed branch is shared history — to fix or update it, add
a commit or merge `main` in. Amend only what has never left your machine. There is
no `git push -f` here, not on a feature branch, not on your own PR, not ever.

**Install the wheel before believing it works.** tuti ships from a `src/` layout,
so a test run imports from `./src` — where every module resolves whether or not the
wheel would have bundled it. The wheel is built from
`[tool.hatch.build.targets.wheel]` (`packages = ["src/tuti"]`), and what it carries
is not the same set of files as the source tree: a non-`.py` asset that isn't
declared, or a wrong `packages` entry, is present on disk yet absent from the wheel,
and that gap is invisible until someone installs the built package instead of
running from the tree. Build the wheel,
install it somewhere clean, and `import tuti` there — that is the only run that
exercises the package as a user gets it, and nothing in the repo will catch a
packaging bug for you.
