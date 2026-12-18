#!/usr/bin/env python3
# Author: Samuel Ahuno
# Date: 2026-12-13
# Purpose: Open interactive figures in a headless browser and measure whether
#          their labels fit: overlaps, text leaving the figure, cut-short
#          titles, labels on other marks, colours without a legend.
"""Fit check for lab-figure-format interactive figures (layer A, measured).

The figure page records the position and size of every piece of text it draws.
This command opens the page in headless Firefox inside a frame of a chosen
size, the way a manuscript page embeds it, asks the figure for that record and
prints each problem in plain words: what, in which panel, by how many pixels.

Input is one or more figure HTML files, or a manuscript page that carries its
figures in ``window.INTERACTIVE_FIGS``.

Example::

    python3 fit_check.py figures/html/volcano.html
    python3 fit_check.py manuscript.html --export-png out/ --json out/fit.json

Exit status: 0 no findings, 1 findings, 2 a figure could not be measured,
3 not checked (no browser on this machine). Python standard library only.
"""

from __future__ import annotations

import argparse
import base64
import datetime as _dt
import json
import logging
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

__version__ = "0.1.0"

LOG = logging.getLogger("fit_check")

# 860 x 720 is the frame a one-file manuscript gives a figure; 420 is a phone.
DEFAULT_SIZES = ((860, 720), (420, 720))
DEFAULT_THEMES = ("light", "dark")
FINDING_KINDS = ("text-overlap", "figure-edge", "panel-edge", "cut-short", "label-over-mark", "no-legend", "low-contrast", "label-far",
                 "small-in-bar", "small-in-cell")


class BrowserUnavailable(RuntimeError):
    """No headless browser here: the figures were NOT checked."""


class _Marionette:
    """Smallest possible client for Firefox's remote-control port."""

    def __init__(self, port: int, timeout: float = 60.0):
        deadline = time.time() + timeout
        while True:
            try:
                self.sock = socket.create_connection(("127.0.0.1", port), timeout=120)
                break
            except OSError:
                if time.time() > deadline:
                    raise
                time.sleep(0.4)
        self.buf = b""
        self.mid = 0
        self._read()  # greeting

    def _read(self):
        while b":" not in self.buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("browser closed the connection")
            self.buf += chunk
        head, _, rest = self.buf.partition(b":")
        need = int(head)
        while len(rest) < need:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                raise RuntimeError("browser closed the connection")
            rest += chunk
        self.buf = rest[need:]
        return json.loads(rest[:need].decode("utf-8"))

    def cmd(self, name: str, params: dict | None = None):
        self.mid += 1
        body = json.dumps([0, self.mid, name, params or {}]).encode("utf-8")
        self.sock.sendall(str(len(body)).encode() + b":" + body)
        _, _, err, res = self._read()
        if err:
            raise RuntimeError(f"{name}: {err}")
        return res.get("value", res) if isinstance(res, dict) else res

    def js(self, script: str, args=None):
        return self.cmd("WebDriver:ExecuteScript", {"script": script, "args": args or []})


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def load_figures(path: str | os.PathLike) -> dict[str, str]:
    """Return ``{name: figure_html}`` for a figure file or a manuscript page.

    Parameters: ``path`` -- a figure HTML written by ``save_figure`` or a page
    holding ``window.INTERACTIVE_FIGS = {...}``.
    Returns: an ordered dict; a plain figure file gives one entry named by its stem.

    Example::

        load_figures("figures/html/volcano.html")   # {"volcano": "<!DOCTYPE html>..."}
    """
    text = Path(path).read_text(encoding="utf-8")
    m = re.search(r"INTERACTIVE_FIGS\s*=\s*", text)
    if m:
        figs, _ = json.JSONDecoder().raw_decode(text, m.end())
        return {str(k): str(v) for k, v in figs.items() if v}
    return {Path(path).stem: text}


_HOST = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>fit check host</title>
<style>html,body{margin:0;padding:0;background:#fff}iframe{border:0;display:block}</style>
</head><body>
<iframe id="fig" style="width:__W__px;height:__H__px"></iframe>
<script id="payload" type="application/json">__PAYLOAD__</script>
<script>
document.getElementById('fig').srcdoc = JSON.parse(document.getElementById('payload').textContent);
</script>
</body></html>
"""

_JS_READY = """
const w = document.getElementById('fig').contentWindow;
const api = w && w.__LAB_FIGURE__;
if (!api) return 'loading';
if (typeof api.fitReport !== 'function') return 'old';
return api.isReady() ? 'ready' : 'loading';
"""

_JS_MEASURE = """
const fr = document.getElementById('fig');
fr.style.width = arguments[0] + 'px';
fr.style.height = arguments[1] + 'px';
void fr.offsetWidth;
const w = fr.contentWindow;
w.dispatchEvent(new w.Event('resize'));
w.__LAB_FIGURE__.setTheme(arguments[2]);
const rep = w.__LAB_FIGURE__.fitReport();
rep.frame = [arguments[0], arguments[1]];
return JSON.stringify(rep);
"""

_JS_EXPORT = """
const api = document.getElementById('fig').contentWindow.__LAB_FIGURE__;
const url = api.exportPngDataUrl();
return JSON.stringify({url: url, legend: api.lastExportLegend ? api.lastExportLegend() : []});
"""

# Ask the figure, the way a host page does, to mark items by name; its answer is kept on the host window.
_JS_MARK = """
window.__marked = null;
if (!window.__markListener) {
  window.__markListener = true;
  window.addEventListener('message', (ev) => { if (ev.data && ev.data.type === 'lab-figure-marked') window.__marked = ev.data; });
}
// a manuscript page sends the older linked-figure message first, then the mark request, and repeats both
const frame = document.getElementById('fig').contentWindow;
for (let i = 0; i < 2; i++) {
  frame.postMessage({type: 'lab-figure-sync', sourceStem: 'fit check', tokens: arguments[0].map(v => String(v).toLowerCase())}, '*');
  frame.postMessage({type: 'lab-figure-mark', names: arguments[0], panel: arguments[1], source: 'fit check'}, '*');
}
return true;
"""
_JS_MARKED = "return JSON.stringify(window.__marked);"
# the ring colour depends on the theme, so it is read again after the theme is set
_JS_MARK_NOW = """
const api = document.getElementById('fig').contentWindow.__LAB_FIGURE__;
return JSON.stringify(api.markSummary ? api.markSummary() : null);
"""

_JS_HIDE = """
const api = document.getElementById('fig').contentWindow.__LAB_FIGURE__;
return api.setHiddenSeries ? api.setHiddenSeries(arguments[0]) : -1;
"""


def check_figures(figures: dict[str, str], sizes=DEFAULT_SIZES, themes=DEFAULT_THEMES,
                  export_dir: str | os.PathLike | None = None, firefox: str | None = None,
                  hide: list[str] | None = None, mark: tuple | None = None,
                  probe: str | None = None) -> list[dict]:
    """Measure each figure at each frame size and theme in headless Firefox.

    Parameters:
        figures: ``{name: figure_html}`` (see :func:`load_figures`).
        sizes: frame sizes in CSS pixels, ``[(width, height), ...]``.
        themes: ``"light"`` and/or ``"dark"``.
        export_dir: if given, the figure's own PNG export at the first size and
            theme is saved there as ``<name>_<width>x<height>_<theme>.png``.
        firefox: path to the browser; default is the one on ``PATH``.
        hide: series names to switch off first, as a reader does by clicking
            them in the legend (they must then be left out of the export).
        mark: ``(names, panel_letter)``; the figure is asked, the way a host page asks,
            to mark items by name, and its answer is returned as ``marked``.
        probe: JavaScript run in the host page after each measurement (the figure's
            window is ``document.getElementById('fig').contentWindow``); what it
            returns is kept as ``probe``. For tests that click in the figure.
    Returns: one dict per figure/size/theme with ``figure``, ``frame``, ``theme``,
        ``status`` (``"measured"`` or ``"not-measured"``), ``findings`` (list of
        dicts with ``kind``, ``panel``, ``px``, ``message``), ``counts``, ``notes``.
    Raises: :class:`BrowserUnavailable` when no browser can be started, so a
        caller can never mistake "not checked" for "nothing found".

    Example::

        reports = check_figures(load_figures("figures/html/volcano.html"))
        sum(len(r["findings"]) for r in reports)
    """
    firefox = firefox or shutil.which("firefox")
    if not firefox:
        raise BrowserUnavailable("firefox is not installed here: figures NOT checked")
    work = Path(tempfile.mkdtemp(prefix="fitcheck_"))
    port = _free_port()
    profile = work / "profile"
    profile.mkdir()
    (profile / "user.js").write_text(
        f'user_pref("marionette.port", {port});\n'
        'user_pref("browser.shell.checkDefaultBrowser", false);\n'
        'user_pref("datareporting.policy.dataSubmissionEnabled", false);\n'
        'user_pref("app.update.enabled", false);\n'
        'user_pref("layout.css.devPixelsPerPx", "1.0");\n'
    )
    try:
        proc = subprocess.Popen(
            [firefox, "--headless", "--marionette", "--no-remote", "--profile", str(profile),
             "--width", "1500", "--height", "1000"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except OSError as exc:
        shutil.rmtree(work, ignore_errors=True)
        raise BrowserUnavailable(f"firefox could not be started ({exc}): figures NOT checked") from exc
    out: list[dict] = []
    try:
        try:
            m = _Marionette(port)
            m.cmd("WebDriver:NewSession", {"capabilities": {"alwaysMatch": {"acceptInsecureCerts": True}}})
        except Exception as exc:  # browser present but would not start
            raise BrowserUnavailable(f"firefox did not start ({exc}): figures NOT checked") from exc
        for n, (name, html_doc) in enumerate(figures.items()):
            w0, h0 = sizes[0]
            host = work / f"host_{n}.html"
            payload = json.dumps(html_doc).replace("</", "<\\/")
            host.write_text(_HOST.replace("__W__", str(w0)).replace("__H__", str(h0)).replace("__PAYLOAD__", payload),
                            encoding="utf-8")
            m.cmd("WebDriver:Navigate", {"url": host.as_uri()})
            state, deadline = "loading", time.time() + 45
            while time.time() < deadline:
                state = m.js(_JS_READY)
                if state != "loading":
                    break
                time.sleep(0.25)
            if state != "ready":
                why = ("made with figure code from before the fit check; re-make it to measure it"
                       if state == "old" else "the figure did not finish loading in 45 s")
                out.append({"figure": name, "frame": list(sizes[0]), "theme": themes[0], "status": "not-measured",
                            "reason": why, "findings": [], "counts": {}, "notes": []})
                continue
            if hide:
                m.js(_JS_HIDE, [list(hide)])
            marked = None
            if mark:
                m.js(_JS_MARK, [list(mark[0]), mark[1] if len(mark) > 1 else ""])
                t_end = time.time() + 5
                while time.time() < t_end and marked is None:
                    time.sleep(0.15)
                    marked = json.loads(m.js(_JS_MARKED))
                time.sleep(0.3)                      # let the repeated messages arrive, keep the last answer
                marked = json.loads(m.js(_JS_MARKED))
            first = True
            for (w, h) in sizes:
                for theme in themes:
                    rep = json.loads(m.js(_JS_MEASURE, [int(w), int(h), theme]))
                    rep.update({"figure": name, "status": "measured"})
                    if mark:
                        now = json.loads(m.js(_JS_MARK_NOW))
                        rep["marked"] = dict(marked or {}, **({"ring": now["ring"]} if now else {}))
                    if first and export_dir:
                        Path(export_dir).mkdir(parents=True, exist_ok=True)
                        exported = json.loads(m.js(_JS_EXPORT))
                        png = Path(export_dir) / f"{name}_{w}x{h}_{theme}.png"
                        png.write_bytes(base64.b64decode(exported["url"].split(",", 1)[1]))
                        rep["export_png"] = str(png)
                        rep["export_legend"] = exported["legend"]
                    first = False
                    if probe:
                        rep["probe"] = m.js(probe)
                    out.append(rep)
        try:
            m.cmd("Marionette:Quit", {"flags": ["eForceQuit"]})
        except Exception:
            pass
    finally:
        time.sleep(0.3)
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(work, ignore_errors=True)
    return out


def format_report(reports: list[dict]) -> str:
    """Plain-text report: one block per figure, size and theme, then a count table.

    Example::

        print(format_report(check_figures(load_figures("fig.html"))))
    """
    lines: list[str] = []
    for r in reports:
        head = f"{r['figure']}  frame {r['frame'][0]}x{r['frame'][1]} px, {r['theme']}"
        if r["status"] != "measured":
            lines.append(f"== {head}: NOT MEASURED ({r.get('reason', '')})")
            continue
        n = len(r["findings"])
        shown = "" if r.get("scale", 1) == 1 else f", shown at {round(100 * r['scale'])}%, smallest text {r.get('min_text_px')} px"
        lines.append(f"== {head}: {n} finding{'s' if n != 1 else ''}"
                     f"  (drawing {r['width']}x{r['height']} px{shown}, {r['texts']} pieces of text measured)")
        for f in r["findings"]:
            at = f.get("where") or {}
            lines.append(f"   - [{f['kind']}] {f['message']}  at x={at.get('x')}, y={at.get('y')}")
        for g in r.get("legend", []):
            lines.append(f"   legend for {'panel' if len(g['panels']) == 1 else 'panels'} {g['panels']}: " + "; ".join(g["entries"])
                         + (f"  (hidden by the reader: {', '.join(g['hidden'])})" if g.get("hidden") else ""))
        for note in r.get("notes", []):
            lines.append(f"   note: {note}")
        if r.get("export_png"):
            lines.append(f"   exported picture: {r['export_png']}")
    lines.append("")
    lines.append("Findings per figure (rows) by frame and theme (columns):")
    cols: list[str] = []
    table: dict[str, dict[str, str]] = {}
    for r in reports:
        col = f"{r['frame'][0]}x{r['frame'][1]} {r['theme']}"
        if col not in cols:
            cols.append(col)
        table.setdefault(r["figure"], {})[col] = str(len(r["findings"])) if r["status"] == "measured" else "n/a"
    width = max([len(k) for k in table] + [6])
    lines.append("  " + "figure".ljust(width) + "  " + "  ".join(c.rjust(15) for c in cols))
    for fig, row in table.items():
        lines.append("  " + fig.ljust(width) + "  " + "  ".join(row.get(c, "-").rjust(15) for c in cols))
    return "\n".join(lines)


def _parse_sizes(text: str) -> list[tuple[int, int]]:
    sizes = []
    for part in text.split(","):
        w, _, h = part.strip().lower().partition("x")
        sizes.append((int(w), int(h)))
    return sizes


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pages", nargs="+", help="figure HTML files, or a manuscript page that embeds its figures")
    ap.add_argument("--sizes", default=",".join(f"{w}x{h}" for w, h in DEFAULT_SIZES),
                    help="frame sizes in pixels, WIDTHxHEIGHT, comma separated (default: %(default)s)")
    ap.add_argument("--themes", default=",".join(DEFAULT_THEMES), help="light, dark or both (default: %(default)s)")
    ap.add_argument("--only", action="append", default=[], help="check only this figure name (repeatable)")
    ap.add_argument("--export-png", metavar="DIR", help="also save each figure's own PNG export in DIR")
    ap.add_argument("--json", metavar="FILE", help="write the full result as JSON")
    ap.add_argument("--log_dir", default="logs", help="folder for the timestamped log (default: %(default)s)")
    ap.add_argument("--version", action="version", version=f"fit_check {__version__}")
    args = ap.parse_args(argv)

    t0 = time.time()
    os.makedirs(args.log_dir, exist_ok=True)
    log_file = os.path.join(args.log_dir, f"fit_check_{_dt.datetime.now():%Y%m%d_%H%M%S}.log")
    logging.basicConfig(level=logging.INFO, format="%(message)s",
                        handlers=[logging.FileHandler(log_file, encoding="utf-8"), logging.StreamHandler(sys.stdout)])
    LOG.info("=== fit_check %s | python %s | %s ===", __version__, platform.python_version(), _dt.datetime.now().isoformat(timespec="seconds"))
    LOG.info("arguments: %s", vars(args))

    figures: dict[str, str] = {}
    for page in args.pages:
        found = load_figures(page)
        LOG.info("loaded %d figure(s) from %s", len(found), page)
        for name, doc in found.items():
            if args.only and name not in args.only:
                continue
            key = name if name not in figures else f"{Path(page).stem}:{name}"
            figures[key] = doc
    LOG.info("figures to check: %d (%s)", len(figures), ", ".join(figures))
    if not figures:
        LOG.error("no figures found")
        return 2

    try:
        reports = check_figures(figures, sizes=_parse_sizes(args.sizes),
                                themes=[t.strip() for t in args.themes.split(",") if t.strip()],
                                export_dir=args.export_png)
    except BrowserUnavailable as exc:
        LOG.error("NOT CHECKED: %s", exc)
        return 3
    LOG.info("=== Results ===")
    LOG.info("%s", format_report(reports))
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(reports, indent=1, ensure_ascii=False), encoding="utf-8")
        LOG.info("wrote %s", args.json)
    total = sum(len(r["findings"]) for r in reports)
    unmeasured = sum(1 for r in reports if r["status"] != "measured")
    LOG.info("total findings: %d; figures not measured: %d; runtime %.1f s", total, unmeasured, time.time() - t0)
    LOG.info("=== DONE: fit_check completed successfully ===")
    if unmeasured:
        return 2
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
