"""Tests for the label fit check and the legend drawn on exported figures.

All data here is made up. The figure below is built to carry four defects on
purpose when the layout fixes are switched off (``scene["fit"] = "off"``):
no legend in the picture, panel titles cut short, tick labels printed over each
other, and a label that runs through a reference line.

Run: pytest science-skills/lab-figure-format/test_fit_check.py
"""
import importlib.util
import os
import shutil
import struct
import zlib

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    spec = importlib.util.spec_from_file_location(f"lff_{name}", os.path.join(_HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


IH = _load("interactive_html")
FC = _load("fit_check")
KERNEL = _load("kernel")

needs_browser = pytest.mark.skipif(
    shutil.which("firefox") is None,
    reason="NOT CHECKED: no firefox on this machine, so label fit cannot be measured",
)

GROUPS = ["Trial arm one", "Trial arm two", "Placebo arm", "Registry (no treatment)"]
GROUP_COLOURS = ["#d55e00", "#0072b2", "#e69f00", "#7f7f7f"]
CELL_TYPES = [("Cell type alpha", "#009e73"), ("Cell type beta", "#e69f00"),
              ("Cell type gamma", "#d55e00"), ("All other cells", "#cbd5e1")]


def _forest_panel(named_groups=True):
    """Panel A: one point and whisker per study, coloured by study group."""
    studies = [f"Study{i:02d}_Tissue (n={40 + 37 * i})" for i in range(1, 11)]
    ratio = np.array([0.89, 0.93, 1.37, 0.85, 0.93, 1.05, 1.27, 1.00, 0.70, 1.19])
    lo, hi = ratio * 0.80, ratio * 1.22
    group = np.array([0, 0, 0, 1, 1, 1, 1, 2, 3, 3])
    y = np.arange(len(studies), 0, -1).astype(float)
    layers = []
    for i in range(len(studies)):
        layers.append({
            "type": "line", "id": f"p0_s{i}", "label": "", "has_label": False,
            "color": GROUP_COLOURS[group[i]], "alpha": 0.9, "lw": 0.9, "ls": "solid", "marker": "none", "ms": 0,
            "n": 2, "x": IH._pack_float32(np.array([lo[i], hi[i]]), False),
            "y": IH._pack_float32(np.array([y[i], y[i]]), False), "label_col": None, "link_keys": [], "meta": {},
        })
    meta = {"study": studies}
    if named_groups:
        meta["series"] = [GROUPS[g] for g in group]
    layers.append({
        "type": "scatter", "id": "p0_s10", "label": "Points 11", "has_label": False, "swatch": GROUP_COLOURS[0],
        "hollow": False, "n": len(studies), "x": IH._pack_float32(ratio, False), "y": IH._pack_float32(y, False),
        "color": {"mode": "palette", "palette": GROUP_COLOURS, "idx": IH._pack_uint(group, False), "alpha": 0.9},
        "radius": {"mode": "single", "r": 3.5}, "label_col": "study", "link_keys": [],
        "meta": IH._pack_columnar_meta(meta, None, False),
    })
    texts = [{
        "text": f"ratio={ratio[i]:.2f} (p<0.001)", "x": float(hi[i] * 1.04), "y": float(y[i]), "coord": "data",
        "size": 6.5, "color": GROUP_COLOURS[group[i]], "alpha": 0.95, "italic": False, "bold": False,
        "ha": "left", "va": "middle",
    } for i in range(len(studies))]
    return {
        "id": "panel_0", "letter": "A", "title": "Outcome ratio in ten made-up studies (n = 2,000 samples)",
        "xlabel": "Outcome ratio per unit of the score (log scale, 95% interval)", "ylabel": "",
        "bbox": [0.06, 0.51, 0.88, 0.41], "xlim": [0.4, 3.7], "ylim": [0.4, 10.6],
        "xscale": "log", "yscale": "linear", "xticks": None,
        "yticks": {"pos": [float(v) for v in y], "labels": studies},
        "sharex": None, "sharey": None, "xgrid": True, "ygrid": True, "layers": layers,
        "reflines": [{"orient": "v", "value": 1, "color": "#475569", "alpha": 0.85, "ls": "dashed", "lw": 0.8, "label": ""}],
        "texts": texts,
    }


def _bar_panel(i):
    """Panels B to F: two stacked bars per sample set, coloured by cell type."""
    rng = np.random.default_rng(42 + i)
    shares = rng.dirichlet(np.ones(len(CELL_TYPES)), size=2) * 100
    layers = []
    for k, (name, colour) in enumerate(CELL_TYPES):
        bars = []
        for j, gene in enumerate(["GENEA mRNA", "GENEB mRNA"]):
            base = float(shares[j, k + 1:].sum())
            bars.append({"x": j + 0.66, "y": base, "w": 0.68, "h": float(shares[j, k]), "fill": colour,
                         "alpha": 0.92, "stroke": "#ffffff", "stroke_alpha": 0.35,
                         "meta": {"x_category": gene, "series": name}})
        layers.append({"type": "bar", "id": f"p{i + 1}_s{k}", "label": name, "has_label": True, "color": colour,
                       "label_col": "x_category", "link_keys": [], "bars": bars})
    return {
        "id": f"panel_{i + 1}", "letter": "BCDEF"[i], "title": f"SET10{i}234 made-up tissue survey",
        "xlabel": "", "ylabel": "Share of all transcripts (%)" if i == 0 else "",
        "bbox": [round(0.06 + 0.185 * i, 4), 0.08, 0.14, 0.31], "xlim": [0.4, 2.6], "ylim": [0, 103],
        "xscale": "linear", "yscale": "linear",
        "xticks": {"pos": [1, 2], "labels": ["GENEA mRNA", "GENEB mRNA"]}, "yticks": None,
        "sharex": None, "sharey": None, "xgrid": True, "ygrid": True, "layers": layers, "reflines": [], "texts": [],
    }


def demo_scene(fit=None, named_groups=True):
    """A made-up six-panel figure in the shape the R companion writes."""
    scene = {
        "schema": "lab-figure-interactive/v1", "stem": "made_up_six_panels", "title": "Made-up six-panel figure",
        "subtitle": "", "notes": "", "created_utc": "2026-01-01 00:00 UTC", "figsize_in": [13.5, 9.8],
        "total_points": 60, "dropped_nonfinite": 0, "lod_threshold": 25000, "link_keys": [],
        "lineage": {"upstream": [], "script": "", "git_commit": "", "linked_figures": [], "downstream": []},
        "entities": [], "metadata": {}, "panels": [_forest_panel(named_groups)] + [_bar_panel(i) for i in range(5)],
        "colorbars": [],
    }
    if fit is not None:
        scene["fit"] = fit
    return scene


def _measure(scene, sizes=((860, 720),), themes=("light",), export_dir=None):
    return FC.check_figures({"demo": IH.render_scene_html(scene)}, sizes=sizes, themes=themes, export_dir=export_dir)


def _kinds(report):
    return {f["kind"] for f in report["findings"]}


def _png_size(path):
    with open(path, "rb") as fh:
        head = fh.read(24)
    assert head[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", head[16:24])


def _png_colours(path):
    """Set of (r, g, b) colours present in an 8-bit RGBA PNG (standard library only)."""
    data = open(path, "rb").read()
    pos, chunks, width, height = 8, [], 0, 0
    while pos < len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if kind == b"IHDR":
            width, height, depth, ctype = struct.unpack(">IIBB", body[:10])
            assert depth == 8 and ctype == 6, "expected 8-bit RGBA"
        elif kind == b"IDAT":
            chunks.append(body)
        pos += 12 + length
    raw = np.frombuffer(zlib.decompress(b"".join(chunks)), dtype=np.uint8).reshape(height, width * 4 + 1)
    filt, rows = raw[:, 0], raw[:, 1:].astype(np.int32)
    out = np.zeros_like(rows)
    for r in range(height):
        line, prev = rows[r], (out[r - 1] if r else np.zeros(width * 4, dtype=np.int32))
        f = filt[r]
        if f == 0:
            cur = line
        elif f == 2:
            cur = (line + prev) & 255
        else:
            cur = np.zeros(width * 4, dtype=np.int32)
            for x in range(width * 4):
                a = cur[x - 4] if x >= 4 else 0
                b = prev[x]
                c = prev[x - 4] if x >= 4 else 0
                if f == 1:
                    pred = a
                elif f == 3:
                    pred = (a + b) // 2
                else:
                    pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                    pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[x] = (line[x] + pred) & 255
        out[r] = cur
    return out.reshape(height, width, 4)


# ---- the measuring step finds each defect (fixes switched off) ---------------

@needs_browser
def test_fit_check_finds_the_four_defects_when_fixes_are_off():
    rep = _measure(demo_scene(fit="off"))[0]
    assert rep["status"] == "measured"
    by_kind = {}
    for f in rep["findings"]:
        by_kind.setdefault(f["kind"], []).append(f)
    # 1. several colours, no legend in the picture: every panel
    assert {f["panel"] for f in by_kind["no-legend"]} == {f"Panel {c}" for c in "ABCDEF"}
    # 2. panel titles cut short with an ellipsis: the five narrow panels
    assert {f["panel"] for f in by_kind["cut-short"]} == {f"Panel {c}" for c in "BCDEF"}
    assert all("…" in f["message"] and "full text" in f["message"] for f in by_kind["cut-short"])
    # 3. tick labels printed over each other, with the size of the overlap
    ticks = [f for f in by_kind["text-overlap"] if "x-axis tick labels overlap each other" in f["message"]]
    assert {f["panel"] for f in ticks} == {f"Panel {c}" for c in "BCDEF"}
    assert all(f["px"] >= 2 and "GENEA mRNA" in f["message"] for f in ticks)
    # 4. a label runs through the reference line
    crossing = [f for f in by_kind["label-over-mark"] if "reference line" in f["message"]]
    assert len(crossing) == 1 and crossing[0]["panel"] == "Panel A" and "ratio=0.70" in crossing[0]["message"]
    assert crossing[0]["px"] >= 2 and set(crossing[0]["where"]) == {"x", "y"}


@needs_browser
def test_fit_check_reports_same_layout_in_light_and_dark():
    reps = _measure(demo_scene(fit="off"), themes=("light", "dark"))
    assert [r["theme"] for r in reps] == ["light", "dark"]
    assert reps[0]["counts"] == reps[1]["counts"]


def test_fit_check_says_not_checked_without_a_browser(tmp_path):
    with pytest.raises(FC.BrowserUnavailable, match="NOT checked"):
        FC.check_figures({"demo": "<html></html>"}, firefox=str(tmp_path / "no-such-browser"))


def test_load_figures_reads_a_figure_file_and_a_page_of_figures(tmp_path):
    fig_html = IH.render_scene_html(demo_scene())
    one = tmp_path / "made_up.html"
    one.write_text(fig_html, encoding="utf-8")
    assert list(FC.load_figures(one)) == ["made_up"]
    page = tmp_path / "page.html"
    import json
    page.write_text("<html><script>window.INTERACTIVE_FIGS = "
                    + json.dumps({"fig_1": fig_html}).replace("</", "<\\/") + ";</script></html>", encoding="utf-8")
    got = FC.load_figures(page)
    assert list(got) == ["fig_1"] and got["fig_1"] == fig_html


def test_remake_from_html_keeps_the_figure_data_unchanged(tmp_path):
    scene = demo_scene()
    html_text = IH.render_scene_html(scene)
    assert IH.scene_from_html(html_text) == scene
    assert IH.render_scene_html(IH.scene_from_html(html_text)) == html_text
    with pytest.raises(ValueError):
        IH.scene_from_html("<html>not a figure</html>")
