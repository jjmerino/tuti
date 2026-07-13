"""The review UI: every pending case side by side, and a checkbox to accept it.

Reviewing a TUI in a terminal has a chicken-and-egg problem — the diff is drawn
in the very medium it is about, and a light-mode screen printed into a dark
terminal is a lie. So the same run is served as a page, where each rendering sits
on the background it was drawn for, and approving is a checkbox.

Served from the standard library and on the loopback interface: it is a local
review tool, not a service.
"""

from __future__ import annotations

import difflib
import json
import threading
import webbrowser
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

from . import ansi
from .clip import NO_REFERENCE
from .runs import Run, golden_path, list_runs

#: The canvas a clip is shown on. Dark, like most terminals; a light rendering
#: still carries its own SGR background colours, which paint over this.
_CANVAS = ("#0e0e10", "#e5e5e5")


def _diff_marks(golden: str, actual: str) -> tuple[dict, dict, list[int], list[int]]:
    """Where the two screens differ — by line, and by column within a line.

    Two terminals side by side are almost impossible to compare by eye; that is
    the whole problem. So the diff is computed and drawn ON the screens: lines
    that moved are tinted, and inside a changed line the exact characters that
    moved are marked. The reviewer is shown the difference, not asked to find it.
    """
    g_lines = ansi.strip(golden).split("\n")
    a_lines = ansi.strip(actual).split("\n")

    g_marks: dict[int, frozenset[int]] = {}
    a_marks: dict[int, frozenset[int]] = {}
    g_rows: list[int] = []
    a_rows: list[int] = []

    sm = difflib.SequenceMatcher(None, g_lines, a_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            # The words are the same — but a TUI can change entirely without its
            # words changing. A button that stops being red still says "Delete".
            # Compare the STYLING of each cell too, or a colour regression is
            # shown as two identical-looking screens and the reviewer is left to
            # spot it by eye, which is the thing this whole panel exists to avoid.
            for k in range(i2 - i1):
                gi, aj = i1 + k, j1 + k
                cols = _restyled(golden.split("\n")[gi], actual.split("\n")[aj])
                if cols:
                    g_marks[gi] = a_marks[aj] = cols
                    g_rows.append(gi)
                    a_rows.append(aj)
            continue
        if tag == "replace":
            # Pair the replaced lines up so the change can be shown per character.
            for k in range(max(i2 - i1, j2 - j1)):
                gi, aj = i1 + k, j1 + k
                g_line = g_lines[gi] if gi < i2 else ""
                a_line = a_lines[aj] if aj < j2 else ""
                gc, ac = _changed_cols(g_line, a_line)
                if gi < i2:
                    g_marks[gi], _ = gc, g_rows.append(gi)
                if aj < j2:
                    a_marks[aj], _ = ac, a_rows.append(aj)
        elif tag == "delete":
            for gi in range(i1, i2):
                g_marks[gi] = frozenset(range(len(g_lines[gi])))
                g_rows.append(gi)
        elif tag == "insert":
            for aj in range(j1, j2):
                a_marks[aj] = frozenset(range(len(a_lines[aj])))
                a_rows.append(aj)

    return g_marks, a_marks, g_rows, a_rows


def _restyled(golden_line: str, actual_line: str) -> frozenset[int]:
    """Columns whose STYLING changed, where the character did not."""
    g, a = ansi.to_cells(golden_line), ansi.to_cells(actual_line)
    return frozenset(
        i for i in range(min(len(g), len(a)))
        if g[i].char == a[i].char and g[i].sgr != a[i].sgr
    )


def _changed_cols(a: str, b: str) -> tuple[frozenset[int], frozenset[int]]:
    """The columns that differ between two lines, on each side."""
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    ac, bc = set(), set()
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        ac.update(range(i1, i2))
        bc.update(range(j1, j2))
    return frozenset(ac), frozenset(bc)


def _window(body: str, case, title: str, *, classes: str = "", badge: str = "") -> str:
    """A clip inside terminal chrome, at the size the terminal actually was.

    A screen shown at whatever width the browser felt like is a screen you cannot
    judge: most of what a TUI gets wrong is whether it FITS. So the window is
    pinned to the case's real columns and rows, and a line that overran 80 columns
    visibly overruns the frame instead of quietly wrapping into the page.
    """
    bg, fg = _CANVAS
    cols = case.cols or 80
    rows = case.rows or 24
    size = f"{cols}×{rows}" if case.cols else "size unknown"
    return f"""
            <div class="term {classes}" style="--cols:{cols}; --rows:{rows}; --bg:{bg}; --fg:{fg}">
              <div class="bar">
                <span class="dot r"></span><span class="dot y"></span><span class="dot g"></span>
                <span class="title">{escape(title)} — {escape(size)}</span>
                {badge}
              </div>
              <pre class="screen">{body}</pre>
            </div>"""


def _screen(
    text: str,
    case,
    title: str,
    color: bool,
    empty: Optional[str] = None,
    marks: Optional[dict] = None,
    rows: Optional[list[int]] = None,
) -> str:
    if not text:
        return f'<div class="empty">{escape(empty or "(nothing)")}</div>'
    # Rendered through the ANSI layer either way: it is what knows how to mark a
    # column without trampling the colour already on it.
    body = ansi.to_html(text, marks or {})
    n = len(rows or [])
    side = "actual" if title == "actual" else "golden"
    badge = f'<span class="changes" data-rows="{escape(json.dumps(sorted(set(rows or []))))}">{n} changed line(s)</span>' if n else ""
    return _window(body, case, title, classes=side, badge=badge)


def _replay(case, frames: dict[str, list[dict]]) -> str:
    """The test that produced this case, as frames the page can scrub through."""
    events = frames.get(case.test or "", [])
    if not events:
        return ""

    # The trace stamps every event from the moment the BOX opened, so a test that
    # ran forty seconds in starts at 40000 ms — a number about the run, not about
    # the test. Rebase on the test's own first frame: a replay is about the test.
    origin = events[0]["t"]
    payload = [
        {
            "t": e["t"] - origin,
            "op": e["op"],
            "label": _label(e),
            "html": ansi.to_html(e["screen"]) if e.get("op") == "capture" else None,
        }
        for e in events
    ]
    took = _took(payload[-1]["t"])
    data = escape(json.dumps(payload), quote=True)
    return f"""
          <details class="replay">
            <summary>replay this test — {len(payload)} frame(s), {escape(took)}</summary>
            <div class="player" data-frames="{data}">
              <div class="controls">
                <button class="play">▶ play</button>
                <input class="scrub" type="range" min="0" max="{len(payload) - 1}" value="0">
                <span class="stamp">0 ms</span>
              </div>
              <div class="act"></div>
              {_window('', case, "replay", classes="frame-window")}
            </div>
          </details>"""


def _took(ms: int) -> str:
    return f"{ms} ms" if ms < 1000 else f"{ms / 1000:.1f}s"


def _label(event: dict) -> str:
    op = event.get("op")
    if op == "send_keys":
        return f"typed: {event.get('keys', '')}"
    if op == "press":
        return "pressed: " + " ".join(event.get("keys") or [])
    if op == "run":
        return f"ran in the box: {event.get('command', '')}"
    if op == "resize":
        return f"resized to {event.get('x')}×{event.get('y')}"
    if op == "reset":
        return "fresh shell, empty screen"
    if op == "expect":
        return f"waiting for the screen approved as {event.get('key')!r}"
    return "screen"


def _picker(run: Run, runs: list) -> str:
    options = []
    for r in reversed(runs):
        left = len(r.pending)
        note = f"{left} pending" if left else "all approved"
        sel = " selected" if r.id == run.id else ""
        options.append(f'<option value="{escape(r.id)}"{sel}>{escape(r.id)} — {note}</option>')
    return (
        '<label class="picker">run '
        f'<select id="run">{"".join(options)}</select></label>'
    )


def _reference(case, goldens: Path) -> str:
    """The golden as it stands NOW, not as it stood when the case was filed.

    A case records what it compared against, which for a brand-new key is nothing.
    Once somebody approves it, a golden exists — and the review should show it,
    or an approved case would go on claiming it has no reference for ever.
    """
    path = golden_path(goldens, case.key)
    if path.exists():
        return path.read_text().rstrip("\n")
    return case.golden


def page(run: Run, runs: list) -> str:
    frames = run.frames()
    total = _took(run.duration_ms())
    rows = []
    for case in run.cases:
        if case.approved:
            label = "approved"
        elif case.dismissed:
            label = "dismissed"
        elif case.is_new:
            label = NO_REFERENCE
        else:
            label = f"{case.similarity:.0f}% of the text matches"
        test = f'<div class="test">{escape(case.test)}</div>' if case.test else ""
        ref = _reference(case, run.goldens_dir)
        g_marks, a_marks, g_rows, a_rows = _diff_marks(ref, case.actual)
        golden = _screen(ref, case, "golden", case.color, empty=NO_REFERENCE, marks=g_marks, rows=g_rows)
        actual = _screen(case.actual, case, "actual", case.color, marks=a_marks, rows=a_rows)
        rows.append(
            f"""
        <section class="case{' done' if case.settled else ''}" data-key="{escape(case.key)}">
          <header>
            <label class="pick">
              <input type="checkbox" class="approve" value="{escape(case.key)}"
                     {'disabled' if case.settled else ''}>
              <span class="key">{escape(case.key)}</span>
            </label>
            <span class="status {'ok' if case.approved else 'gone' if case.dismissed else 'new' if case.is_new else 'diff'}">{escape(label)}</span>
          </header>
          {test}
          <div class="pair{' wide' if case.cols > 90 else ''}">
            <div class="side">{golden}</div>
            <div class="side">{actual}</div>
          </div>
          {_replay(case, frames)}
        </section>"""
        )

    return f"""<!doctype html>
<meta charset="utf-8">
<title>tuti — review {escape(run.id)}</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ font: 14px/1.5 ui-sans-serif, system-ui, sans-serif; margin: 0; padding: 24px 32px 96px;
         background: Canvas; color: CanvasText; }}
  h1 {{ font-size: 18px; margin: 0 0 4px; }}
  .sub {{ opacity: .6; margin-bottom: 24px; }}
  .case {{ border: 1px solid color-mix(in srgb, CanvasText 15%, transparent);
           border-radius: 10px; margin-bottom: 20px; overflow: hidden; }}
  .case header {{ display: flex; align-items: center; gap: 12px; padding: 10px 14px;
                  background: color-mix(in srgb, CanvasText 5%, transparent); }}
  .pick {{ display: flex; align-items: center; gap: 8px; cursor: pointer; }}
  .key {{ font-family: ui-monospace, monospace; font-weight: 600; }}
  .term {{ font-family: ui-monospace, monospace; font-size: 12px; padding: 2px 8px; border-radius: 999px;
           background: color-mix(in srgb, CanvasText 12%, transparent); }}
  .status {{ margin-left: auto; font-size: 12px; }}
  .status.new {{ color: #b26b00; }}
  .status.diff {{ color: #c0392b; }}
  .status.ok {{ color: #2f7d32; }}
  .status.gone {{ opacity: .6; }}
  .case.done {{ opacity: .55; }}
  .picker select {{ font: inherit; padding: 2px 6px; border-radius: 6px; }}
  .test {{ font-family: ui-monospace, monospace; font-size: 11px; opacity: .5; padding: 6px 14px 0; }}
  .pair {{ display: grid; grid-template-columns: 1fr 1fr; gap: 14px; padding: 14px;
           align-items: start; }}
  /* A wide terminal has no business being squeezed into half the page: side by
     side stops being a comparison once both sides are cropped. Past ~90 columns
     the two screens stack instead, each at its true width. */
  .pair.wide {{ grid-template-columns: 1fr; }}
  /* The side scrolls, not the window. The window IS the terminal — cropping it
     would hide exactly the overrun a reviewer is looking for. */
  .side {{ overflow-x: auto; padding-bottom: 4px; }}

  /* The terminal window. Its width is --cols characters of the very font the
     screen is drawn in, so the frame is the terminal: text that did not fit in
     the real terminal does not fit in here either. */
  .term {{ --fs: 11px;
          font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: var(--fs);
          border-radius: 8px; overflow: hidden;
          /* exactly --cols characters of this font, plus the padding: the frame
             is the terminal, so text that overran 120 columns overruns it here */
          width: calc(var(--cols) * 1ch + 24px);
          border: 1px solid color-mix(in srgb, CanvasText 20%, transparent);
          box-shadow: 0 6px 22px rgba(0,0,0,.28); }}
  .bar {{ display: flex; align-items: center; gap: 6px; padding: 7px 10px;
          background: color-mix(in srgb, CanvasText 12%, Canvas);
          border-bottom: 1px solid color-mix(in srgb, CanvasText 15%, transparent); }}
  .dot {{ width: 10px; height: 10px; border-radius: 50%; flex: none; }}
  .dot.r {{ background: #ff5f57; }} .dot.y {{ background: #febc2e; }} .dot.g {{ background: #28c840; }}
  .title {{ margin-left: 6px; font-size: 10px; opacity: .65; white-space: nowrap;
            overflow: hidden; text-overflow: ellipsis; }}
  .changes {{ margin-left: auto; font-size: 10px; font-weight: 600; white-space: nowrap;
              padding: 2px 8px; border-radius: 999px; cursor: pointer;
              background: #c0392b; color: #fff; }}

  /* The difference, drawn ON the screen. A changed line is tinted across its full
     width; inside it, the characters that actually moved are marked. Colour is
     carried by a translucent overlay rather than a solid fill, so the terminal's
     own colours still show through underneath — the point is to compare
     renderings, not to hide them behind a diff. */
  mark.chg {{ background: rgba(255, 92, 92, .38); color: inherit; border-radius: 2px;
              box-shadow: 0 0 0 1px rgba(255, 92, 92, .5); }}
  .term.actual mark.chg {{ background: rgba(64, 200, 100, .38);
                           box-shadow: 0 0 0 1px rgba(64, 200, 100, .55); }}
  .term.actual .changes {{ background: #2f7d32; }}
  .term .screen {{ background: var(--bg); color: var(--fg); margin: 0; padding: 10px 12px;
                   line-height: 1.35; white-space: pre; overflow: visible; }}
  .frame-window .screen {{ min-height: calc(var(--rows) * 1.35em); }}
  .side h3 {{ font-size: 11px; text-transform: uppercase; letter-spacing: .08em;
              opacity: .55; margin: 0 0 6px; }}
  .empty {{ padding: 12px; border-radius: 6px; font-style: italic; opacity: .5;
            border: 1px dashed color-mix(in srgb, CanvasText 25%, transparent); }}
  .replay {{ border-top: 1px solid color-mix(in srgb, CanvasText 12%, transparent); }}
  .replay summary {{ padding: 10px 14px; cursor: pointer; font-size: 12px; opacity: .7;
                     user-select: none; }}
  .player {{ padding: 0 14px 14px; overflow-x: auto; }}
  .controls {{ display: flex; align-items: center; gap: 10px; margin-bottom: 8px; }}
  .controls .scrub {{ flex: 1; }}
  .stamp {{ font-family: ui-monospace, monospace; font-size: 11px; opacity: .6;
            min-width: 72px; text-align: right; }}
  .act {{ font-family: ui-monospace, monospace; font-size: 11px; margin-bottom: 6px;
          min-height: 1.4em; opacity: .8; }}

  footer {{ position: fixed; left: 0; right: 0; bottom: 0; display: flex; gap: 12px; align-items: center;
            padding: 12px 32px; background: Canvas;
            border-top: 1px solid color-mix(in srgb, CanvasText 15%, transparent); }}
  button {{ font: inherit; padding: 8px 16px; border-radius: 8px; cursor: pointer;
            border: 1px solid color-mix(in srgb, CanvasText 25%, transparent); background: Canvas;
            color: CanvasText; }}
  button.primary {{ background: #2f7d32; border-color: #2f7d32; color: #fff; font-weight: 600; }}
  button:disabled {{ opacity: .45; cursor: default; }}
  #said {{ margin-left: auto; opacity: .7; }}
</style>

<h1>tuti — review</h1>
<div class="sub">
  {_picker(run, runs)}
  · {len(run.pending)} pending of {len(run.cases)} case(s)
  · whole run took {escape(total)}
  · goldens in <code>{escape(str(run.goldens_dir))}</code>
</div>

{''.join(rows)}

<footer>
  <button id="all">select all</button>
  <button id="none">select none</button>
  <button id="go" class="primary" disabled>approve selected</button>
  <span id="said"></span>
</footer>

<script>
  // Clicking "N changed lines" jumps to the first one. Two 70-row terminals do
  // not fit on a screen, and a difference you have to hunt for is a difference
  // you will miss.
  document.querySelectorAll('.changes').forEach(badge => {{
    badge.onclick = () => {{
      const pre = badge.closest('.term').querySelector('.screen');
      const first = pre.querySelector('mark.chg');
      if (first) first.scrollIntoView({{ block: 'center', behavior: 'smooth' }});
    }};
  }});

  // The picker just navigates: the server reads the run off disk per request, so
  // a run approved from the CLI in another window shows up on the next load
  // rather than being served from a stale copy held in memory.
  document.getElementById('run').onchange = e => {{
    location.search = '?run=' + encodeURIComponent(e.target.value);
  }};

  // ---- replay: the test as frames, scrubbed or played back in its own timing.
  //
  // The trace kept the millisecond each frame happened at, so playback waits the
  // gap that actually elapsed. A screen that took two seconds to draw takes two
  // seconds here, which is the whole reason to watch it rather than read it.
  document.querySelectorAll('.player').forEach(player => {{
    const frames = JSON.parse(player.dataset.frames);
    const scrub = player.querySelector('.scrub');
    const stamp = player.querySelector('.stamp');
    const act = player.querySelector('.act');
    const frame = player.querySelector('.frame-window .screen');
    const play = player.querySelector('.play');
    let timer = null;

    // A frame that is not a capture (a keystroke) has no screen of its own — it
    // is shown over the last screen there was, which is what the user saw.
    const screenAt = i => {{
      for (let j = i; j >= 0; j--) if (frames[j].html !== null) return frames[j].html;
      return '';
    }};

    const show = i => {{
      const f = frames[i];
      scrub.value = i;
      stamp.textContent = `${{f.t}} ms`;
      act.textContent = f.op === 'capture' ? '' : `▸ ${{f.label}}`;
      frame.innerHTML = screenAt(i);
    }};

    const stop = () => {{ clearTimeout(timer); timer = null; play.textContent = '▶ play'; }};

    const step = i => {{
      show(i);
      if (i >= frames.length - 1) return stop();
      const gap = Math.min(frames[i + 1].t - frames[i].t, 2000);
      timer = setTimeout(() => step(i + 1), gap);
    }};

    play.onclick = () => {{
      if (timer) return stop();
      play.textContent = '⏸ pause';
      step(Number(scrub.value) >= frames.length - 1 ? 0 : Number(scrub.value));
    }};
    scrub.oninput = () => {{ stop(); show(Number(scrub.value)); }};
    show(0);
  }});

  const boxes = () => [...document.querySelectorAll('.approve')];
  const picked = () => boxes().filter(b => b.checked).map(b => b.value);
  const go = document.getElementById('go');
  const said = document.getElementById('said');

  const sync = () => {{
    const n = picked().length;
    go.disabled = n === 0;
    go.textContent = n ? `approve ${{n}} selected` : 'approve selected';
  }};

  document.addEventListener('change', e => {{ if (e.target.classList.contains('approve')) sync(); }});
  document.getElementById('all').onclick = () => {{ boxes().forEach(b => b.checked = true); sync(); }};
  document.getElementById('none').onclick = () => {{ boxes().forEach(b => b.checked = false); sync(); }};

  go.onclick = async () => {{
    const keys = picked();
    go.disabled = true;
    said.textContent = 'writing goldens…';
    const res = await fetch('/approve', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ keys, run: document.getElementById('run').value }}),
    }});
    const out = await res.json();
    if (!res.ok) {{ said.textContent = out.error || 'failed'; sync(); return; }}
    // The case stays on the page, now marked approved: a run is a record, and a
    // record you delete from the moment you agree with it is not a record.
    out.approved.forEach(k => {{
      const el = document.querySelector(`.case[data-key="${{CSS.escape(k)}}"]`);
      if (!el) return;
      el.classList.add('done');
      const box = el.querySelector('.approve');
      box.checked = false; box.disabled = true;
      const st = el.querySelector('.status');
      st.textContent = 'approved'; st.className = 'status ok';
    }});
    said.textContent = `approved ${{out.approved.length}} — ${{out.remaining}} still pending`;
    sync();
  }};
</script>
"""


class _Handler(BaseHTTPRequestHandler):
    goldens: Path

    def log_message(self, *a) -> None:  # the CLI says what matters; the access log does not
        pass

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _runs(self) -> list:
        return list_runs(self.goldens)

    def _resolve(self, run_id: Optional[str]) -> Optional[Run]:
        """The run to show: the one asked for, else the latest that still needs a person,
        else simply the latest."""
        runs = self._runs()
        if not runs:
            return None
        if run_id:
            for r in runs:
                if r.id == run_id:
                    return r
            return None
        for r in reversed(runs):
            if r.pending:
                return r
        return runs[-1]

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path not in ("/", "/index.html"):
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return

        wanted = parse_qs(parsed.query).get("run", [None])[0]
        run = self._resolve(wanted)
        if run is None:
            body = f"<h1>tuti</h1><p>no runs in {escape(str(self.goldens))}</p>"
            self._send(200, body.encode(), "text/html; charset=utf-8")
            return
        self._send(200, page(run, self._runs()).encode(), "text/html; charset=utf-8")

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/approve":
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return

        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._send(400, b'{"error":"bad json"}', "application/json")
            return

        # Re-read the run from disk rather than trusting a copy held since boot:
        # the CLI may have approved something in another window, and the page must
        # not undo it.
        run = self._resolve(body.get("run"))
        if run is None:
            self._send(404, b'{"error":"no such run"}', "application/json")
            return

        approved = run.approve(list(body.get("keys") or []))
        for key in approved:
            print(f"tuti: approved {key} → {run.goldens_dir / key}.txt")
        payload = {"approved": approved, "remaining": len(run.pending)}
        self._send(200, json.dumps(payload).encode(), "application/json")


def serve(
    goldens: Path,
    *,
    run_id: Optional[str] = None,
    host: str = "127.0.0.1",
    port: int = 8737,
    open_browser: bool = True,
) -> None:
    handler = type("Handler", (_Handler,), {"goldens": Path(goldens)})
    server = HTTPServer((host, port), handler)
    query = f"?run={run_id}" if run_id else ""
    url = f"http://{host}:{port}/{query}"
    print(f"tuti: reviewing {goldens} at {url}")
    print("tuti: pick a run from the page; approve with the checkboxes; ctrl-c when done")
    if open_browser:
        threading.Timer(0.3, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
