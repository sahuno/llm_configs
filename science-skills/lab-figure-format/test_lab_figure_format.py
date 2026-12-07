"""Regression and scale-stress tests for lab-figure-format.

Run: pytest science-skills/lab-figure-format/test_kernel.py
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_SPEC = importlib.util.spec_from_file_location(
    "lab_figure_format_kernel", os.path.join(_HERE, "kernel.py")
)
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)

DEFAULT_FONT = _MOD.DEFAULT_FONT
FALLBACK_CHAIN = _MOD.FALLBACK_CHAIN
SIZE_LADDER = _MOD.SIZE_LADDER
attach_point_data = _MOD.attach_point_data
build_figure_atlas = _MOD.build_figure_atlas
check_print_size = _MOD.check_print_size
export_interactive_html = _MOD.export_interactive_html
figure_size = _MOD.figure_size
house_style = _MOD.house_style
rasterize_dense = _MOD.rasterize_dense
save_figure = _MOD.save_figure
verify_embedded_fonts = _MOD.verify_embedded_fonts
verify_interactive_html = _MOD.verify_interactive_html


def _extract_scene(html_path):
    text = open(html_path, "r", encoding="utf-8").read()
    m = re.search(r'<script id="figure-scene" type="application/json">(.*?)</script>', text, re.S)
    assert m is not None, "Missing embedded figure-scene JSON"
    return json.loads(m.group(1).replace("<\\/", "</"))


def test_default_save_figure_writes_all_four_formats(tmp_path):
    house_style(verbose=False)
    fig, ax = plt.subplots(figsize=figure_size("single"))
    rng = np.random.default_rng(42)
    x = rng.normal(0, 1.5, 250)
    y = rng.exponential(2.0, 250)
    sc = ax.scatter(x, y, s=12, c="#0072B2", label="Loci")
    attach_point_data(
        sc,
        pd.DataFrame({
            "gene": [f"GENE_{i}" for i in range(250)],
            "log2FC": x,
            "neg_log10_padj": y,
            "class": ["LINE1" if i % 2 == 0 else "SINE" for i in range(250)],
        }),
        label_col="gene",
    )
    ax.set_xlabel(r"$\log_2$ fold change")
    ax.set_ylabel(r"$-\log_{10}(\mathrm{FDR})$")
    ax.set_title("Volcano test")

    written = save_figure(fig, "volcano_demo", outdir=str(tmp_path), verbose=False)
    plt.close(fig)

    exts = [os.path.splitext(p)[1] for p in written]
    assert exts == [".png", ".pdf", ".svg", ".html"]
    for p in written:
        assert os.path.exists(p) and os.path.getsize(p) > 500

    html_path = tmp_path / "html" / "volcano_demo.html"
    ver = verify_interactive_html(str(html_path))
    assert ver["ok"] is True
    assert ver["panels"] == 1
    assert ver["total_points"] == 250
    assert ver["external_refs"] == []
    assert ver["has_canvas"] is True
    assert ver["has_reset"] is True
    assert ver["has_spatial_grid"] is True

    scene = _extract_scene(html_path)
    p0 = scene["panels"][0]
    assert "log₂" in p0["xlabel"]
    assert "−log₁₀(FDR)" in p0["ylabel"]
    layer = p0["layers"][0]
    assert layer["type"] == "scatter"
    assert layer["label_col"] == "gene"
    assert set(layer["meta"].keys()) >= {"gene", "log2FC", "neg_log10_padj", "class"}
    assert layer["meta"]["class"]["kind"] == "cat"


def test_100k_point_volcano_stays_fast_compact_and_clickable_after_rasterize(tmp_path):
    """Genomics-scale stress test: 100,000 loci with rasterize_dense(ax)."""
    rng = np.random.default_rng(7)
    n = 100_000
    x = rng.normal(0, 1.4, n).astype(np.float32)
    y = rng.exponential(1.8, n).astype(np.float32)
    colors = np.where((np.abs(x) > 2.5) & (y > 4.0), "#D55E00", "#999999")
    subfamilies = rng.choice(["L1MdF_I", "B2_Mm1a", "IAPEz-int", "MERVL-int", "AluY"], size=n)

    fig, ax = plt.subplots(figsize=figure_size("single"))
    sc = ax.scatter(x, y, s=4, c=colors, alpha=0.65, label="TE loci")
    attach_point_data(sc, {"subfamily": subfamilies, "log2FC": x}, label_col="subfamily")
    ax.axhline(4.0, linestyle="--", color="#64748b", linewidth=0.8)
    ax.axvline(-2.5, linestyle="--", color="#64748b", linewidth=0.8)
    ax.axvline(2.5, linestyle="--", color="#64748b", linewidth=0.8)

    # Rasterize for vector export -- HTML must STILL preserve all 100,000 clickable points!
    assert rasterize_dense(ax, threshold=2000) == 1

    t0 = time.perf_counter()
    out = save_figure(fig, "stress_100k", outdir=str(tmp_path), verbose=False)
    elapsed = time.perf_counter() - t0
    plt.close(fig)

    html_path = tmp_path / "html" / "stress_100k.html"
    ver = verify_interactive_html(str(html_path))
    assert ver["ok"] is True
    assert ver["total_points"] == n
    # Memory & disk budget: 100k points with packed Float32 + deflate must be < 2.5 MB
    assert ver["size_kb"] < 2500, f"HTML bloated to {ver['size_kb']} kB"
    assert elapsed < 15.0, f"Export too slow: {elapsed:.2f}s"

    scene = _extract_scene(html_path)
    p0 = scene["panels"][0]
    assert len(p0["reflines"]) == 3
    layer = p0["layers"][0]
    assert layer["x"]["enc"] in ("raw", "deflate-raw")
    assert layer["color"]["mode"] == "palette"
    assert layer["color"]["idx"]["enc"] == "deflate-raw"
    assert len(layer["color"]["palette"]) == 2
    assert layer["meta"]["subfamily"]["kind"] == "cat"


def test_multipanel_shared_axes_log_heatmap_bars_polygons_and_nans(tmp_path):
    """Verify multi-panel figures with every major plot type and NaN/Inf values."""
    fig = plt.figure(figsize=figure_size("wide", height=5.2))
    gs = fig.add_gridspec(2, 2, wspace=0.35, hspace=0.4)

    # Panel A: log-scale line + fill_between + NaN/Inf values
    ax_a = fig.add_subplot(gs[0, 0])
    xs = np.array([1.0, 10.0, 100.0, 1000.0, np.nan, 10000.0])
    ys = np.array([0.5, 2.0, 8.0, 32.0, 10.0, np.inf])
    ax_a.plot(xs, ys, "-o", color="#0072B2", label="Signal")
    ax_a.fill_between([1.0, 10.0, 100.0, 1000.0], [0.3, 1.4, 6.0, 24.0], [0.7, 2.6, 10.0, 40.0], alpha=0.2, color="#0072B2")
    ax_a.set_xscale("log")
    ax_a.set_yscale("log")
    ax_a.set_title("Dose curve")

    # Panel B: shared X scatter with ax.text auto-linked to nearest dot
    ax_b = fig.add_subplot(gs[0, 1], sharex=ax_a)
    ax_b.scatter([10.0, 100.0, 1000.0], [1.2, 4.5, 2.8], c="#D55E00", s=24, label="Replicates")
    ax_b.text(100.0, 4.5, "TP53", style="italic", fontsize=7)
    ax_b.set_title("Linked annotation")

    # Panel C: categorical bar chart
    ax_c = fig.add_subplot(gs[1, 0])
    cats = ["DMSO", "CKi", "QSTAT", "Combo"]
    vals = [1.0, 2.4, 3.1, 6.8]
    bars = ax_c.bar(range(len(cats)), vals, color=["#999999", "#0072B2", "#E69F00", "#D55E00"])
    attach_point_data(bars, {"condition": cats, "fold_enrichment": vals}, label_col="condition")
    ax_c.set_xticks(range(len(cats)))
    ax_c.set_xticklabels(cats)
    ax_c.set_title("Conditions")

    # Panel D: heatmap with colorbar
    ax_d = fig.add_subplot(gs[1, 1])
    mat = np.arange(12, dtype=float).reshape(3, 4)
    mat[1, 2] = np.nan
    im = ax_d.imshow(mat, cmap="viridis", aspect="auto")
    ax_d.set_xticks(range(4))
    ax_d.set_xticklabels(["S1", "S2", "S3", "S4"])
    ax_d.set_yticks(range(3))
    ax_d.set_yticklabels(["L1", "B2", "IAP"])
    ax_d.set_title("TE expression")
    fig.colorbar(im, ax=ax_d, label="Z-score")

    html_path = tmp_path / "multipanel.html"
    export_interactive_html(fig, str(html_path), title="Multi-panel suite", notes="Seed 42")
    plt.close(fig)

    ver = verify_interactive_html(str(html_path))
    assert ver["ok"] is True
    assert ver["panels"] == 4

    scene = _extract_scene(html_path)
    assert scene["dropped_nonfinite"] == 2
    assert len(scene["colorbars"]) == 1
    p_a, p_b, p_c, p_d = scene["panels"]
    assert p_a["xscale"] == "log" and p_a["yscale"] == "log"
    assert p_a["sharex"] is not None and p_a["sharex"] == p_b["sharex"]
    assert any(l["type"] == "polygon" for l in p_a["layers"])
    assert any(l["type"] == "line" for l in p_a["layers"])
    # Auto-linked TP53 text annotation on Panel B scatter
    b_scatter = next(l for l in p_b["layers"] if l["type"] == "scatter")
    assert "annotation" in b_scatter["meta"]
    assert p_c["xticks"]["labels"] == cats
    assert any(l["type"] == "bar" for l in p_c["layers"])
    assert any(l["type"] == "heatmap" for l in p_d["layers"])


def test_generated_javascript_passes_node_syntax_check(tmp_path):
    """Ensure the inline JavaScript in the emitted HTML parses cleanly in Node."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    fig, ax = plt.subplots(figsize=figure_size("single"))
    ax.scatter([1, 2, 3], [4, 5, 6])
    html_path = tmp_path / "js_check.html"
    export_interactive_html(fig, str(html_path))
    plt.close(fig)

    text = html_path.read_text(encoding="utf-8")
    scripts = re.findall(r"<script>(.*?)</script>", text, flags=re.S)
    assert len(scripts) == 1
    js_file = tmp_path / "viewer.js"
    js_file.write_text(scripts[0], encoding="utf-8")
    r = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_house_style_constants_preserved_for_plate_gate():
    """Guard contract tested by print-plate-assembly/test_kernel.py."""
    assert DEFAULT_FONT == "Arial"
    assert FALLBACK_CHAIN[0] == "Arial"
    assert SIZE_LADDER == (8, 7, 6)


def test_cross_panel_linking_lineage_and_run_atlas_with_staleness(tmp_path):
    """End-to-end test: linked multi-panel figure + sibling figure + Run Atlas DAG + staleness."""
    run_dir = tmp_path / "20261206_mm10_te_demo"
    fig_dir = run_dir / "figures"
    data_tsv = run_dir / "deseq2_te.tsv"
    script_py = run_dir / "01_plot_te.py"
    run_dir.mkdir(parents=True)
    data_tsv.write_text("locus_id\tsubfamily\tlog2FC\n", encoding="utf-8")
    script_py.write_text("# plot script\n", encoding="utf-8")

    # Figure 1: 2-panel linked volcano + subfamily heatmap
    fig1, (ax1, ax2) = plt.subplots(1, 2, figsize=figure_size("wide", height=3.2))
    sc = ax1.scatter([-2.1, 3.4, 3.8], [5.2, 9.1, 11.4], c=["#0072B2", "#D55E00", "#D55E00"], s=18, label="TE loci")
    attach_point_data(
        sc,
        pd.DataFrame({
            "locus_id": ["L1_a", "L1MdF_I_loc1", "B2_Mm1a_loc2"],
            "subfamily": ["L1MdA_I", "L1MdF_I", "B2_Mm1a"],
        }),
        label_col="locus_id",
        link_key=["locus_id", "subfamily"],
    )
    ax1.set_title("Volcano")
    ax2.imshow(np.array([[1.2, 2.3], [0.4, 1.9]]), cmap="RdBu_r", aspect="auto")
    ax2.set_yticks([0, 1])
    ax2.set_yticklabels(["B2_Mm1a", "L1MdF_I"])
    ax2.set_xticks([0, 1])
    ax2.set_xticklabels(["DMSO", "Combo"])
    ax2.set_title("Heatmap")

    save_figure(
        fig1, "te_volcano", outdir=str(fig_dir), verbose=False,
        link_key="subfamily",
        upstream=[str(data_tsv)],
        script=str(script_py),
        linked_figures=[{"stem": "te_bars", "title": "Class Bars", "path": "te_bars.html", "relation": "companion"}],
        downstream=["docs/manuscript/figures/plate_fig1.pdf"],
    )
    plt.close(fig1)

    # Verify lineage, link_keys, entities, and cross-figure sync hooks in Figure 1
    f1_html = fig_dir / "html" / "te_volcano.html"
    scene1 = _extract_scene(f1_html)
    assert scene1["link_keys"] == ["subfamily"]
    assert scene1["lineage"]["upstream"] == [str(data_tsv)]
    assert scene1["lineage"]["linked_figures"][0]["stem"] == "te_bars"
    assert scene1["lineage"]["downstream"] == ["docs/manuscript/figures/plate_fig1.pdf"]
    assert "B2_Mm1a" in scene1["entities"]
    f1_text = f1_html.read_text(encoding="utf-8")
    assert "lab-figure-select" in f1_text and "lab-figure-sync" in f1_text and "applyUrlHash" in f1_text

    # Figure 2: companion bar chart sharing the same upstream input
    fig2, ax_b = plt.subplots(figsize=figure_size("single"))
    bars = ax_b.bar([0, 1], [120, 85], color=["#D55E00", "#0072B2"])
    attach_point_data(bars, {"subfamily": ["B2_Mm1a", "L1MdF_I"], "count": [120, 85]}, label_col="subfamily", link_key="subfamily")
    ax_b.set_xticks([0, 1])
    ax_b.set_xticklabels(["B2_Mm1a", "L1MdF_I"])
    save_figure(fig2, "te_bars", outdir=str(fig_dir), verbose=False, upstream=[str(data_tsv)], script=str(script_py))
    plt.close(fig2)

    # Touch upstream TSV 5 seconds into the future to verify staleness detection
    future = time.time() + 5.0
    os.utime(data_tsv, (future, future))

    atlas_res = build_figure_atlas(run_dir)
    assert atlas_res["figures"] == 2
    assert atlas_res["inputs"] == 1
    assert atlas_res["scripts"] == 1
    assert atlas_res["edges"] >= 4
    assert set(atlas_res["stale_figures"]) == {"te_volcano", "te_bars"}

    atlas_path = tmp_path / "20261206_mm10_te_demo" / "figures" / "html" / "index.html"
    assert atlas_path.exists()
    atlas_text = atlas_path.read_text(encoding="utf-8")
    assert not re.findall(r'(?:src|href)\s*=\s*["\']https?://[^"\']+["\']', atlas_text, flags=re.I)

    node = shutil.which("node")
    if node:
        scripts = re.findall(r"<script>(.*?)</script>", atlas_text, flags=re.S)
        assert len(scripts) == 1
        js_file = tmp_path / "atlas.js"
        js_file.write_text(scripts[0], encoding="utf-8")
        r = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
