# tuti — Terminal Under Test Inspector

Screenshot testing for terminal programs. Drive a TUI in a real terminal,
photograph the screen, and compare it against a golden a human approved.

A TUI is the one kind of program whose output *is* its appearance, and it is
usually tested as if it weren't: assert on a substring, hope the layout holds. A
tuti test drives the real program in a real terminal, takes a **clip** of what it
drew — colour included — and diffs that against the last screen someone looked at
and said yes to.

```python
def test_home_screen(tut):
    tut.send_keys("my-tui")

    tut.expect("home", color=True)
```

`expect` captures the screen, compares it to the golden, and keeps capturing until
they match or the timeout passes. You do not have to name a moment that means
"finished" — the golden already knows what finished looks like. That is what keeps
terminal tests from racing the program they are driving.

The only thing tuti needs installed is **tmux**.

## tuti does not sandbox anything

Test code doesn't sandbox itself — it *gets* sandboxed, by whatever started it. A
CI job's container, a `docker run`, or nothing at all on your laptop. tuti drives
a tmux pane right where your test is already running, so your isolation is
whatever you already use:

```yaml
jobs:
  tui:
    runs-on: ubuntu-latest
    container: my-tui-test-image     # ← the isolation. tuti does nothing.
    steps:
      - run: pytest
```

That is a better guarantee than one tuti could build, because it pins your
program's dependencies too. And it means no docker-in-docker, no container to
boot per test, and no round trip between the test and the terminal it is driving:
they are the same process tree.

**If the program under test lives somewhere else, that needs no abstraction
either** — it is a command you type at a terminal, exactly as you would by hand:

```python
tut.send_keys("docker exec my-container my-tui")
```

What tuti *does* pin is the terminal itself: the geometry you asked for, an
environment containing exactly what you put in it, and none of the machine's
own configuration (the pane never loads anyone's `~/.tmux.conf`). The terminal
a test drives is the same terminal on every machine.

## The terminal is what your code says it is

There are no terminal profiles, themes, or presets in tuti. A terminal is a
size and an environment, both declared in your test, and a golden lives at
exactly the path you wrote — tuti never inserts a path segment for you:

```python
with tuti.start(env={"COLORFGBG": "0;15"}) as tut:      # a light terminal
    tut.send_keys("my-tui")
    tut.expect("light/home", color=True)                 # → tuti/light/home.txt

with tuti.start(env={"NO_COLOR": "1"}) as tut:           # colour off
    tut.send_keys("my-tui")
    tut.expect("no-color/home")                          # → tuti/no-color/home.txt
```

Set whatever your TUI actually reads — `COLORFGBG`, `NO_COLOR`, `TERM`, a flag
of your own — and keep light and dark goldens apart with the key, the same way
you would name any other file.

## A test never writes a golden

If a failing comparison could record its own expectation, the suite would pass
forever and mean nothing. So it can't. A comparison that fails — including the
very first one, where there is **no reference** yet — fails the test with both
screens and a diff.

By default that is *all* it does: **tuti writes nothing to disk** unless you ask,
the same way a test that never clips leaves no screens behind. Turn saving on —
`TUTI_SAVE_RUNS=1`, or `tuti.start(save_runs=True)` — and every failing clip is
also filed as a case in a *run*, the queue a human reviews:

```
$ pytest
E   ClipMismatch: clip 'home' does not match its golden — 94% of the text matches
────────────────────────────── tuti ───────────────────────────────
2 clip(s) need a human: 1 with no reference, 1 changed.
  tuti web               review side by side, approve by checkbox
  tuti review --approve  accept them all
```

Then a person decides:

```bash
tuti runs                    # what's waiting
tuti review                  # golden vs actual, in the terminal
tuti review --approve        # yes — these screens are the goldens now
tuti review --approve home   # yes to this one only
tuti review --dismiss        # no — the screens were wrong, so the goldens stand
tuti web                     # the same, in a browser
```

`tuti web` is the one worth reaching for. Each case sits side by side inside
**terminal chrome at the size the terminal actually was** — 80×24 renders in a
frame 80 columns wide, so a line that overran the real terminal visibly overruns
this one too, instead of quietly wrapping into the page. A checkbox per row,
one button, and a run picker at the top.

Approving is the only thing in tuti that writes a golden.

**A saved run is never silently altered.** Approving marks a case approved;
dismissing marks it dismissed. Neither deletes anything — a rejected screen is
the picture of a bug, and the run is the only record of how it was drawn.
`tuti clean` erases runs, when you say so.

A run directory is plain JSON and JSONL, on purpose. In CI, save runs into the
workspace and keep them however you keep artifacts:

```yaml
- run: pytest
  env:
    TUTI_SAVE_RUNS: "1"
    TUTI_RUNS: ${{ github.workspace }}/.tuti-runs
- uses: actions/upload-artifact@v4
  if: failure()
  with: { name: tuti-runs, path: .tuti-runs }
```

## Watch the terminal go wrong

A failing clip shows you the wreck, not the accident. So tuti records a
`trace.jsonl` for every run: each call it made, each key it sent, and the full
contents of every pane capture, stamped with the millisecond it happened.

`tuti web` replays it. Open a case, hit play, and the test runs again as a video
in its own original timing — every keystroke labelled, every screen as it was
drawn. Scrub to the frame where the layout broke.

## Clipping part of a screen

The whole pane, by default. Two matchers to pin a rectangle — the first anchors
the top-left corner, the second the bottom-right:

```python
clip = tut.clip(bound=[contains("┌"), contains("┘")])
```

Bounds match on the screen's **text**, never on its colour, but the rectangle
they cut keeps the colour inside it. So you can pin one widget and ignore the
chrome around it, and still assert on how the widget looked.

The right edge is **where the bottom-right matcher's match ends**. That is what
lets you pin a sub-region — and it is the easiest thing here to get wrong. Anchor
the corners themselves, as above; a bound like `contains("└───")` that stops short
of the corner cuts the clip short with it.

Matchers read as English: `contains`, `equals`, `regex`, `line_starting_with`,
`line_ending_with`, `all_on_one_line`, `any_of`, `anything`. A bare string means
`contains`. **Every matcher matches ONE line** — `all_on_one_line("Yes", "No")`
wants both words on the same line, not somewhere on the screen; the name is the
warning. Writing your own is one small file in `tuti/matchers/` — the how-to is
in `matchers/base.py`.

## The API

| | |
|---|---|
| `tuti.start(size=(80, 24), env=…, color=…)` | open a terminal under test |
| `tut.resize(x, y)` | set the terminal's size |
| `tut.run(cmd)` | run a command around the terminal, not in it |
| `tut.reset(cwd=None)` | fresh shell, empty screen |
| `tut.send_keys(text)` | type into the pane, then Enter |
| `tut.press("C-c")` | send key names |
| `tut.expect(key, bound=…, color=…)` | wait for the approved screen, and assert it — **use this** |
| `tut.wait_until(m, timeout=3000)` | block until the screen shows it (milliseconds) |
| `tut.clip(bound=None, color=False)` | photograph the pane |
| `clip.compare(key)` | assert it equals the approved golden, once |
| `tut.down()` | close the terminal (the context manager does this for you) |
| `tuti.attach("mysession:0.0")` | look at a pane that already exists — see below |

## Attaching to a terminal you already have

`tuti.attach(target)` points the same API at a pane on **your own tmux server**
— for looking at a live machine, not for portable goldens:

```python
tut = tuti.attach("mysession:0.0")     # any tmux -t target; socket="..." for -L servers
print(tut.clip().text)                  # what that pane shows right now
tut.wait_until("build finished")
```

The pane stays yours, and tuti enforces it: `down()` closes nothing, and
`resize()`/`reset()` raise `NotOurPane` rather than touch a terminal someone is
using. `send_keys` works — but they are real keystrokes into a real session.
Attaching to a pane that does not exist is an error; `attach` never creates
anything.

## Where things live

`TUTI_CWD` anchors relative fixture paths and defaults to **the test file's own
directory**. `TUTI_GOLDENS` says where approved clips live and defaults to
`<TUTI_CWD>/tuti/`. So a test at `tests/test_home.py` reads its fixtures from
`tests/` and its goldens from `tests/tuti/`.

Your project holds **only the goldens** — the approved expectations, which you
commit. Runs are not project files: they are working notes, and they can be large
(a run holds every pane capture of every test). They live under
`~/.tuti_testing/<your-goldens-path>/`, so there is nothing to gitignore and no
way to accidentally commit megabytes of screens. Point `TUTI_RUNS` elsewhere if
you want them somewhere else.

Clean them up when you like:

```bash
tuti clean              # runs nobody is waiting on (all cases approved or dismissed)
tuti clean -n           # dry run
tuti clean --all        # pending runs too — that means unreviewed failures
tuti clean --keep 5     # keep the newest 5
```

## If your tests have side effects, that is yours to contain

tuti drives a terminal on the machine it is running on. A test that types
`rm -rf` at that terminal deletes files — on your laptop, if that is where you ran
it. tuti is not going to stop you, any more than `subprocess` would.

So the isolation is a choice you make, at the level of the whole test run:
`examples/Dockerfile` is an image carrying everything tuti wants (tmux, a UTF-8
locale), and running your suite in it — locally or as a CI
`container:` — is the whole story.

tuti's own tests do not need it: they drive a demo TUI that only draws and reads
keys (`tests/tui/demo.py`), so they touch nothing and run anywhere tmux does.

## Install

tuti is an **experimental project** and is not published to PyPI. Install it
straight from the repository:

```bash
uv add "git+https://github.com/jjmerino/tuti"
```

This pins your project to tuti's `main`. To hold a specific commit or tag instead —
so an experimental change upstream can't move under you — append a ref:

```bash
uv add "git+https://github.com/jjmerino/tuti@<tag-or-commit>"
```

Plain `pip` works the same way:

```bash
pip install "git+https://github.com/jjmerino/tuti"
```

Needs `tmux`. Nothing else.

## License

Apache License 2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).
