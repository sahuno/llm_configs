"""Interactive Run Figure Atlas, Dependency DAG, and Split-Screen Linked Viewer.

Scans a run directory (``results/<run>/`` or ``figures/``), reads
``figure_index.tsv`` (if present) plus embedded metadata inside every minted
``figures/html/*.html`` figure, computes upstream/downstream dependencies and
file-mtime staleness (blast radius), and compiles a single standalone offline
``figures/html/index.html`` with three modes:

  1. Gallery & Cross-Figure Search (deep-links right to matching genes/loci)
  2. Interactive Dependency DAG (Inputs -> Scripts -> Figures -> Linked/Plates)
  3. Split-Screen Linked Explorer (live cross-figure brushing via postMessage)
"""
from __future__ import annotations

import datetime as _dt
import html as _html
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

__all__ = ["collect_run_graph", "render_atlas_html", "build_figure_atlas"]


def _extract_scene_summary(html_path: Path) -> dict[str, Any]:
    """Read embedded scene JSON from a lab-figure-format HTML without unpacking binary arrays."""
    try:
        text = html_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return {}
    m = re.search(r'<script id="figure-scene" type="application/json">(.*?)</script>', text, flags=re.S)
    if not m:
        # Check cohort-overview interactive HTML payload
        m2 = re.search(r'<script id="d" type="application/json">(.*?)</script>', text, flags=re.S)
        if m2:
            try:
                d = json.loads(m2.group(1))
                ents = list(d.get("patients", []))[:200] + list(d.get("assays", []))
                return {
                    "stem": d.get("stem") or html_path.stem,
                    "title": (d.get("stem") or html_path.stem).replace("_", " "),
                    "panels": 1,
                    "total_points": len(d.get("patients", [])) * len(d.get("matrix", [])),
                    "entities": ents[:300],
                    "lineage": {},
                    "notes": "Cohort overview heatmap",
                }
            except Exception:
                return {}
        return {}
    try:
        scene = json.loads(m.group(1).replace("<\\/", "</"))
    except Exception:
        return {}
    return {
        "stem": scene.get("stem") or html_path.stem,
        "title": scene.get("title") or html_path.stem.replace("_", " "),
        "subtitle": scene.get("subtitle") or "",
        "notes": scene.get("notes") or "",
        "created_utc": scene.get("created_utc") or "",
        "panels": len(scene.get("panels", [])),
        "panel_titles": [p.get("title") or f"Panel {p.get('letter', '')}" for p in scene.get("panels", [])],
        "total_points": int(scene.get("total_points", 0)),
        "entities": list(scene.get("entities", []))[:400],
        "lineage": scene.get("lineage") or {},
        "metadata": scene.get("metadata") or {},
    }


def _read_figure_index(run_dir: Path) -> list[dict[str, str]]:
    """Parse figure_index.tsv (supports both 6-col and 7-col with depends_on)."""
    idx = run_dir / "figure_index.tsv"
    if not idx.exists():
        return []
    rows: list[dict[str, str]] = []
    header = ["figure", "script", "git_commit", "inputs", "date", "notes", "depends_on"]
    for line in idx.read_text(encoding="utf-8", errors="ignore").splitlines():
        if not line.strip():
            continue
        if line.startswith("#"):
            cols = [c.strip() for c in line.lstrip("#").split("\t")]
            if cols and cols[0] == "figure":
                header = cols
            continue
        parts = line.split("\t")
        row = {header[i]: (parts[i].strip() if i < len(parts) else "") for i in range(len(header))}
        rows.append(row)
    return rows


def _resolve_rel(from_dir: Path, target: Path) -> str:
    try:
        return os.path.relpath(str(target), str(from_dir)).replace("\\", "/")
    except ValueError:
        return str(target)


def _check_staleness(fig_path: Path, dep_paths: list[str], run_dir: Path) -> list[str]:
    """Return any upstream input/script paths whose mtime is newer than fig_path."""
    if not fig_path.exists():
        return []
    fig_mtime = fig_path.stat().st_mtime
    stale_by: list[str] = []
    for raw in dep_paths:
        if not raw or raw == "UNRECORDED":
            continue
        candidates = [Path(raw), run_dir / raw, run_dir.parent / raw, run_dir.parent.parent / raw]
        for cand in candidates:
            try:
                if cand.exists() and cand.is_file() and cand.stat().st_mtime > fig_mtime + 1.0:
                    stale_by.append(raw)
                    break
            except OSError:
                continue
    return stale_by


def collect_run_graph(run_dir: str | Path, out_html: str | Path | None = None) -> dict[str, Any]:
    """Scan a run or figures directory and return the full Atlas + Dependency DAG payload."""
    root = Path(run_dir).resolve()
    fig_dir = root / "figures" if (root / "figures").is_dir() else root
    html_dir = fig_dir / "html"
    out_path = Path(out_html).resolve() if out_html else (html_dir / "index.html")
    atlas_dir = out_path.parent

    manifest_rows = _read_figure_index(root)
    manifest_by_stem: dict[str, list[dict[str, str]]] = {}
    for row in manifest_rows:
        stem = Path(row.get("figure", "")).stem
        if stem:
            manifest_by_stem.setdefault(stem, []).append(row)

    # Discover every figure stem from html/, png/, pdf/, svg/, and manifest
    stems: dict[str, None] = {}
    for sub in ("html", "png", "pdf", "svg"):
        d = fig_dir / sub
        if d.is_dir():
            for p in sorted(d.iterdir()):
                if p.is_file() and p.name != out_path.name and not p.name.startswith("."):
                    stems[p.stem] = None
    for s in manifest_by_stem:
        if s != out_path.stem:
            stems[s] = None

    figures: list[dict[str, Any]] = []
    all_inputs: dict[str, dict[str, Any]] = {}
    all_scripts: dict[str, dict[str, Any]] = {}
    all_downstream: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, str]] = []
    seen_edges: set[tuple[str, str, str]] = set()

    def _add_edge(src: str, dst: str, kind: str):
        key = (src, dst, kind)
        if key not in seen_edges:
            seen_edges.add(key)
            edges.append({"from": src, "to": dst, "kind": kind})

    for stem in stems:
        formats: dict[str, str] = {}
        html_file: Path | None = None
        for fmt in ("html", "png", "pdf", "svg"):
            cand = fig_dir / fmt / f"{stem}.{fmt}"
            if cand.exists():
                formats[fmt] = _resolve_rel(atlas_dir, cand)
                if fmt == "html":
                    html_file = cand

        summary = _extract_scene_summary(html_file) if html_file else {}
        lin = summary.get("lineage") or {}
        m_rows = manifest_by_stem.get(stem, [])

        # Merge provenance from embedded HTML scene + figure_index.tsv
        upstream_set: dict[str, None] = {}
        scripts_set: dict[str, str] = {}
        depends_figs: dict[str, None] = {}
        downstream_set: dict[str, None] = {}
        notes_list: list[str] = []

        for u in lin.get("upstream", []):
            if u:
                upstream_set[u] = None
        if lin.get("script"):
            scripts_set[lin["script"]] = lin.get("git_commit", "")
        for d in lin.get("downstream", []):
            if d:
                downstream_set[d] = None
        for lf in lin.get("linked_figures", []):
            lf_stem = lf.get("stem")
            if lf_stem and lf_stem != stem:
                depends_figs[lf_stem] = None
        if summary.get("notes"):
            notes_list.append(summary["notes"])

        for mr in m_rows:
            sc = mr.get("script", "")
            if sc and sc != "UNRECORDED":
                scripts_set.setdefault(sc, mr.get("git_commit", ""))
            for inp in [x.strip() for x in mr.get("inputs", "").split(";") if x.strip() and x.strip() != "UNRECORDED"]:
                upstream_set[inp] = None
            for dep in [x.strip() for x in mr.get("depends_on", "").split(";") if x.strip()]:
                dep_stem = Path(dep).stem
                if dep_stem != stem:
                    depends_figs[dep_stem] = None
            if mr.get("notes") and mr["notes"] not in notes_list:
                notes_list.append(mr["notes"])

        primary_path = html_file or (fig_dir / "pdf" / f"{stem}.pdf")
        stale_by = _check_staleness(primary_path, list(upstream_set.keys()) + list(scripts_set.keys()), root)

        fig_id = f"fig:{stem}"
        for u in upstream_set:
            nid = f"in:{u}"
            all_inputs.setdefault(nid, {"id": nid, "kind": "input", "label": os.path.basename(u), "path": u})
            if scripts_set:
                for sc in scripts_set:
                    _add_edge(nid, f"sc:{sc}", "input_to_script")
            else:
                _add_edge(nid, fig_id, "input_to_figure")

        for sc, sha in scripts_set.items():
            nid = f"sc:{sc}"
            all_scripts.setdefault(nid, {"id": nid, "kind": "script", "label": os.path.basename(sc), "path": sc, "git_commit": sha})
            _add_edge(nid, fig_id, "script_to_figure")

        for df_stem in depends_figs:
            _add_edge(fig_id, f"fig:{df_stem}", "linked_figure")

        for ds in downstream_set:
            nid = f"out:{ds}"
            all_downstream.setdefault(nid, {"id": nid, "kind": "downstream", "label": os.path.basename(ds), "path": ds})
            _add_edge(fig_id, nid, "figure_to_downstream")

        figures.append({
            "id": fig_id,
            "stem": stem,
            "title": summary.get("title") or stem.replace("_", " "),
            "subtitle": summary.get("subtitle") or "",
            "notes": "; ".join(notes_list),
            "created_utc": summary.get("created_utc") or "",
            "panels": int(summary.get("panels", 1)),
            "panel_titles": summary.get("panel_titles", []),
            "total_points": int(summary.get("total_points", 0)),
            "formats": formats,
            "upstream": list(upstream_set.keys()),
            "scripts": [{"path": s, "git_commit": c} for s, c in scripts_set.items()],
            "linked_stems": list(depends_figs.keys()),
            "downstream": list(downstream_set.keys()),
            "entities": summary.get("entities", []),
            "stale_by": stale_by,
            "has_all_four": all(k in formats for k in ("png", "pdf", "svg", "html")),
        })

    # Keep only figure-to-figure edges whose target exists in this run
    fig_ids = {f["id"] for f in figures}
    clean_edges = [
        e for e in edges
        if not (e["kind"] == "linked_figure" and e["to"] not in fig_ids)
    ]

    return {
        "schema": "lab-figure-atlas/v1",
        "run_name": root.name,
        "generated_utc": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "figure_count": len(figures),
        "figures": figures,
        "inputs": list(all_inputs.values()),
        "scripts": list(all_scripts.values()),
        "downstream": list(all_downstream.values()),
        "edges": clean_edges,
    }


_ATLAS_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="page-check" content="skip">
<title>__TITLE_ESC__ — Interactive Figure Atlas &amp; Dependency Graph</title>
<style>
:root {
  --bg: #f5f7fa;
  --surface: #ffffff;
  --surface-2: #f1f5f9;
  --border: #d8e1ec;
  --text: #0f172a;
  --muted: #475569;
  --faint: #64748b;
  --accent: #0072b2;
  --accent-soft: rgba(0, 114, 178, 0.12);
  --hi: #d55e00;
  --ok: #009e73;
  --warn: #d97706;
  --shadow: 0 2px 10px rgba(15, 23, 42, 0.06);
  --font: Arial, Helvetica, -apple-system, BlinkMacSystemFont, sans-serif;
  --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}
html[data-theme="dark"] {
  --bg: #0c1320;
  --surface: #131e30;
  --surface-2: #19263c;
  --border: #25354f;
  --text: #e5ece2;
  --muted: #b5c3bc;
  --faint: #8496a8;
  --accent: #7c9fc4;
  --accent-soft: rgba(124, 159, 196, 0.18);
  --hi: #ebae7e;
  --ok: #9dbb87;
  --warn: #f59e0b;
  --shadow: 0 4px 16px rgba(0, 0, 0, 0.35);
}
@page { margin: 12mm; @bottom-center { content: counter(page) " of " counter(pages); font-size: 9pt; } }
* { box-sizing: border-box; }
html, body { margin: 0; height: 100%; background: var(--bg); color: var(--text); font-family: var(--font); font-size: 13px; overflow: hidden; }
.app { display: flex; flex-direction: column; height: 100vh; }
.topbar {
  display: flex; align-items: center; gap: 10px; padding: 9px 16px;
  background: var(--surface); border-bottom: 1px solid var(--border); box-shadow: var(--shadow); flex-wrap: wrap; z-index: 20;
}
.brand { display: flex; flex-direction: column; margin-right: 8px; }
.brand-title { font-size: 14.5px; font-weight: 700; }
.brand-sub { font-size: 11px; color: var(--faint); display: flex; gap: 6px; align-items: center; }
.tabs { display: inline-flex; border: 1px solid var(--border); border-radius: 7px; overflow: hidden; background: var(--surface-2); }
.tab {
  padding: 6px 12px; border: none; border-right: 1px solid var(--border); background: transparent;
  color: var(--text); font-size: 12.5px; font-weight: 600; cursor: pointer;
}
.tab:last-child { border-right: none; }
.tab.active { background: var(--accent); color: #fff; }
.search {
  width: 260px; padding: 6px 10px; border-radius: 6px; border: 1px solid var(--border);
  background: var(--surface-2); color: var(--text); font-size: 12px; outline: none;
}
.search:focus { border-color: var(--accent); background: var(--surface); }
.spacer { flex: 1; }
.btn {
  padding: 5px 10px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface);
  color: var(--text); font-size: 12px; cursor: pointer; text-decoration: none; display: inline-flex; align-items: center; gap: 5px;
}
.btn:hover { border-color: var(--accent); background: var(--surface-2); }
.btn-primary { background: var(--accent); color: #fff; border-color: var(--accent); }
.btn-primary:hover { opacity: 0.92; background: var(--accent); color: #fff; }
.pill {
  display: inline-flex; align-items: center; padding: 1px 7px; border-radius: 999px;
  background: var(--surface-2); border: 1px solid var(--border); font-size: 11px; color: var(--muted);
}
.pill.ok { color: var(--ok); border-color: var(--ok); }
.pill.warn { color: var(--warn); border-color: var(--warn); }
.pill.hi { color: var(--hi); border-color: var(--hi); }
.view { display: none; flex: 1; min-height: 0; overflow: hidden; }
.view.active { display: flex; }

/* Gallery view */
.gallery-wrap { flex: 1; overflow-y: auto; padding: 16px; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); gap: 14px; }
.fig-card {
  background: var(--surface); border: 1px solid var(--border); border-radius: 9px; overflow: hidden;
  box-shadow: var(--shadow); display: flex; flex-direction: column;
}
.fig-card.matched { border-color: var(--hi); box-shadow: 0 0 0 2px rgba(213, 94, 0, 0.2); }
.thumb-box {
  height: 190px; background: #fff; border-bottom: 1px solid var(--border);
  display: flex; align-items: center; justify-content: center; overflow: hidden; padding: 6px;
}
.thumb-box img { max-width: 100%; max-height: 100%; object-fit: contain; }
.fig-body { padding: 11px 12px; display: flex; flex-direction: column; gap: 7px; flex: 1; }
.fig-title { font-weight: 700; font-size: 13.5px; }
.fig-meta { display: flex; flex-wrap: wrap; gap: 5px; }
.fig-deps { font-size: 11.5px; color: var(--muted); font-family: var(--mono); }
.fig-actions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: auto; padding-top: 6px; border-top: 1px solid var(--border); }

/* Dependency DAG view */
.dag-layout { flex: 1; display: flex; min-height: 0; }
.dag-stage { flex: 1; position: relative; overflow: auto; padding: 16px; }
.dag-side {
  width: 320px; background: var(--surface); border-left: 1px solid var(--border);
  padding: 14px; overflow-y: auto; display: flex; flex-direction: column; gap: 10px;
}
.dag-svg { width: 100%; min-height: 540px; display: block; background: var(--surface); border: 1px solid var(--border); border-radius: 9px; }
.node-rect { cursor: pointer; transition: opacity 0.15s; }
.node-dim { opacity: 0.2; }
.edge-path { fill: none; stroke: var(--border); stroke-width: 1.6; transition: opacity 0.15s, stroke 0.15s; }
.edge-hi { stroke: var(--hi); stroke-width: 2.6; opacity: 1; }
.edge-up { stroke: var(--accent); stroke-width: 2.4; opacity: 1; }
.edge-dim { opacity: 0.12; }

/* Split-screen linked view */
.split-layout { flex: 1; display: flex; flex-direction: column; min-height: 0; }
.split-bar {
  display: flex; align-items: center; gap: 10px; padding: 7px 14px;
  background: var(--surface-2); border-bottom: 1px solid var(--border); flex-wrap: wrap;
}
.split-select {
  padding: 4px 8px; border-radius: 6px; border: 1px solid var(--border);
  background: var(--surface); color: var(--text); font-size: 12px;
}
.split-panes { flex: 1; display: grid; grid-template-columns: 1fr 1fr; gap: 8px; padding: 8px; min-height: 0; }
.split-frame { width: 100%; height: 100%; border: 1px solid var(--border); border-radius: 8px; background: var(--surface); }
.sync-banner { font-size: 12px; color: var(--hi); font-weight: 600; }
</style>
</head>
<body>
<div class="app">
  <header class="topbar">
    <div class="brand">
      <div class="brand-title">__TITLE_ESC__</div>
      <div class="brand-sub">
        <span class="pill" id="stat-figs">0 figures</span>
        <span class="pill" id="stat-edges">0 dependency links</span>
        <span class="pill" id="stat-gen"></span>
      </div>
    </div>

    <div class="tabs" role="tablist">
      <button class="tab active" data-tab="gallery">Gallery &amp; Search</button>
      <button class="tab" data-tab="dag">Dependency Graph</button>
      <button class="tab" data-tab="split">Split-Screen Linked View</button>
    </div>

    <input id="global-search" class="search" type="search" placeholder="Search gene, locus, input, or figure...">
    <div class="spacer"></div>
    <button class="btn" id="btn-reset">Reset View</button>
    <button class="btn" id="btn-theme" title="Toggle Light / Sage Horizon Dark theme">◐</button>
  </header>

  <section class="view active" id="view-gallery">
    <div class="gallery-wrap">
      <div class="grid" id="gallery-grid"></div>
    </div>
  </section>

  <section class="view" id="view-dag">
    <div class="dag-layout">
      <div class="dag-stage">
        <svg id="dag-svg" class="dag-svg" viewBox="0 0 1120 620"></svg>
      </div>
      <aside class="dag-side">
        <h3 style="margin:0;font-size:13.5px">Lineage &amp; Blast-Radius Inspector</h3>
        <div id="dag-info" style="color:var(--muted);font-size:12px">
          Click any <b>Input table</b> or <b>Script</b> to highlight every downstream figure affected if it changes (blast radius). Click any <b>Figure</b> to trace its upstream inputs and linked sibling figures.
        </div>
      </aside>
    </div>
  </section>

  <section class="view" id="view-split">
    <div class="split-layout">
      <div class="split-bar">
        <label>Left: <select id="sel-left" class="split-select"></select></label>
        <label>Right: <select id="sel-right" class="split-select"></select></label>
        <span class="sync-banner" id="sync-status">Click any dot, bar, or heatmap row in either pane to cross-highlight live across both figures.</span>
        <div class="spacer"></div>
        <button class="btn" id="btn-clear-sync">Clear Sync</button>
      </div>
      <div class="split-panes">
        <iframe id="frame-left" class="split-frame" title="Left interactive figure"></iframe>
        <iframe id="frame-right" class="split-frame" title="Right interactive figure"></iframe>
      </div>
    </div>
  </section>
</div>

<script id="atlas-data" type="application/json">__ATLAS_JSON__</script>
<script>
(function() {
  "use strict";
  const ATLAS = JSON.parse(document.getElementById("atlas-data").textContent);
  const state = {
    tab: "gallery",
    theme: "light",
    query: "",
    selectedNodeId: null,
    syncTokens: [],
  };

  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[c]));

  document.getElementById("stat-figs").textContent = `${ATLAS.figure_count} figure${ATLAS.figure_count === 1 ? "" : "s"}`;
  document.getElementById("stat-edges").textContent = `${ATLAS.edges.length} link${ATLAS.edges.length === 1 ? "" : "s"}`;
  document.getElementById("stat-gen").textContent = ATLAS.generated_utc;

  // ---- Tabs ---------------------------------------------------------------
  function switchTab(name) {
    state.tab = name;
    document.querySelectorAll(".tab").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
    document.querySelectorAll(".view").forEach(v => v.classList.toggle("active", v.id === "view-" + name));
    if (name === "dag") renderDag();
  }
  document.querySelectorAll(".tab").forEach(b => b.addEventListener("click", () => switchTab(b.dataset.tab)));

  // ---- Gallery ------------------------------------------------------------
  function renderGallery() {
    const grid = document.getElementById("gallery-grid");
    const q = state.query.trim().toLowerCase();
    const hashSuffix = q ? `#select=${encodeURIComponent(state.query.trim())}&focus=1` : "";
    grid.innerHTML = "";

    for (const f of ATLAS.figures) {
      const hay = [
        f.stem, f.title, f.notes,
        ...(f.upstream || []),
        ...(f.panel_titles || []),
        ...(f.entities || []),
        ...(f.scripts || []).map(s => s.path),
      ].join(" ").toLowerCase();
      if (q && !hay.includes(q)) continue;

      const matchedEntity = q ? (f.entities || []).find(e => e.toLowerCase().includes(q)) : "";
      const card = document.createElement("article");
      card.className = "fig-card" + (q ? " matched" : "");
      const thumb = f.formats.png
        ? `<img src="${esc(f.formats.png)}" alt="${esc(f.title)}" loading="lazy">`
        : `<span style="color:var(--faint)">No PNG preview</span>`;
      const stalePill = f.stale_by?.length
        ? `<span class="pill warn" title="Newer upstream: ${esc(f.stale_by.join(', '))}">Stale (${f.stale_by.length})</span>`
        : `<span class="pill ok">Fresh</span>`;
      const fmtPill = f.has_all_four
        ? `<span class="pill ok">4/4 formats</span>`
        : `<span class="pill">${Object.keys(f.formats).join("/")}</span>`;
      const matchPill = matchedEntity ? `<span class="pill hi">Match: ${esc(matchedEntity)}</span>` : "";

      const htmlHref = f.formats.html ? `${f.formats.html}${hashSuffix}` : "";
      card.innerHTML = `
        <div class="thumb-box">${thumb}</div>
        <div class="fig-body">
          <div class="fig-title">${esc(f.title)}</div>
          <div class="fig-meta">
            <span class="pill">${f.panels} panel${f.panels === 1 ? "" : "s"}</span>
            <span class="pill">${f.total_points.toLocaleString()} pts</span>
            ${fmtPill}
            ${stalePill}
            ${matchPill}
          </div>
          ${f.upstream?.length ? `<div class="fig-deps">← ${esc(f.upstream.map(u => u.split("/").pop()).join(", "))}</div>` : ""}
          ${f.linked_stems?.length ? `<div class="fig-deps">↔ linked: ${esc(f.linked_stems.join(", "))}</div>` : ""}
          <div class="fig-actions">
            ${htmlHref ? `<a class="btn btn-primary" href="${esc(htmlHref)}" target="_blank" rel="noopener">Open Interactive</a>` : ""}
            ${f.formats.html ? `<button class="btn" data-split-left="${esc(f.stem)}">Left</button><button class="btn" data-split-right="${esc(f.stem)}">Right</button>` : ""}
            ${f.formats.pdf ? `<a class="btn" href="${esc(f.formats.pdf)}" target="_blank">PDF</a>` : ""}
            ${f.formats.svg ? `<a class="btn" href="${esc(f.formats.svg)}" target="_blank">SVG</a>` : ""}
          </div>
        </div>
      `;
      card.querySelectorAll("[data-split-left]").forEach(btn => btn.addEventListener("click", () => {
        document.getElementById("sel-left").value = btn.dataset.splitLeft;
        loadSplitFrames();
        switchTab("split");
      }));
      card.querySelectorAll("[data-split-right]").forEach(btn => btn.addEventListener("click", () => {
        document.getElementById("sel-right").value = btn.dataset.splitRight;
        loadSplitFrames();
        switchTab("split");
      }));
      grid.appendChild(card);
    }
    if (!grid.children.length) {
      grid.innerHTML = `<div style="color:var(--faint);padding:20px">No figures match "${esc(state.query)}".</div>`;
    }
  }

  // ---- Interactive Dependency DAG -----------------------------------------
  function computeReach(startId) {
    // Causal blast radius follows data/script/plate edges only (never jumps across sibling linked_figure links)
    const down = new Set([startId]), up = new Set([startId]), linked = new Set();
    const qD = [startId], qU = [startId];
    while (qD.length) {
      const cur = qD.shift();
      for (const e of ATLAS.edges) {
        if (e.kind === "linked_figure") continue;
        if (e.from === cur && !down.has(e.to)) { down.add(e.to); qD.push(e.to); }
      }
    }
    while (qU.length) {
      const cur = qU.shift();
      for (const e of ATLAS.edges) {
        if (e.kind === "linked_figure") continue;
        if (e.to === cur && !up.has(e.from)) { up.add(e.from); qU.push(e.from); }
      }
    }
    if (startId.startsWith("fig:")) {
      for (const e of ATLAS.edges) {
        if (e.kind !== "linked_figure") continue;
        if (e.from === startId) linked.add(e.to);
        if (e.to === startId) linked.add(e.from);
      }
    }
    return { down, up, linked };
  }

  function renderDag() {
    const svg = document.getElementById("dag-svg");
    const cols = [
      { title: "Upstream Inputs", x: 30, color: "#0072b2", items: ATLAS.inputs },
      { title: "Producer Scripts", x: 300, color: "#009e73", items: ATLAS.scripts },
      { title: "Interactive Figures", x: 570, color: "#d55e00", items: ATLAS.figures.map(f => ({ ...f, kind: "figure", label: f.title })) },
      { title: "Downstream Plates", x: 860, color: "#6d28d9", items: ATLAS.downstream },
    ];
    const maxItems = Math.max(1, ...cols.map(c => c.items.length));
    const H = Math.max(460, 100 + maxItems * 78);
    svg.setAttribute("viewBox", `0 0 1120 ${H}`);

    const nodePos = new Map();
    const nodeMap = new Map();
    const wNode = 225, hNode = 52;
    cols.forEach(c => {
      c.items.forEach((item, idx) => {
        const y = 72 + idx * 74;
        nodePos.set(item.id, { x: c.x, y, w: wNode, h: hNode, colColor: c.color });
        nodeMap.set(item.id, item);
      });
    });

    const reach = state.selectedNodeId ? computeReach(state.selectedNodeId) : null;
    let out = "";

    // Column headers
    cols.forEach(c => {
      out += `<text x="${c.x}" y="38" font-size="12" font-weight="700" fill="var(--faint)">${esc(c.title.toUpperCase())} (${c.items.length})</text>`;
    });

    // Edges
    for (const e of ATLAS.edges) {
      const a = nodePos.get(e.from), b = nodePos.get(e.to);
      if (!a || !b) continue;
      let cls = "edge-path";
      if (reach) {
        if (e.kind === "linked_figure") {
          const isDirectSibling = (e.from === state.selectedNodeId && reach.linked.has(e.to))
            || (e.to === state.selectedNodeId && reach.linked.has(e.from));
          cls += isDirectSibling ? " edge-up" : " edge-dim";
        } else if (reach.down.has(e.from) && reach.down.has(e.to)) {
          cls += " edge-hi";
        } else if (reach.up.has(e.from) && reach.up.has(e.to)) {
          cls += " edge-up";
        } else {
          cls += " edge-dim";
        }
      }
      if (e.kind === "linked_figure") {
        // Curved vertical arc on right edge of figures column
        const x1 = a.x + a.w, y1 = a.y + a.h / 2;
        const x2 = b.x + b.w, y2 = b.y + b.h / 2;
        const cx = x1 + 42;
        out += `<path class="${cls}" stroke-dasharray="5,3" d="M${x1},${y1} C${cx},${y1} ${cx},${y2} ${x2},${y2}"/>`;
      } else {
        const x1 = a.x + a.w, y1 = a.y + a.h / 2;
        const x2 = b.x, y2 = b.y + b.h / 2;
        const mx = (x1 + x2) / 2;
        out += `<path class="${cls}" d="M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}"/>`;
      }
    }

    // Nodes
    for (const [id, pos] of nodePos.entries()) {
      const item = nodeMap.get(id);
      const active = !reach || reach.down.has(id) || reach.up.has(id) || reach.linked.has(id);
      const isSel = id === state.selectedNodeId;
      const stale = item.stale_by?.length > 0;
      const lbl = item.label.length > 28 ? item.label.slice(0, 26) + "…" : item.label;
      const sub = item.kind === "figure"
        ? `${item.panels}p · ${item.total_points.toLocaleString()} pts${stale ? " · STALE" : ""}`
        : (item.git_commit ? `git ${item.git_commit}` : item.kind);
      out += `<g class="node-rect ${active ? "" : "node-dim"}" data-node="${esc(id)}">
        <rect x="${pos.x}" y="${pos.y}" width="${pos.w}" height="${pos.h}" rx="7"
              fill="var(--surface-2)" stroke="${isSel ? "var(--hi)" : (stale ? "var(--warn)" : pos.colColor)}" stroke-width="${isSel ? 2.6 : 1.5}"/>
        <rect x="${pos.x}" y="${pos.y}" width="6" height="${pos.h}" rx="3" fill="${pos.colColor}"/>
        <text x="${pos.x + 15}" y="${pos.y + 22}" font-size="12" font-weight="700" fill="var(--text)">${esc(lbl)}</text>
        <text x="${pos.x + 15}" y="${pos.y + 39}" font-size="10.5" fill="var(--faint)" font-family="var(--mono)">${esc(sub)}</text>
      </g>`;
    }

    svg.innerHTML = out;
    svg.querySelectorAll("[data-node]").forEach(el => {
      el.addEventListener("click", () => {
        const id = el.dataset.node;
        state.selectedNodeId = (state.selectedNodeId === id) ? null : id;
        renderDag();
        renderDagInspector(nodeMap);
      });
    });
  }

  function shortPath(p) {
    const s = String(p || "");
    const parts = s.split(/[\\/]/);
    return parts.length > 2 ? parts.slice(-2).join("/") : s;
  }

  function renderDagInspector(nodeMap) {
    const info = document.getElementById("dag-info");
    if (!state.selectedNodeId) {
      info.innerHTML = "Click any <b>Input table</b> or <b>Script</b> to highlight its downstream blast radius, or click a <b>Figure</b> to trace its lineage.";
      return;
    }
    const item = nodeMap.get(state.selectedNodeId);
    const { down, up, linked } = computeReach(state.selectedNodeId);
    const downFigs = Array.from(down).filter(id => id.startsWith("fig:") && id !== state.selectedNodeId).map(id => nodeMap.get(id));
    const downPlates = Array.from(down).filter(id => id.startsWith("out:") && id !== state.selectedNodeId).map(id => nodeMap.get(id));
    const upInputs = Array.from(up).filter(id => id.startsWith("in:") && id !== state.selectedNodeId).map(id => nodeMap.get(id));
    const linkedFigs = Array.from(linked).map(id => nodeMap.get(id)).filter(Boolean);

    let html = `<div style="font-weight:700;font-size:13px;color:var(--text);margin-bottom:4px">${esc(item.label)}</div>`;
    if (item.path) html += `<div style="font-family:var(--mono);font-size:11px;margin-bottom:8px;overflow-wrap:anywhere" title="${esc(item.path)}">${esc(shortPath(item.path))}</div>`;
    if (item.kind === "figure" && item.formats?.html) {
      html += `<div style="margin-bottom:8px"><a class="btn btn-primary" href="${esc(item.formats.html)}" target="_blank">Open Interactive Figure</a></div>`;
    }
    if (downFigs.length) {
      html += `<div style="margin-top:6px"><b>Downstream affected figures (${downFigs.length}):</b><ul style="margin:4px 0 0 16px;padding:0">${downFigs.map(f => `<li style="overflow-wrap:anywhere">${esc(f.title)}</li>`).join("")}</ul></div>`;
    }
    if (downPlates.length) {
      html += `<div style="margin-top:6px"><b>Downstream plates (${downPlates.length}):</b><ul style="margin:4px 0 0 16px;padding:0;font-family:var(--mono);font-size:11px">${downPlates.map(o => `<li style="overflow-wrap:anywhere" title="${esc(o.path)}">${esc(shortPath(o.path))}</li>`).join("")}</ul></div>`;
    }
    if (upInputs.length) {
      html += `<div style="margin-top:6px"><b>Upstream inputs (${upInputs.length}):</b><ul style="margin:4px 0 0 16px;padding:0;font-family:var(--mono);font-size:11px">${upInputs.map(i => `<li style="overflow-wrap:anywhere" title="${esc(i.path)}">${esc(shortPath(i.path))}</li>`).join("")}</ul></div>`;
    }
    if (linkedFigs.length) {
      html += `<div style="margin-top:6px"><b>Linked companion figures (${linkedFigs.length}):</b><ul style="margin:4px 0 0 16px;padding:0">${linkedFigs.map(f => `<li style="overflow-wrap:anywhere">${esc(f.title)}</li>`).join("")}</ul></div>`;
    }
    if (item.stale_by?.length) {
      html += `<div style="margin-top:8px;color:var(--warn);overflow-wrap:anywhere"><b>Stale warning:</b> newer upstream file(s): ${esc(item.stale_by.map(shortPath).join(", "))}</div>`;
    }
    info.innerHTML = html;
  }

  // ---- Split-Screen Linked Explorer (postMessage Hub) ---------------------
  const htmlFigs = ATLAS.figures.filter(f => f.formats?.html);
  const selLeft = document.getElementById("sel-left");
  const selRight = document.getElementById("sel-right");
  const frameLeft = document.getElementById("frame-left");
  const frameRight = document.getElementById("frame-right");
  const syncStatus = document.getElementById("sync-status");

  for (const f of htmlFigs) {
    selLeft.add(new Option(f.title, f.stem));
    selRight.add(new Option(f.title, f.stem));
  }
  if (htmlFigs.length >= 2) selRight.selectedIndex = 1;

  function loadSplitFrames() {
    const fL = htmlFigs.find(f => f.stem === selLeft.value);
    const fR = htmlFigs.find(f => f.stem === selRight.value);
    if (fL) frameLeft.src = fL.formats.html;
    if (fR) frameRight.src = fR.formats.html;
  }
  selLeft.addEventListener("change", loadSplitFrames);
  selRight.addEventListener("change", loadSplitFrames);
  if (htmlFigs.length > 0) loadSplitFrames();

  function broadcastToFrames(msg) {
    [frameLeft, frameRight].forEach(fr => {
      try { fr.contentWindow?.postMessage(msg, "*"); } catch (_) {}
    });
  }

  window.addEventListener("message", (ev) => {
    const msg = ev.data;
    if (!msg || msg.type !== "lab-figure-select") return;
    state.syncTokens = msg.tokens || [];
    if (state.syncTokens.length > 0) {
      syncStatus.textContent = `Synced "${msg.label || state.syncTokens[0]}" from ${msg.stem} → linked pane`;
    } else {
      syncStatus.textContent = "Selection cleared across panes.";
    }
    broadcastToFrames({
      type: "lab-figure-sync",
      sourceStem: msg.stem,
      tokens: state.syncTokens,
    });
  });

  document.getElementById("btn-clear-sync").addEventListener("click", () => {
    state.syncTokens = [];
    syncStatus.textContent = "Selection cleared across panes.";
    broadcastToFrames({ type: "lab-figure-sync", sourceStem: "__atlas__", tokens: [] });
  });

  document.getElementById("global-search").addEventListener("input", (e) => {
    state.query = e.target.value;
    renderGallery();
  });

  document.getElementById("btn-reset").addEventListener("click", () => {
    state.query = "";
    state.selectedNodeId = null;
    document.getElementById("global-search").value = "";
    renderGallery();
    renderDag();
    broadcastToFrames({ type: "lab-figure-sync", sourceStem: "__atlas__", tokens: [] });
  });

  document.getElementById("btn-theme").addEventListener("click", () => {
    state.theme = state.theme === "light" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", state.theme);
    broadcastToFrames({ type: "lab-figure-theme", theme: state.theme });
  });

  window.__LAB_ATLAS__ = {
    getAtlas: () => ATLAS,
    switchTab,
    selectNode: (id) => { state.selectedNodeId = id; renderDag(); },
  };

  renderGallery();
  if (window.location.hash) {
    const hp = new URLSearchParams(window.location.hash.replace(/^#/, ""));
    const t = hp.get("tab");
    if (t === "dag" || t === "split" || t === "gallery") switchTab(t);
  }
})();
</script>
</body>
</html>
"""


def render_atlas_html(atlas: dict[str, Any], title: str | None = None) -> str:
    """Compile an atlas dict into a standalone offline HTML document."""
    t = _html.escape(title or f"{atlas.get('run_name', 'Run')} — Figure Atlas")
    blob = json.dumps(atlas, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")
    return _ATLAS_TEMPLATE.replace("__TITLE_ESC__", t).replace("__ATLAS_JSON__", blob)


def build_figure_atlas(
    run_dir: str | Path,
    out_html: str | Path | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """Build standalone ``figures/html/index.html`` Run Figure Atlas & Dependency Graph."""
    root = Path(run_dir).resolve()
    fig_dir = root / "figures" if (root / "figures").is_dir() else root
    out_path = Path(out_html).resolve() if out_html else (fig_dir / "html" / "index.html")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    atlas = collect_run_graph(root, out_html=out_path)
    out_path.write_text(render_atlas_html(atlas, title=title), encoding="utf-8")
    return {
        "path": str(out_path),
        "figures": atlas["figure_count"],
        "inputs": len(atlas["inputs"]),
        "scripts": len(atlas["scripts"]),
        "edges": len(atlas["edges"]),
        "stale_figures": [f["stem"] for f in atlas["figures"] if f["stale_by"]],
        "size_kb": round(out_path.stat().st_size / 1000, 1),
    }


def _cli() -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Build an interactive Run Figure Atlas & Dependency Graph HTML.")
    ap.add_argument("run_dir", help="Path to results/<run>/ (or figures/)")
    ap.add_argument("--out", default=None, help="Output HTML path (default: <run_dir>/figures/html/index.html)")
    ap.add_argument("--title", default=None, help="Atlas title")
    args = ap.parse_args()
    res = build_figure_atlas(args.run_dir, out_html=args.out, title=args.title)
    print(f"wrote {res['path']} ({res['figures']} figures, {res['edges']} links, {res['size_kb']} kB)")
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
