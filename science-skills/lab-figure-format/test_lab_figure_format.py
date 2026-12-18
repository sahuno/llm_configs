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


def test_click_a_dot_igv_bridge_and_server(tmp_path):
    """Verify genomic auto-detection, IGV manifest/embedded tracks, live server, and JS syntax."""
    import importlib.util
    import urllib.request
    import threading

    from pathlib import Path
    skill_dir = Path(_HERE)
    igv_bridge_path = skill_dir / "igv_bridge.py"
    spec_b = importlib.util.spec_from_file_location("_test_igv_bridge", igv_bridge_path)
    igv_bridge = importlib.util.module_from_spec(spec_b)
    spec_b.loader.exec_module(igv_bridge)

    srv_path = skill_dir / "igv_locus_server.py"
    spec_s = importlib.util.spec_from_file_location("_test_igv_server", srv_path)
    igv_srv = importlib.util.module_from_spec(spec_s)
    spec_s.loader.exec_module(igv_srv)

    # 1. Parse locus strings cleanly
    p1 = igv_bridge.parse_locus_string("IAPEz-int.1.chr11:105919071-105924386.-")
    assert p1 == {"chr": "chr11", "start": 105919071, "end": 105924386, "strand": "-"}
    assert igv_bridge.normalize_genome_name("GRCm39") == "mm39"

    # 2. Non-genomic plot must NOT include IGV drawer bloat
    fig_ng, ax_ng = plt.subplots(figsize=figure_size("single"))
    sc_ng = ax_ng.scatter([1, 2, 3], [4, 5, 6])
    attach_point_data(sc_ng, {"sample": ["S1", "S2", "S3"], "score": [1.0, 2.0, 3.0]}, label_col="sample")
    ng_dir = tmp_path / "nongeno"
    save_figure(fig_ng, "non_genomic", outdir=str(ng_dir), formats=("html",), verbose=False)
    plt.close(fig_ng)
    ng_html = (ng_dir / "html" / "non_genomic.html").read_text(encoding="utf-8")
    assert "igv-drawer" not in ng_html
    assert "igv" not in _extract_scene(ng_dir / "html" / "non_genomic.html")

    # 3. Genomic volcano plot with manifest + synthetic embedded mini-track
    gal_dir = tmp_path / "igv_gallery"
    (gal_dir / "png").mkdir(parents=True)
    # 1x1 valid PNG stub
    png_stub = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    (gal_dir / "png" / "ervk_0001.png").write_bytes(png_stub)
    man_tsv = gal_dir / "master_gallery_manifest.tsv"
    man_tsv.write_text(
        "#uid\tlocus\tchr\tstart\tend\twindow\timg_rel\n"
        "ervk_0001\tIAPEz-int.1.chr11:105919071-105924386.-\tchr11\t105919071\t105924386\tchr11:105917071-105926386\tpng/ervk_0001.png\n",
        encoding="utf-8",
    )

    emb_track = {
        "schema": "lab-igv-window/v1",
        "genome": "mm39",
        "chr": "chr11",
        "ws": 105917071,
        "we": 105926386,
        "target_start": 105919071,
        "target_end": 105924386,
        "target_strand": "-",
        "nbins": 40,
        "tracks": [{
            "name": "DMSO",
            "color": "#0072b2",
            "cov_p": [2] * 40,
            "cov_m": [15 if 10 <= i <= 30 else 1 for i in range(40)],
            "ymax": 30,
            "n_reads": 42,
            "n_shown": 2,
            "n_mapq0": 4,
            "junctions": [[105919500, 105921000, 6, 1]],
            "reads": [
                {"s": 105919100, "e": 105921200, "r": 0, "st": 1, "mq": 60, "b": [[105919100, 105919500], [105921000, 105921200]], "q": "read_1"},
                {"s": 105920000, "e": 105923000, "r": 1, "st": 0, "mq": 0, "b": [[105920000, 105923000]], "q": "read_2"},
            ],
            "n_rows": 2,
        }],
        "annotations": [{"name": "RetroEM", "color": "#d55e00", "features": [{"s": 105919071, "e": 105924386, "name": "IAPEz-int", "strand": "-", "blocks": []}]}],
    }

    fig_g, ax_g = plt.subplots(figsize=figure_size("wide"))
    sc_g = ax_g.scatter([-1.45, 2.92], [37.2, 18.5], c=["#0072B2", "#D55E00"])
    attach_point_data(
        sc_g,
        {
            "locus": ["IAPEz-int.1.chr11:105919071-105924386.-", "IAPEY4_I.1.chr7:47773871-47782189.-"],
            "subfamily": ["IAPEz-int", "IAPEY4_I"],
            "chr": ["chr11", "chr7"],
            "start": [105919071, 47773871],
            "end": [105924386, 47782189],
            "strand": ["-", "-"],
        },
        label_col="locus",
        link_key=["locus", "subfamily"],
    )
    g_dir = tmp_path / "geno_fig"
    save_figure(
        fig_g,
        "volcano_igv",
        outdir=str(g_dir),
        formats=("html",),
        verbose=False,
        igv={
            "genome": "mm39",
            "manifest": str(man_tsv),
            "embedded_tracks": {"IAPEz-int.1.chr11:105919071-105924386.-": emb_track},
        },
    )
    plt.close(fig_g)
    g_html_path = g_dir / "html" / "volcano_igv.html"
    v = verify_interactive_html(str(g_html_path))
    assert v["ok"], f"IGV HTML failed verification: {v}"
    assert v["external_refs"] == []
    scene_g = _extract_scene(g_html_path)
    assert scene_g["igv"]["enabled"] is True
    assert scene_g["igv"]["genome"] == "mm39"
    assert scene_g["igv"]["snapshot_count"] >= 2
    assert scene_g["igv"]["embedded_count"] == 1

    # Node JS syntax check on IGV-enabled HTML
    node = shutil.which("node")
    if node:
        scripts = re.findall(r"<script>(.*?)</script>", g_html_path.read_text(encoding="utf-8"), flags=re.S)
        assert len(scripts) == 1
        js_file = tmp_path / "volcano_igv.js"
        js_file.write_text(scripts[0], encoding="utf-8")
        r = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr

    # 4. Live HTTP server test (using pure in-memory BED annotation — works without pysam too)
    bed_file = tmp_path / "te.bed"
    bed_file.write_text("#chrom\tstart\tend\tname\tscore\tstrand\nchr11\t105919071\t105924386\tIAPEz-int\t1\t-\n", encoding="utf-8")
    eng = igv_srv.LocusTrackEngine(genome="mm39", bam_specs=[], annotation_specs=[{"name": "TEs", "path": str(bed_file)}])
    srv = igv_srv.serve_igv_locus_server(eng, host="127.0.0.1", port=0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/health", timeout=3) as resp:
            assert resp.headers.get("Access-Control-Allow-Origin") == "*"
            h = json.loads(resp.read().decode("utf-8"))
            assert h["ok"] is True and h["genome"] == "mm39"
        with opener.open(f"http://127.0.0.1:{port}/window?chr=chr11&start=105917071&end=105926386", timeout=3) as resp:
            assert resp.headers.get("X-Cache") == "MISS"
            w = json.loads(resp.read().decode("utf-8"))
            assert len(w["annotations"][0]["features"]) == 1
        with opener.open(f"http://127.0.0.1:{port}/window?chr=chr11&start=105917071&end=105926386", timeout=3) as resp:
            assert resp.headers.get("X-Cache") == "HIT"
    finally:
        srv.shutdown()
        srv.server_close()

    # 5. Turbo batch script generator test
    turbo_path = skill_dir.parent.parent / "plugins" / "bio-skills" / "skills" / "igv-batch-gallery" / "scripts" / "igv_batch_turbo.py"
    spec_t = importlib.util.spec_from_file_location("_test_igv_turbo", turbo_path)
    turbo = importlib.util.module_from_spec(spec_t)
    spec_t.loader.exec_module(turbo)
    btxt = turbo.build_turbo_batch_script(
        genome="mm39",
        snapshot_dir="/tmp/png",
        mini_bams=["/tmp/t0.bam", "/tmp/t1.bam"],
        bed_tracks=["/tmp/te.bed"],
        loci=[
            {"uid": "u1", "chr": "chr11", "ws": 100, "we": 500, "png_name": "u1.png"},
            {"uid": "u2", "chr": "chr2", "ws": 200, "we": 900, "png_name": "u2.png"},
        ],
        ymax_by_uid={"u1": 120, "u2": 40},
    )
    assert "\nnew\n" not in btxt
    assert btxt.count("load /tmp/t0.bam") == 1
    assert "goto chr11:100-500" in btxt and "setDataRange 0,120" in btxt and "snapshot u1.png" in btxt


def test_igv_multi_project_router_and_auth_token(tmp_path):
    """Verify multi-project ?config= routing and X-IGV-Token 403 enforcement."""
    import importlib.util
    import threading
    import urllib.error
    import urllib.request
    from pathlib import Path

    srv_path = Path(_HERE) / "igv_locus_server.py"
    spec_s = importlib.util.spec_from_file_location("_test_igv_srv_auth", srv_path)
    igv_srv = importlib.util.module_from_spec(spec_s)
    spec_s.loader.exec_module(igv_srv)

    bed_a = tmp_path / "proj_a.bed"
    bed_a.write_text("#chrom\tstart\tend\tname\nchr11\t1000\t2000\tLocusA\n", encoding="utf-8")
    cfg_a = tmp_path / "proj_a.json"
    cfg_a.write_text(json.dumps({"genome": "mm39", "bams": [], "annotations": [{"name": "A", "path": str(bed_a)}]}), encoding="utf-8")

    bed_b = tmp_path / "proj_b.bed"
    bed_b.write_text("#chrom\tstart\tend\tname\nchr7\t5000\t6000\tLocusB\n", encoding="utf-8")
    cfg_b = tmp_path / "proj_b.json"
    cfg_b.write_text(json.dumps({"genome": "hg38", "bams": [], "annotations": [{"name": "B", "path": str(bed_b)}]}), encoding="utf-8")

    eng = igv_srv.LocusTrackEngine(genome="mm39")
    token = "secret_test_token_123"
    srv = igv_srv.serve_igv_locus_server(
        eng,
        host="127.0.0.1",
        port=0,
        auth_token=token,
        allowed_roots=[str(tmp_path)],
    )
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        # Missing token must 403
        with pytest.raises(urllib.error.HTTPError) as ei:
            opener.open(f"http://127.0.0.1:{port}/health", timeout=3)
        assert ei.value.code == 403

        # Valid token routes Project A and Project B through the SAME server
        req_a = urllib.request.Request(
            f"http://127.0.0.1:{port}/window?chr=chr11&start=500&end=2500&config={cfg_a}",
            headers={"X-IGV-Token": token},
        )
        with opener.open(req_a, timeout=3) as r:
            wa = json.loads(r.read().decode("utf-8"))
        assert wa["genome"] == "mm39"
        assert wa["annotations"][0]["features"][0]["name"] == "LocusA"

        req_b = urllib.request.Request(
            f"http://127.0.0.1:{port}/window?chr=chr7&start=4500&end=6500&config={cfg_b}",
            headers={"X-IGV-Token": token},
        )
        with opener.open(req_b, timeout=3) as r:
            wb = json.loads(r.read().decode("utf-8"))
        assert wb["genome"] == "hg38"
        assert wb["annotations"][0]["features"][0]["name"] == "LocusB"
    finally:
        srv.shutdown()
        srv.server_close()


def test_igv_autodiscover_config_and_portability_checks(tmp_path):
    """Auto-discover igv_tracks.json beside manifest, emit /gallery/ fallback, and flag missing/broken config_path."""
    from pathlib import Path
    gal = tmp_path / "igv_gallery"
    (gal / "png").mkdir(parents=True)
    (gal / "png" / "loc1.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    manifest = gal / "master_gallery_manifest.tsv"
    manifest.write_text(
        "locus\tchr\tstart\tend\timg_rel\n"
        "L1.1.chr1:1000-2000.+\tchr1\t1000\t2000\tpng/loc1.png\n",
        encoding="utf-8",
    )

    df = pd.DataFrame({"x": [1.5], "y": [3.2], "locus": ["L1.1.chr1:1000-2000.+"], "chr": ["chr1"], "start": [1000], "end": [2000]})
    fig, ax = plt.subplots(figsize=(4, 3))
    sc = ax.scatter(df["x"], df["y"])
    _MOD.attach_point_data(sc, df, label_col="locus")

    # 1. Without igv_tracks.json -> verify_interactive_html surfaces portability warning
    out_no_cfg = tmp_path / "figs_no_cfg"
    paths1 = _MOD.save_figure(fig, "no_cfg", outdir=str(out_no_cfg), formats=("html",), igv={"genome": "mm39", "manifest": str(manifest)})
    chk1 = _MOD.verify_interactive_html(paths1[0])
    assert chk1["ok"] is True
    assert chk1["igv_enabled"] is True
    assert chk1["igv_config_path"] == ""
    assert any("no config_path" in w for w in chk1["igv_warnings"])

    # 2. Drop igv_tracks.json beside manifest -> auto-discovered, 0 warnings, /gallery/ fallback + live auto-switch present
    cfg_p = gal / "igv_tracks.json"
    cfg_p.write_text(json.dumps({
        "genome": "mm39",
        "gallery_dir": str(gal),
        "bams": [{"name": "CTRL", "path": str(tmp_path / "dummy.bam")}],
        "annotations": [],
    }), encoding="utf-8")
    out_auto = tmp_path / "figs_auto"
    paths2 = _MOD.save_figure(fig, "auto_cfg", outdir=str(out_auto), formats=("html",), igv={"genome": "mm39", "manifest": str(manifest)})
    chk2 = _MOD.verify_interactive_html(paths2[0])
    assert chk2["ok"] is True
    assert chk2["igv_config_path"] == str(cfg_p)
    assert chk2["igv_warnings"] == []
    html_txt = Path(paths2[0]).read_text(encoding="utf-8")
    assert "/gallery/${galleryRel}" in html_txt
    assert 'igvState.mode = "tracks"' in html_txt

    # 3. Explicit nonexistent config_path -> verify_interactive_html must FAIL
    out_bad = tmp_path / "figs_bad"
    paths3 = _MOD.save_figure(fig, "bad_cfg", outdir=str(out_bad), formats=("html",), igv={"genome": "mm39", "config_path": str(tmp_path / "missing.json")})
    chk3 = _MOD.verify_interactive_html(paths3[0])
    assert chk3["ok"] is False
    assert any("not found" in w for w in chk3["igv_warnings"])
    plt.close(fig)


def test_r_patchwork_multi_panel_and_extended_geoms(tmp_path):
    """Regression test: lab_figure_format.R must unpack nested patchwork + tile/errorbar/log10/coord_flip."""
    rscript = shutil.which("Rscript")
    if not rscript:
        cand = os.path.expanduser("~/miniforge3/envs/r-env/bin/Rscript")
        if os.path.exists(cand):
            rscript = cand
    if not rscript:
        pytest.skip("Rscript not available")
    probe = subprocess.run(
        [rscript, "-e", "stopifnot(requireNamespace('ggplot2', quietly=TRUE), requireNamespace('patchwork', quietly=TRUE), requireNamespace('jsonlite', quietly=TRUE))"],
        capture_output=True, text=True,
    )
    if probe.returncode != 0:
        pytest.skip(f"R ggplot2/patchwork/jsonlite missing: {probe.stderr.strip()}")

    r_code = f"""
suppressPackageStartupMessages({{ library(ggplot2); library(patchwork) }})
source("{os.path.join(_HERE, 'lab_figure_format.R')}")
df_bar <- data.frame(arm = c("WT", "KO"), val = c(1.5, 4.2), se = c(0.2, 0.4))
p1 <- ggplot(df_bar, aes(arm, val, fill = arm)) + geom_col() + geom_errorbar(aes(ymin = val - se, ymax = val + se)) + labs(title = "A. Panel A")
df_hm <- expand.grid(col = c("M1", "M2"), row = c("C1", "C2")); df_hm$r <- c(-0.4, 0.7, 0.2, -0.3)
p2 <- ggplot(df_hm, aes(col, row, fill = r)) + geom_tile() + geom_text(aes(label = sprintf("%+.2f", r))) + labs(title = "B. Panel B")
df_f <- data.frame(s = factor(c("S1", "S2")), hr = c(0.75, 1.45), lo = c(0.55, 1.15), hi = c(0.98, 1.85))
p3 <- ggplot(df_f, aes(hr, s)) + geom_vline(xintercept = 1) + geom_segment(aes(x = lo, xend = hi, yend = s)) + geom_point() + scale_x_log10() + labs(title = "C. Panel C")
df_b <- data.frame(g = rep(c("A", "B"), each = 8), y = c(1:8, 11:18))
p4 <- ggplot(df_b, aes(g, y)) + geom_boxplot() + coord_flip() + labs(title = "D. Panel D")
pw <- (p1 | p2) / wrap_elements(p3 | p4) + plot_annotation(title = "Patchwork Test")
save_figure_4fmt(pw, "pw_test", outdir = "{tmp_path}", width = 9, height = 6, formats = c("png", "pdf", "svg", "html"), verbose = FALSE)
"""
    res = subprocess.run([rscript, "-e", r_code], capture_output=True, text=True)
    assert res.returncode == 0, f"R failed:\n{res.stdout}\n{res.stderr}"
    html_p = tmp_path / "html" / "pw_test.html"
    assert html_p.exists()
    ver = verify_interactive_html(str(html_p))
    assert ver["ok"] is True
    assert ver["panels"] == 4
    sc = _extract_scene(html_p)
    assert sc["title"] == "Patchwork Test"
    titles = [p["title"] for p in sc["panels"]]
    assert titles == ["Panel A", "Panel B", "Panel C", "Panel D"]
    assert sc["panels"][1]["layers"][0]["type"] == "bar"  # GeomTile
    assert len(sc["panels"][1]["texts"]) == 4             # GeomText
    assert sc["panels"][2]["xscale"] == "log"
    assert sc["panels"][2]["xlim"][0] > 0.3 and sc["panels"][2]["xlim"][1] > 1.5
    assert sc["panels"][3]["xlim"][1] > 15.0              # coord_flip swapped y->x



def test_host_page_can_ask_figure_to_mark_items_by_name(tmp_path):
    """A host page (a manuscript whose text names a gene) can post
    {type: "lab-figure-mark", names: [...]} and the figure marks every item
    whose label contains that name as a whole word. Made-up data only."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=figure_size("wide", height=3.2))
    sc = ax1.scatter([1.0, 2.0, 3.0, 4.0], [1.0, 2.0, 3.0, 4.0], s=18, label="genes")
    attach_point_data(
        sc,
        pd.DataFrame({"gene": ["IFNG", "IFNGR1", "B2", "B2_Mm1a"]}),
        label_col="gene",
        link_key="gene",
    )
    ax1.set_title("Scatter")
    ax2.bar([0, 1, 2], [3, 5, 4], color=["#0072B2", "#D55E00", "#999999"])
    ax2.set_xticks([0, 1, 2])
    ax2.set_xticklabels(["Cohort1 treated IFNG", "Cohort1 control", "IFNGR1 mRNA"])
    ax2.set_title("Bars")
    save_figure(fig, "mark_by_name", outdir=str(tmp_path), verbose=False)
    plt.close(fig)

    html_path = tmp_path / "html" / "mark_by_name.html"
    text = html_path.read_text(encoding="utf-8")
    assert '"lab-figure-mark"' in text and '"lab-figure-marked"' in text
    assert "function markByName(" in text and "markByName: (names, panel)" in text
    # the older message for linked figures is still handled
    assert '"lab-figure-sync"' in text

    node = shutil.which("node")
    if node:
        scripts = [
            m.group(2)
            for m in re.finditer(r"<script(\s[^>]*)?>(.*?)</script>", text, flags=re.S)
            if not (m.group(1) and "application/json" in m.group(1))
        ]
        for i, js in enumerate(scripts):
            js_file = tmp_path / f"mark_{i}.js"
            js_file.write_text(js, encoding="utf-8")
            r = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True)
            assert r.returncode == 0, r.stderr
