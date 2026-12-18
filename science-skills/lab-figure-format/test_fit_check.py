"""Tests for the label fit check and the legend drawn on exported figures.

All data here is made up. The figure below is built to carry four defects on
purpose when the layout fixes are switched off (``scene["fit"] = "off"``):
no legend in the picture, panel titles cut short, tick labels printed over each
other, and a label that runs through a reference line.

Run: pytest science-skills/lab-figure-format/test_fit_check.py
"""
import importlib.util
import json
import os
import shutil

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


def _measure(scene, sizes=((860, 720),), themes=("light",), export_dir=None, **kw):
    return FC.check_figures({"demo": IH.render_scene_html(scene)}, sizes=sizes, themes=themes,
                            export_dir=export_dir, **kw)


def _kinds(report):
    return {f["kind"] for f in report["findings"]}


def _has_colour(img, hex_colour, tol=0.03):
    rgb = np.array([int(hex_colour[i:i + 2], 16) for i in (1, 3, 5)]) / 255.0
    return bool(np.any(np.all(np.abs(img[..., :3] - rgb) < tol, axis=-1)))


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


# ---- the fixes: same figure, fixes on (the default) ---------------------------

@needs_browser
def test_default_layout_has_none_of_the_four_defects_and_draws_two_legends(tmp_path):
    reps = _measure(demo_scene(), themes=("light", "dark"), export_dir=tmp_path)
    for rep in reps:
        assert rep["findings"] == [], "\n".join(f["message"] for f in rep["findings"])
    rep = reps[0]
    legends = rep["legend"]
    assert not any("…" in e for g in legends for e in g["entries"])
    # two colour systems, so two legends, each naming the panels it explains
    assert [g["panels"] for g in legends] == ["A", "B–F"]
    assert legends[0]["entries"] == GROUPS
    assert legends[1]["entries"] == [name for name, _ in CELL_TYPES]
    # each legend sits below its own panels and above whatever comes next
    rect = {p["letter"]: p["rect"] for p in rep["panels"]}
    assert rect["A"]["y"] + rect["A"]["h"] <= legends[0]["y"] < rect["B"]["y"]
    assert legends[1]["y"] >= rect["B"]["y"] + rect["B"]["h"]
    assert legends[1]["y"] + legends[1]["h"] <= rep["height"]
    # the exported picture is the 2x drawing and carries both legends, in colour
    img = plt.imread(rep["export_png"])
    assert img.shape[1] == 2 * rep["width"] and img.shape[0] == 2 * rep["height"]
    for g, colours in ((legends[0], GROUP_COLOURS), (legends[1], [c for _, c in CELL_TYPES])):
        crop = img[int(2 * g["y"]):int(2 * (g["y"] + g["h"])) + 1, int(2 * g["x"]):int(2 * (g["x"] + g["w"])) + 1]
        assert all(_has_colour(crop, c) for c in colours), g
    assert rep["export_legend"] == legends


@needs_browser
def test_a_label_is_moved_off_the_reference_line_and_the_move_is_reported():
    rep = _measure(demo_scene())[0]
    assert not [f for f in rep["findings"] if f["kind"] == "label-over-mark"]
    assert any("moved" in note and "Panel A" in note for note in rep["notes"]), rep["notes"]


@needs_browser
def test_no_legend_is_invented_when_the_groups_have_no_names():
    rep = _measure(demo_scene(named_groups=False))[0]
    assert [g["panels"] for g in rep["legend"]] == ["B–F"]
    missing = [f for f in rep["findings"] if f["kind"] == "no-legend"]
    assert [f["panel"] for f in missing] == ["Panel A"]
    assert "figure script must name them" in missing[0]["message"]
    assert not any("Points" in e for g in rep["legend"] for e in g["entries"])


@needs_browser
def test_a_series_hidden_by_the_reader_is_left_out_of_the_exported_legend_and_noted(tmp_path):
    rep = _measure(demo_scene(), export_dir=tmp_path, hide=["Cell type beta"])[0]
    bars = rep["export_legend"][1]
    assert "Cell type beta" not in bars["entries"] and bars["hidden"] == ["Cell type beta"]
    assert len(bars["entries"]) == len(CELL_TYPES) - 1
    crop_all = plt.imread(rep["export_png"])
    crop = crop_all[int(2 * bars["y"]):int(2 * (bars["y"] + bars["h"])) + 1]
    assert not _has_colour(crop[:, int(2 * bars["x"]):int(2 * (bars["x"] + bars["w"])) + 1], "#e69f00")


@needs_browser
def test_a_title_that_cannot_fit_is_cut_last_and_reported():
    scene = demo_scene()
    scene["panels"][1]["title"] = "Averyveryverylongsinglewordthatcannotbewrappedanywhere " * 4
    rep = _measure(scene)[0]
    cut = [f for f in rep["findings"] if f["kind"] == "cut-short"]
    assert [f["panel"] for f in cut] == ["Panel B"]


@needs_browser
def test_narrow_frame_is_measured_and_better_with_the_fixes():
    # Five panels side by side cannot fit in a phone-width frame: the check must
    # say so, not pass. The fixes still have to leave fewer problems than before.
    before = _measure(demo_scene(fit="off"), sizes=((420, 720),))[0]
    after = _measure(demo_scene(), sizes=((420, 720),))[0]
    assert len(after["findings"]) < len(before["findings"])
    assert after["findings"], "a five-panel row in 420 px cannot be clean"
    assert "no-legend" not in after["counts"]


@needs_browser
def test_a_name_already_on_the_axis_gets_no_legend_entry():
    scene = demo_scene()
    panel = scene["panels"][1]
    panel["xticks"]["labels"] = ["Cell type alpha", "Cell type beta"]
    rep = _measure({**scene, "panels": [panel]})[0]
    entries = [e for g in rep["legend"] for e in g["entries"]]
    assert entries == ["Cell type gamma", "All other cells"]


@needs_browser
def test_tick_names_cut_when_the_figure_was_made_are_recovered_or_reported():
    scene = demo_scene()
    panel = scene["panels"][1]
    panel["xticks"]["labels"] = ["GENEA m…", "Unknown na…"]      # stored cut; bars still carry "GENEA mRNA"
    rep = _measure({**scene, "panels": [panel]})[0]
    cut = [f for f in rep["findings"] if f["kind"] == "cut-short"]
    assert len(cut) == 1 and "Unknown na…" in cut[0]["message"] and "re-run the figure script" in cut[0]["message"]


# ---- static figures (matplotlib) ---------------------------------------------

def test_static_figure_with_coloured_series_and_no_legend_is_flagged():
    fig, ax = plt.subplots()
    ax.plot([0, 1], [0, 1], color="#0072b2", label="treated")
    ax.plot([0, 1], [1, 0], color="#d55e00", label="control")
    issues = KERNEL.check_figure_legend(fig, verbose=False)
    assert len(issues) == 1 and issues[0]["colours"] == 2 and "no legend" in issues[0]["message"]
    ax.legend()
    assert KERNEL.check_figure_legend(fig, verbose=False) == []
    plt.close(fig)


def test_static_bars_named_by_their_own_axis_need_no_legend():
    fig, ax = plt.subplots()
    ax.bar(["a", "b", "c"], [1, 2, 3], color=["#0072b2", "#d55e00", "#009e73"])
    assert KERNEL.check_figure_legend(fig, verbose=False) == []
    plt.close(fig)


def test_matplotlib_legend_reaches_the_interactive_figure(tmp_path):
    from matplotlib.patches import Patch
    fig, ax = plt.subplots()
    ax.bar([0, 1, 2, 3], [1, 2, 3, 4], color=["#0072b2", "#0072b2", "#d55e00", "#d55e00"])
    ax.legend(handles=[Patch(color="#0072b2", label="before"), Patch(color="#d55e00", label="after")])
    out = tmp_path / "bars.html"
    IH.export_interactive_html(fig, str(out))
    scene = IH.scene_from_html(out.read_text(encoding="utf-8"))
    assert scene["panels"][0]["legend"] == [
        {"label": "before", "color": "#0072b2", "kind": "box"},
        {"label": "after", "color": "#d55e00", "kind": "box"},
    ]
    plt.close(fig)


def test_static_scatter_coloured_by_group_without_legend_is_flagged():
    fig, ax = plt.subplots()
    ax.scatter([1, 2, 3, 4], [1, 2, 3, 4], c=["#0072b2", "#0072b2", "#d55e00", "#d55e00"])
    assert len(KERNEL.check_figure_legend(fig, verbose=False)) == 1
    fig2, ax2 = plt.subplots()
    ax2.scatter([1, 2, 3, 4], [1, 2, 3, 4], c=[0.1, 0.2, 0.3, 0.4])   # a number: needs a colour bar, not a legend
    assert KERNEL.check_figure_legend(fig2, verbose=False) == []
    assert KERNEL.check_figure_fit is FC.check_figures or callable(KERNEL.check_figure_fit)
    plt.close(fig); plt.close(fig2)


@needs_browser
def test_a_moved_label_is_not_put_on_a_bar():
    # Two value labels printed over each other just above two bars. The one that
    # moves must go to free space: with fixes off the overlap is reported, with
    # fixes on it is gone and no label has more of a bar under it than before.
    def scene(fit):
        base = demo_scene(fit=fit)
        panel = _bar_panel(0)
        panel.update({"letter": "A", "id": "panel_0", "bbox": [0.1, 0.12, 0.8, 0.76], "ylim": [0, 140]})
        label = {"coord": "data", "size": 6.5, "color": "#111111", "alpha": 1, "italic": False, "bold": True,
                 "ha": "center", "va": "bottom"}
        # the second label is the lower one, so its shortest way out is down, onto the bars
        panel["texts"] = [{**label, "text": "100.1 made-up", "x": 1.02, "y": 101.3},
                          {**label, "text": "100.0 made-up", "x": 0.98, "y": 101.0}]
        base["panels"] = [panel]
        return base

    def on_bars(rep_scene):
        html = IH.render_scene_html(rep_scene)
        rep = FC.check_figures({"demo": html}, sizes=((860, 720),), themes=("light",))[0]
        return rep

    before, after = on_bars(scene("off")), on_bars(scene(None))
    assert "text-overlap" in _kinds(before)
    assert "text-overlap" not in _kinds(after), after["findings"]
    assert any("moved" in n for n in after["notes"]), after["notes"]
    assert before["labels_on_bars"] == 0 and after["labels_on_bars"] == 0, after["notes"]


def test_r_companion_passes_full_names_and_line_breaks(tmp_path):
    """The R companion must not cut category names or flatten line breaks; the viewer makes them fit."""
    import shutil
    import subprocess
    rscript = shutil.which("Rscript") or os.path.expanduser("~/miniforge3/envs/r-env/bin/Rscript")
    if not os.path.exists(rscript):
        pytest.skip("Rscript not available")
    probe = subprocess.run([rscript, "-e", "stopifnot(requireNamespace('ggplot2', quietly=TRUE), requireNamespace('jsonlite', quietly=TRUE))"],
                           capture_output=True, text=True)
    if probe.returncode != 0:
        pytest.skip("R ggplot2/jsonlite missing")
    long_name = "A made-up sample group with a very long name (n = 12,345)"
    r_code = f"""
suppressPackageStartupMessages(library(ggplot2))
source("{os.path.join(_HERE, 'lab_figure_format.R')}")
df <- data.frame(arm = c("{long_name}", "Short"), val = c(1.5, 4.2))
p <- ggplot(df, aes(arm, val)) + geom_col(fill = "#0072B2") +
  annotate("text", x = 1.5, y = 3.5, label = "first made-up line\nsecond made-up line") + labs(title = "A. Made-up bars")
save_figure_4fmt(p, "r_fit", outdir = "{tmp_path}", width = 5, height = 4, formats = c("html"), verbose = FALSE)
"""
    res = subprocess.run([rscript, "-e", r_code], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    html = (tmp_path / "html" / "r_fit.html").read_text(encoding="utf-8")
    panel = IH.scene_from_html(html)["panels"][0]
    assert long_name in panel["xticks"]["labels"]
    assert any("\n" in t["text"] for t in panel["texts"]), panel["texts"]
    if shutil.which("firefox"):
        rep = FC.check_figures({"r": html}, sizes=((860, 720),), themes=("light",))[0]
        assert rep["status"] == "measured" and "cut-short" not in _kinds(rep), rep["findings"]


@needs_browser
def test_panels_with_unrelated_colour_systems_get_separate_legends():
    scene = demo_scene()
    other = _bar_panel(1)
    names = ["Kind one", "Kind two", "Kind three", "Kind four"]
    colours = ["#56b4e9", "#cc79a7", "#f0e442", "#000080"]
    for layer, name, colour in zip(other["layers"], names, colours):
        layer["label"] = name
        layer["color"] = colour
        for bar in layer["bars"]:
            bar["fill"] = colour
            bar["meta"]["series"] = name
    scene["panels"] = [_bar_panel(0), other]
    scene["panels"][0]["letter"], scene["panels"][1]["letter"] = "A", "B"
    rep = _measure(scene)[0]
    assert [g["panels"] for g in rep["legend"]] == ["A", "B"], rep["legend"]
    assert rep["legend"][1]["entries"] == names


@needs_browser
def test_a_value_label_centred_on_its_bar_does_not_slide_to_the_next_bar():
    scene = demo_scene()
    panel = _bar_panel(0)
    panel.update({"letter": "A", "id": "panel_0", "bbox": [0.1, 0.12, 0.8, 0.76], "ylim": [0, 106]})
    # no room above (panel top) and bars below: the only free spot is beside, over the gap or the next bar
    label = {"coord": "data", "size": 6.5, "color": "#111111", "alpha": 1, "italic": False, "bold": True,
             "ha": "center", "va": "bottom"}
    panel["texts"] = [{**label, "text": "100.1 made-up", "x": 1.0, "y": 101.3},
                      {**label, "text": "100.0 made-up", "x": 1.0, "y": 101.0}]
    scene["panels"] = [panel]
    html = IH.render_scene_html(scene)
    rep = FC.check_figures({"demo": html}, sizes=((860, 720),), themes=("light",))[0]
    boxes = rep["label_boxes"]
    plot = rep["panels"][0]["rect"]
    bar_centre = plot["x"] + plot["w"] * (1.0 - 0.4) / (2.6 - 0.4)
    for b in boxes:
        assert abs((b["x0"] + b["x1"]) / 2 - bar_centre) <= (b["x1"] - b["x0"]) / 2 + 1, b


# ---- marking a name for a host page ---------------------------------------------

def _colour_distance(a, b):
    pa, pb = ([int(c[i:i + 2], 16) for i in (1, 3, 5)] for c in (a, b))
    return sum((x - y) ** 2 for x, y in zip(pa, pb)) ** 0.5


@needs_browser
def test_mark_ring_contrasts_with_every_series_colour_in_both_themes():
    # the made-up figure uses the orange the ring used to have (#d55e00)
    html = IH.render_scene_html(demo_scene())
    series = set(GROUP_COLOURS) | {c for _, c in CELL_TYPES}
    for theme in ("light", "dark"):
        rep = FC.check_figures({"demo": html}, sizes=((860, 720),), themes=(theme,), mark=(["GENEB"], "B"))[0]
        ring = rep["marked"]["ring"]
        assert min(_colour_distance(ring, c) for c in series) > 90, (theme, ring)


@needs_browser
def test_chosen_panel_is_the_one_clearly_marked_and_the_answer_says_what_was_ringed(tmp_path):
    html = IH.render_scene_html(demo_scene())
    rep = FC.check_figures({"demo": html}, sizes=((860, 720),), themes=("light",), export_dir=tmp_path,
                           mark=(["GENEB"], "C"))[0]
    ans = rep["marked"]
    assert ans["type"] == "lab-figure-marked"
    assert ans["panel"] == "C" and ans["inPanel"] == 4 and ans["panelMarked"] == "items"
    assert ans["panels"] == ["B", "C", "D", "E", "F"] and ans["matches"] == 20
    # in the picture: full-strength ring colour only around panel C; a fainter (blended) mark elsewhere
    img = plt.imread(rep["export_png"])
    rgb = np.array([int(ans["ring"][i:i + 2], 16) for i in (1, 3, 5)]) / 255.0
    exact = np.all(np.abs(img[..., :3] - rgb) < 0.02, axis=-1)
    xs = np.where(exact)[1] / 2.0                      # the export is drawn at 2x
    rect = {p["letter"]: p["rect"] for p in rep["panels"]}
    assert xs.size > 200
    assert xs.min() >= rect["C"]["x"] - 8 and xs.max() <= rect["C"]["x"] + rect["C"]["w"] + 8


@needs_browser
def test_a_name_that_is_only_in_the_chosen_panels_title_frames_that_panel():
    html = IH.render_scene_html(demo_scene())
    # "SET102234" is in the title of panel D only and on no item
    rep = FC.check_figures({"demo": html}, sizes=((860, 720),), themes=("light",), mark=(["SET102234"], "D"))[0]
    ans = rep["marked"]
    assert ans["matches"] == 0 and ans["panels"] == [] and ans["panel"] == "D"
    assert ans["inPanel"] == 0 and ans["panelMarked"] == "title"
    rep = FC.check_figures({"demo": html}, sizes=((860, 720),), themes=("light",), mark=(["SET102234"], "B"))[0]
    assert rep["marked"]["panelMarked"] == "none"


@needs_browser
def test_marks_stay_full_strength_when_the_name_is_nowhere_in_the_chosen_panel(tmp_path):
    html = IH.render_scene_html(demo_scene())
    # "GENEB" is on bars of panels B to F; panel A (chosen) does not hold it
    rep = FC.check_figures({"demo": html}, sizes=((860, 720),), themes=("light",), export_dir=tmp_path,
                           mark=(["GENEB"], "A"))[0]
    ans = rep["marked"]
    assert ans["panel"] == "A" and ans["inPanel"] == 0 and ans["panelMarked"] == "none" and ans["matches"] == 20
    img = plt.imread(rep["export_png"])
    rgb = np.array([int(ans["ring"][i:i + 2], 16) for i in (1, 3, 5)]) / 255.0
    exact = np.all(np.abs(img[..., :3] - rgb) < 0.02, axis=-1)
    xs = np.where(exact)[1] / 2.0
    rect = {p["letter"]: p["rect"] for p in rep["panels"]}
    for letter in "BCDEF":                              # full-strength mark in every panel that holds the name
        r = rect[letter]
        assert ((xs >= r["x"]) & (xs <= r["x"] + r["w"])).sum() > 50, letter


# ---- keys that are not a named series: a colour scale, a text mark, an upright label ----

def _heat_like_panel():
    """One made-up scatter coloured by a continuous score, with marks the series names cannot explain."""
    rng = np.random.default_rng(42)
    n = 24
    ramp = ["#f1f5f9", "#93c5fd", "#0072b2"]
    return {
        "id": "panel_0", "letter": "A", "title": "Made-up scores on a colour scale",
        "xlabel": "Made-up x", "ylabel": "Made-up y", "bbox": [0.12, 0.14, 0.76, 0.72],
        "xlim": [0, 10], "ylim": [0, 10], "xscale": "linear", "yscale": "linear", "xticks": None, "yticks": None,
        "sharex": None, "sharey": None, "xgrid": True, "ygrid": True, "reflines": [], "texts": [],
        "layers": [{
            "type": "scatter", "id": "p0_s0", "label": "", "has_label": False, "swatch": ramp[-1], "hollow": False,
            "color_scale": "continuous", "n": n,
            "x": IH._pack_float32(rng.uniform(1, 9, n), False), "y": IH._pack_float32(rng.uniform(1, 9, n), False),
            "color": {"mode": "palette", "palette": ramp, "idx": IH._pack_uint(rng.integers(0, 3, n), False), "alpha": 0.9},
            "radius": {"mode": "single", "r": 4}, "label_col": None, "link_keys": [],
            "meta": IH._pack_columnar_meta({"item": [f"item{i}" for i in range(n)]}, None, False),
        }],
    }


@needs_browser
def test_a_colour_scale_and_a_text_mark_get_keys_in_the_legend(tmp_path):
    scene = demo_scene()
    panel = _heat_like_panel()
    scene["panels"] = [panel]
    # without a key the colours cannot be read: that is a finding
    bare = _measure(scene)[0]
    assert "no-legend" in _kinds(bare), bare["findings"]
    panel["legend"] = [
        {"label": "Made-up score", "kind": "ramp", "ramp": ["#f1f5f9", "#93c5fd", "#0072b2"], "vmin": "0.1", "vmax": "0.9", "key": True},
        {"label": "p < 0.05", "kind": "glyph", "glyph": "*", "color": "#111111", "key": True},
        {"label": "Made-up fitted line", "kind": "line", "color": "#334155", "key": True},
    ]
    rep = _measure(scene, export_dir=tmp_path)[0]
    assert rep["findings"] == [], rep["findings"]
    assert rep["legend"][0]["entries"] == ["Made-up score", "p < 0.05", "Made-up fitted line"]
    # the exported picture carries the colour bar itself, both ends of the ramp
    g = rep["legend"][0]
    img = plt.imread(rep["export_png"])
    crop = img[int(2 * g["y"]):int(2 * (g["y"] + g["h"])) + 1, int(2 * g["x"]):int(2 * (g["x"] + g["w"])) + 1]
    assert _has_colour(crop, "#0072b2", tol=0.06) and _has_colour(crop, "#f1f5f9", tol=0.06)


@needs_browser
def test_an_upright_value_label_stays_upright_on_its_own_bar():
    scene = demo_scene()
    panel = _bar_panel(0)
    panel.update({"letter": "A", "id": "panel_0", "bbox": [0.1, 0.12, 0.8, 0.76], "ylim": [0, 300]})
    label = {"coord": "data", "size": 6.5, "color": "#111111", "alpha": 1, "italic": False, "bold": True,
             "ha": "left", "va": "middle", "angle": 90}
    panel["texts"] = [{**label, "text": "123.4 made-up units (n = 56)", "x": 1.0, "y": 104.0},
                      {**label, "text": "98.7 made-up units (n = 43)", "x": 2.0, "y": 104.0}]
    scene["panels"] = [panel]
    rep = _measure(scene)[0]
    assert rep["findings"] == [], rep["findings"]
    plot = rep["panels"][0]["rect"]
    boxes = sorted(rep["label_boxes"], key=lambda b: b["x0"])
    assert len(boxes) == 2
    for b, centre in zip(boxes, (1.0, 2.0)):
        assert (b["y1"] - b["y0"]) > 3 * (b["x1"] - b["x0"]), b          # taller than wide: upright
        bar_centre = plot["x"] + plot["w"] * (centre - 0.4) / (2.6 - 0.4)
        assert abs((b["x0"] + b["x1"]) / 2 - bar_centre) <= 2, b          # still over its own bar
        assert b["y0"] >= plot["y"] - 1, b                                # inside the panel


def test_r_companion_writes_a_colour_scale_key_and_the_keys_the_script_names(tmp_path):
    import subprocess
    rscript = shutil.which("Rscript") or os.path.expanduser("~/miniforge3/envs/r-env/bin/Rscript")
    if not os.path.exists(rscript):
        pytest.skip("Rscript not available")
    probe = subprocess.run([rscript, "-e", "stopifnot(requireNamespace('ggplot2', quietly=TRUE), requireNamespace('jsonlite', quietly=TRUE))"],
                           capture_output=True, text=True)
    if probe.returncode != 0:
        pytest.skip("R ggplot2/jsonlite missing")
    r_code = f"""
suppressPackageStartupMessages(library(ggplot2))
source("{os.path.join(_HERE, 'lab_figure_format.R')}")
set.seed(42)
df <- data.frame(a = runif(30), b = runif(30), score = runif(30, 0.2, 0.8))
p <- ggplot(df, aes(a, b, colour = score)) + geom_point() +
  scale_colour_gradient(low = "#F1F5F9", high = "#0072B2", name = "Made-up score") +
  annotate("text", x = 0.5, y = 0.5, label = "made-up upright note", angle = 90) + labs(title = "A. Made-up points")
save_figure_4fmt(p, "r_keys", outdir = "{tmp_path}", width = 5, height = 4, formats = c("html"), verbose = FALSE,
                 legend_keys = list(A = list(list(label = "p < 0.05", kind = "glyph", glyph = "*"))))
bad <- tryCatch({{ save_figure_4fmt(p, "r_keys_bad", outdir = "{tmp_path}", width = 5, height = 4, formats = c("html"), verbose = FALSE,
                 legend_keys = list(Z = list(list(label = "no such panel", kind = "box", color = "#000000")))); "accepted" }},
                error = function(e) "refused")
cat("BAD:", bad, "\\n")
"""
    res = subprocess.run([rscript, "-e", r_code], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert "BAD: refused" in res.stdout, res.stdout
    panel = IH.scene_from_html((tmp_path / "html" / "r_keys.html").read_text(encoding="utf-8"))["panels"][0]
    kinds = {e["label"]: e["kind"] for e in panel["legend"]}
    assert kinds == {"Made-up score": "ramp", "p < 0.05": "glyph"}, panel["legend"]
    ramp = next(e for e in panel["legend"] if e["kind"] == "ramp")
    assert len(ramp["ramp"]) >= 8 and float(ramp["vmin"]) < float(ramp["vmax"])
    assert any(t.get("angle") == 90 for t in panel["texts"]), panel["texts"]
    assert any(l.get("color_scale") == "continuous" for l in panel["layers"])


@needs_browser
def test_a_dark_label_printed_on_a_light_bar_stays_dark_in_the_dark_theme(tmp_path):
    scene = demo_scene()
    panel = _bar_panel(0)
    panel.update({"letter": "A", "id": "panel_0", "bbox": [0.1, 0.12, 0.8, 0.76], "ylim": [0, 300]})
    for layer in panel["layers"]:
        for bar in layer["bars"]:
            bar["fill"] = "#e2e8f0"                      # every bar pale
    label = {"coord": "data", "size": 9, "alpha": 1, "italic": False, "bold": True, "ha": "right", "va": "middle", "angle": 90}
    panel["texts"] = [{**label, "text": "88.8 made-up", "x": 1.0, "y": 96.0, "color": "#111111"},     # inside the bar
                      {**label, "text": "77.7 made-up", "x": 2.0, "y": 250.0, "color": "#111111"}]    # above the bar
    scene["panels"] = [panel]
    rep = _measure(scene, themes=("dark",), export_dir=tmp_path)[0]
    img = plt.imread(rep["export_png"])
    boxes = sorted(rep["label_boxes"], key=lambda b: b["x0"])
    crop = lambda b: img[int(2 * b["y0"]):int(2 * b["y1"]) + 1, int(2 * b["x0"]):int(2 * b["x1"]) + 1]
    assert _has_colour(crop(boxes[0]), "#111111", tol=0.08)          # on the pale bar: still dark
    assert not _has_colour(crop(boxes[1]), "#111111", tol=0.08)      # off the bar: the theme's light text


@needs_browser
def test_a_label_that_cannot_be_read_on_its_bar_is_reported_in_either_theme():
    scene = demo_scene()
    panel = _bar_panel(0)
    panel.update({"letter": "A", "id": "panel_0", "bbox": [0.1, 0.12, 0.8, 0.76], "ylim": [0, 300]})
    for layer in panel["layers"]:
        for bar in layer["bars"]:
            bar["fill"] = "#e69f00"                      # every bar amber
    label = {"coord": "data", "size": 9, "alpha": 1, "italic": False, "bold": True, "ha": "right", "va": "middle", "angle": 90}
    panel["texts"] = [{**label, "text": "42.0 made-up", "x": 1.0, "y": 96.0, "color": "#ffffff"},     # white on amber: contrast about 2
                      {**label, "text": "31.0 made-up", "x": 2.0, "y": 96.0, "color": "#0f172a"},     # dark on amber: reads well
                      {**label, "text": "27.0 made-up", "x": 2.0, "y": 250.0, "color": "#ffffff"}]    # not on a bar: not this check
    scene["panels"] = [panel]
    reps = {r["theme"]: r for r in _measure(scene, themes=("light", "dark"))}
    low = [f for f in reps["light"]["findings"] if f["kind"] == "low-contrast"]
    assert len(low) == 1 and low[0]["pairs"] == 1 and "42.0 made-up" in low[0]["message"], reps["light"]["findings"]
    assert low[0]["contrast"] < 3 and low[0]["panel"] == "Panel A"
    # in the dark theme the viewer already draws that label in a colour that reads, so nothing is left to report
    assert "low-contrast" not in _kinds(reps["dark"]), reps["dark"]["findings"]
    # a label that reads on its bar is never reported, in either theme
    for r in reps.values():
        assert not any("31.0 made-up" in f["message"] for f in r["findings"]), r["findings"]


# ---- a frame narrower than the figure was composed for ----------------------

_JS_CLICK = """
const w = document.getElementById('fig').contentWindow, api = w.__LAB_FIGURE__;
const canvas = w.document.getElementById('plot-canvas');
canvas.setPointerCapture = () => {};                    // a made-up pointer cannot be captured
const press = (pt) => { for (const type of ['pointerdown', 'pointerup', 'click']) {
  const Ev = type === 'click' ? w.MouseEvent : w.PointerEvent;
  canvas.dispatchEvent(new Ev(type, {bubbles: true, clientX: pt.x, clientY: pt.y, button: 0, pointerId: 1, isPrimary: true})); } };
press(api.screenOfData(1, 1.0, 30.0));                  // inside the first stacked bar of panel B
const sel = api.getState().selected;
const key = api.legendTargets().find(t => t.label === 'Cell type beta');
press(key);
const hidden = api.hiddenSeries();
press(api.legendTargets().find(t => t.label === 'Cell type beta'));     // and back on, for the next frame size
return JSON.stringify({scale: api.scale(), selected: sel && {panel: sel.panelIdx, kind: sel.kind},
                       hidden: hidden, canvasCss: canvas.getBoundingClientRect().width});
"""


@needs_browser
def test_a_narrow_frame_shows_the_whole_drawing_smaller_and_clicks_still_land(tmp_path):
    scene = demo_scene()
    wide, narrow = _measure(scene, sizes=((860, 720), (600, 720)), probe=_JS_CLICK)
    assert wide["scale"] == 1 and wide["findings"] == [], wide["findings"]
    # at 600 px the six panels do not fit side by side: the figure is laid out wider and shown smaller
    assert narrow["scale"] < 1 and narrow["width"] > 600, (narrow["scale"], narrow["width"])
    assert narrow["findings"] == [], narrow["findings"]
    assert narrow["min_text_px"] >= 6.5
    for rep in (wide, narrow):
        got = json.loads(rep["probe"])
        assert got["selected"] == {"panel": 1, "kind": "bar"}, got           # the bar under the pointer
        assert "Cell type beta" in got["hidden"], got                               # the legend key under the pointer
    # with the fixes off nothing is scaled, as before
    assert _measure(demo_scene(fit="off"), sizes=((600, 720),))[0]["scale"] == 1


@needs_browser
def test_the_drawing_is_never_shown_so_small_that_text_cannot_be_read():
    # a frame far too narrow: the viewer stops at 65% (10 px text stays 6.5 px on screen)
    # and the report says what still does not fit
    rep = _measure(demo_scene(), sizes=((300, 720),))[0]
    assert 0.65 - 1e-6 <= rep["scale"] < 1 and rep["min_text_px"] >= 6.5
    assert rep["findings"], "a six-panel figure cannot fit a 300 px frame"


# ---- a short frame: a moved label must stay beside the point it names -------

def _labelled_scatter(seed=4, n_labels=5):
    """Made-up scatter: 30 points, the highest few named by a label with a short leader line."""
    rng = np.random.default_rng(seed)
    x = rng.uniform(0, 20, 30)
    y = 10 + 40 * rng.beta(2, 2, 30)
    layers, texts = [], []
    for k, i in enumerate(np.argsort(-y)[:n_labels]):
        side = 1 if k % 2 == 0 else -1
        ax, ay = x[i] - side * 0.12, y[i] + 2.5
        layers.append({"type": "line", "id": f"l{k}", "label": "", "has_label": False, "color": "#94a3b8", "alpha": 0.85, "lw": 0.8,
                       "ls": "solid", "marker": "none", "ms": 0, "n": 2, "x": IH._pack_float32(np.array([x[i], ax]), False),
                       "y": IH._pack_float32(np.array([y[i], ay]), False), "label_col": None, "link_keys": [], "meta": {}})
        texts.append({"text": f"made-up item {'ABCDEFG'[k]}", "x": float(ax), "y": float(ay), "coord": "data", "size": 7.0,
                      "color": "#1e293b", "alpha": 1, "italic": False, "bold": True, "ha": "right" if side > 0 else "left", "va": "middle"})
    layers.append({"type": "scatter", "id": "pts", "label": "Points", "has_label": False, "swatch": "#4c78a8", "hollow": False, "n": 30,
                   "x": IH._pack_float32(x, False), "y": IH._pack_float32(y, False), "color": {"mode": "single", "color": "#4c78a8", "alpha": 0.9},
                   "radius": {"mode": "single", "r": 4.0}, "label_col": None, "link_keys": [], "meta": {}})
    scene = demo_scene()
    scene.update({"stem": "made_up_labelled_scatter", "figsize_in": [13.0, 5.4], "total_points": 30})
    scene["panels"] = [{
        "id": "panel_0", "letter": "A", "title": "Made-up trade-off between two scores", "xlabel": "Made-up score one",
        "ylabel": "Made-up score two", "bbox": [0.5, 0.1, 0.45, 0.8], "xlim": [-1, 21], "ylim": [8, 54],
        "xscale": "linear", "yscale": "linear", "xticks": None, "yticks": None, "sharex": None, "sharey": None,
        "xgrid": True, "ygrid": True, "layers": layers, "reflines": [], "texts": texts}]
    return scene


def _old_label_placement(html):
    """The same figure with the placement used before 2026-12-14: a moved label could end up anywhere clear."""
    i = html.index("        // right beside the label's own mark, on each side and at each corner")
    j = html.index("        const g0 = ownB ? boxGap(b0, ownB) : 0, reach = farReach(b0);")
    old = html[:i] + "        const ownB = null;\n" + html[j:]
    limit = "            if (ownB && !(dx === ex && dy === ey && (ex || ey)) && boxGap(cb, ownB) > g0 + reach) continue;\n"
    score = 'rep.findings.filter(f => f.kind !== "no-legend" && f.kind !== "low-contrast");'
    assert old.count(limit) == 1 and old.count(score) == 1
    return old.replace(limit, "").replace(score, 'rep.findings.filter(f => f.kind !== "no-legend" && f.kind !== "low-contrast" && f.kind !== "label-far");')


@needs_browser
def test_in_a_short_frame_a_moved_label_stays_beside_its_point_and_a_drifted_one_is_reported():
    html = IH.render_scene_html(_labelled_scatter())
    frame = ((600, 440),)                       # a short frame, as with a side drawer open on a laptop
    old = FC.check_figures({"old": _old_label_placement(html)}, sizes=frame, themes=("light",))[0]
    new = FC.check_figures({"new": html}, sizes=frame, themes=("light",))[0]
    # the old placement moved a label clear of the others but far from its point: the check catches it
    far = [f for f in old["findings"] if f["kind"] == "label-far"]
    assert far and "made-up item" in far[0]["message"] and far[0]["px"] > 12, old["findings"]
    # the viewer now keeps every moved label beside its point, and nothing else is left to report
    assert new["findings"] == [], new["findings"]
    assert any("moved to clear" in n for n in new["notes"]), new["notes"]
    # in the normal frame nothing changes: no label needed to move far there
    assert _measure(_labelled_scatter())[0]["findings"] == []


# ---- a value too small to read inside its bar goes just beyond the bar end ----

def _values_in_bars():
    """Made-up figure: panel B has two plain bars, each with its value printed inside near the top, in white."""
    scene = demo_scene()
    panel = scene["panels"][1]
    layer = panel["layers"][0]
    layer["bars"] = [dict(layer["bars"][0], y=0.0, h=61.0), dict(layer["bars"][1], y=0.0, h=44.0)]
    panel["layers"] = [layer]
    label = {"coord": "data", "size": 6.5, "color": "#ffffff", "alpha": 1, "italic": False, "bold": True,
             "ha": "right", "va": "middle", "angle": 90}
    panel["texts"] = [{**label, "text": "61.0", "x": 1.0, "y": 58.0}, {**label, "text": "44.0", "x": 2.0, "y": 41.0}]
    return scene


@needs_browser
def test_a_value_too_small_to_read_inside_its_bar_goes_just_beyond_the_bar_end(tmp_path):
    scene = _values_in_bars()
    full, small = _measure(scene, sizes=((860, 720), (600, 720)))

    def bar_tops(rep):
        r = rep["panels"][1]["rect"]
        return [r["y"] + r["h"] * (1 - h / 103) for h in (61.0, 44.0)]

    def boxes(rep):
        return sorted((b for b in rep["label_boxes"] if b["panel"] == "Panel B"), key=lambda b: b["x0"])

    # shown at full size the digits are big enough: the values stay inside their bars
    assert full["scale"] == 1 and full["findings"] == [], full["findings"]
    assert all(b["y1"] > top + 5 for b, top in zip(boxes(full), bar_tops(full)))
    # shown smaller, their digits would be under 6.5 px: each goes just above its own bar
    assert small["scale"] < 0.9 and small["findings"] == [], small["findings"]
    assert any("beyond the bar end" in n for n in small["notes"]), small["notes"]
    for b, top in zip(boxes(small), bar_tops(small)):
        assert top - 8 <= b["y1"] <= top, (b, top)
    # off its bar, a white value is drawn in the theme's text colour, not left white on white
    rep = _measure(scene, sizes=((600, 720),), export_dir=tmp_path)[0]
    img = plt.imread(rep["export_png"])
    for b in boxes(rep):
        assert _has_colour(img[int(2 * b["y0"]):int(2 * b["y1"]) + 1, int(2 * b["x0"]):int(2 * b["x1"]) + 1], "#0f172a", tol=0.08), b
    # with the move switched off, the check reports the values left too small inside their bars
    html = IH.render_scene_html(scene).replace("const MOVE_SMALL_IN_BAR = true;", "const MOVE_SMALL_IN_BAR = false;")
    off = FC.check_figures({"off": html}, sizes=((600, 720),), themes=("light",))[0]
    found = [f for f in off["findings"] if f["kind"] == "small-in-bar"]
    assert found and found[0]["pairs"] == 2 and found[0]["px"] < 6.5 and found[0]["panel"] == "Panel B", off["findings"]


# ---- a value too small to read in a heat-map cell is reported, never moved ----

HEAT_RAMP = ["#f1f5f9", "#bfdbfe", "#93c5fd"]


def _heat_map_panel(panel, values):
    """Turn a made-up bar panel into a 2 x 2 heat map whose cells carry their values in dark text."""
    bars, texts = [], []
    label = {"coord": "data", "size": 6.5, "color": "#111111", "alpha": 1, "italic": False, "bold": False,
             "ha": "center", "va": "middle"}
    k = 0
    for i, col in enumerate(["col 1", "col 2"]):
        for j, row in enumerate(["row 1", "row 2"]):
            v = values[k]
            k += 1
            bars.append({"x": i + 0.5, "y": j + 0.5, "w": 1.0, "h": 1.0, "fill": HEAT_RAMP[min(2, int(v * 3))], "alpha": 1,
                         "stroke": "#ffffff", "stroke_alpha": 0.6, "meta": {"x_category": col, "y_category": row, "value": v}})
            texts.append({**label, "text": f"{v:.2f}", "x": i + 1.0, "y": j + 1.0})
    panel.update({
        "layers": [{"type": "bar", "id": panel["id"] + "_heat", "label": "", "has_label": False, "color": HEAT_RAMP[-1],
                    "color_scale": "continuous", "label_col": "x_category", "link_keys": [], "bars": bars}],
        "xlim": [0.5, 2.5], "ylim": [0.5, 2.5], "xgrid": False, "ygrid": False, "texts": texts,
        "xticks": {"pos": [1, 2], "labels": ["col 1", "col 2"]}, "yticks": {"pos": [1, 2], "labels": ["row 1", "row 2"]},
        "legend": [{"label": "Made-up score", "kind": "ramp", "ramp": HEAT_RAMP, "vmin": "0.0", "vmax": "1.0", "key": True}],
    })
    return panel


def _heat_maps(n_panels=1):
    """The made-up six-panel figure with its first ``n_panels`` bar panels turned into heat maps."""
    scene = demo_scene()
    values = [[0.12, 0.47, 0.63, 0.88], [0.21, 0.35, 0.74, 0.96], [0.05, 0.52, 0.69, 0.81],
              [0.18, 0.44, 0.57, 0.92], [0.27, 0.39, 0.66, 0.85]]
    for i in range(1, 1 + n_panels):
        _heat_map_panel(scene["panels"][i], values[i - 1])
    return scene


_CELL_FINDING = "if (onBar && under && under.cell && a.digit * state.scale < MIN_BAR_DIGIT_PX"


@needs_browser
def test_a_value_too_small_to_read_in_a_heat_map_cell_is_reported_and_stays_in_its_cell():
    scene = _heat_maps(1)
    html = IH.render_scene_html(scene)
    reps = FC.check_figures({"heat": html}, sizes=((860, 720), (600, 720)), themes=("light", "dark"))
    for rep in reps:
        cells = sorted((b for b in rep["label_boxes"] if b["panel"] == "Panel B"), key=lambda b: (b["x0"], -b["y0"]))
        assert len(cells) == 4, rep["label_boxes"]
        r = rep["panels"][1]["rect"]
        for b, (i, j) in zip(cells, [(0, 0), (0, 1), (1, 0), (1, 1)]):
            cx, cy = r["x"] + r["w"] * (i + 0.5) / 2, r["y"] + r["h"] * (1 - (j + 0.5) / 2)
            # each value stays centred in its own cell, at every size and in either theme
            assert abs((b["x0"] + b["x1"]) / 2 - cx) <= 2 and abs((b["y0"] + b["y1"]) / 2 - cy) <= 2, (rep["frame"], b, cx, cy)
        assert not any("beyond the bar end" in n for n in rep["notes"]), rep["notes"]
        if rep["frame"][0] == 860:
            # shown at full size the digits are big enough: nothing to report
            assert rep["scale"] == 1 and rep["findings"] == [], rep["findings"]
        else:
            # shown smaller, their digits are under 6.5 px: reported, panel by panel, and nothing else
            assert rep["scale"] < 0.9, rep["scale"]
            assert [f["kind"] for f in rep["findings"]] == ["small-in-cell"], rep["findings"]
            f = rep["findings"][0]
            assert f["panel"] == "Panel B" and f["pairs"] == 4 and f["px"] < 6.5, f
            assert "stays in its cell" in f["message"], f
    # the report steers nothing: with the finding switched off the same width is chosen
    assert html.count(_CELL_FINDING) == 1
    off = FC.check_figures({"off": html.replace(_CELL_FINDING, "if (false && onBar && under && under.cell && a.digit * state.scale < MIN_BAR_DIGIT_PX")},
                           sizes=((600, 720),), themes=("light",))[0]
    small = [r for r in reps if r["frame"][0] == 600 and r["theme"] == "light"][0]
    assert off["findings"] == [] and off["scale"] == small["scale"] and off["width"] == small["width"], (off, small["scale"])


# ---- a value left too small only breaks a tie in the drawing-width choice ----

def _bars_of_height(h, text):
    """The made-up six-panel figure; panels B to F each hold two bars of height ``h`` (the axis
    ends at 103), each with the value ``text`` printed upright inside near its top, in white."""
    scene = demo_scene()
    label = {"coord": "data", "size": 6.5, "color": "#ffffff", "alpha": 1, "italic": False, "bold": True,
             "ha": "right", "va": "middle", "angle": 90}
    for panel in scene["panels"][1:]:
        layer = panel["layers"][0]
        layer["bars"] = [dict(layer["bars"][0], y=0.0, h=h), dict(layer["bars"][1], y=0.0, h=h)]
        panel["layers"] = [layer]
        panel["texts"] = [{**label, "text": text, "x": 1.0, "y": h - 3}, {**label, "text": text, "x": 2.0, "y": h - 3}]
    return scene


def _full_height_bars():
    """Bars that fill the panel's height: above and below them is outside the panel, so a value
    shown too small has no clear spot beyond its bar end."""
    return _bars_of_height(103.0, "50.0")


@needs_browser
@pytest.mark.parametrize("where", ["bar", "cell"])
def test_a_value_left_too_small_only_breaks_a_tie_in_the_drawing_width_choice(where):
    # At 600 px the five small panels have their titles cut short when the figure is laid out
    # at the frame's own width; laid out wider and shown smaller, nothing is cut, but the
    # values in panels B to F are then too small to read and cannot move.
    scene, kind = (_full_height_bars(), "small-in-bar") if where == "bar" else (_heat_maps(5), "small-in-cell")
    html = IH.render_scene_html(scene)
    rule = "n: f.length - small - cell, small, cell,"
    old_rule = "n: f.length - cell, small: 0, cell," if where == "bar" else "n: f.length - small, small, cell: 0,"
    assert html.count(rule) == 1
    new = FC.check_figures({"new": html}, sizes=((600, 720),), themes=("light",))[0]
    old = FC.check_figures({"old": html.replace(rule, old_rule)}, sizes=((600, 720),), themes=("light",))[0]
    # the viewer chooses the wider drawing: nothing is cut, and the small values are reported
    assert new["scale"] < 0.9, new["scale"]
    assert {f["kind"] for f in new["findings"]} == {kind}, new["findings"]
    assert sorted(f["panel"] for f in new["findings"]) == [f"Panel {c}" for c in "BCDEF"], new["findings"]
    assert not any("beyond the bar end" in n for n in new["notes"]), new["notes"]
    # counted as a full finding, the small values tie with the cut titles and the narrower
    # drawing wins: the titles are cut short. That is what the tie-break prevents.
    assert old["scale"] == 1, old["scale"]
    assert "cut-short" in _kinds(old) and kind not in _kinds(old), old["findings"]


_TIE_BY_SMALL = """          const better = score !== best.score ? score < best.score
            : t.small !== best.small ? t.small < best.small
            : t.cell !== best.cell ? t.cell < best.cell : d < best.d;"""
_TIE_BY_WIDTH = "          const better = score !== best.score ? score < best.score : d < best.d;"


@needs_browser
def test_between_equally_good_widths_the_one_that_leaves_fewer_values_too_small_wins():
    # Panels grow with the drawing and the text does not, so above a bar of a given height
    # there is room for its value only once the drawing is laid out wide enough. Where that
    # happens depends on how wide the font draws the text, which differs between machines,
    # so a range of made-up bar heights is tried. (Values in heat-map cells never move, so a
    # wider drawing never leaves fewer of them small; the same comparison is not possible there.)
    heights = range(60, 90, 2)
    figs = {}
    for h in heights:
        html = IH.render_scene_html(_bars_of_height(float(h), "50.0 (n = 12)"))
        assert html.count(_TIE_BY_SMALL) == 1
        figs[f"rule_{h}"] = html
        figs[f"plain_{h}"] = html.replace(_TIE_BY_SMALL, _TIE_BY_WIDTH)      # ties go to the narrower width only
    reps = {r["figure"]: r for r in FC.check_figures(figs, sizes=((600, 720),), themes=("light",))}
    differ = [h for h in heights if reps[f"rule_{h}"]["scale"] != reps[f"plain_{h}"]["scale"]]
    assert differ, {h: (reps[f"rule_{h}"]["scale"], reps[f"plain_{h}"]["scale"]) for h in heights}
    for h in differ:
        rule, plain = reps[f"rule_{h}"], reps[f"plain_{h}"]
        # ties going to the narrower width: nothing is cut, but every value is left too small in its bar
        assert _kinds(plain) == {"small-in-bar"}, (h, plain["findings"])
        # the tie-break: a wider drawing where each value fits just above its bar, nothing to report
        assert rule["scale"] < plain["scale"] and rule["findings"] == [], (h, rule["scale"], rule["findings"])
        assert any("beyond the bar end" in n for n in rule["notes"]), (h, rule["notes"])
