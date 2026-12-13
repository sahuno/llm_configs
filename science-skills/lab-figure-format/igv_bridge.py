"""Genomic locus extraction & IGV bridge for interactive scientific figures.

Connects any interactive HTML figure minted by ``lab-figure-format`` to four
seamless IGV inspection tiers:

  1. Pre-rendered high-DPI IGV snapshots (from ``igv-batch-gallery`` or
     ``igver`` manifests), including 2-rep / 6-rep toggle & side-by-side
     comparison when two dots are pinned.
  2. Embedded offline mini-tracks (compressed stranded coverage + exon/TE
     annotations for priority loci so emailed HTMLs show interactive tracks
     with zero server and zero external files).
  3. Live on-demand ``igv_locus_server.py`` streaming (<20 ms/locus over
     localhost or SSH port forward to HPC) for all 50,000+ loci in a figure.
  4. Always-available offline actions: Desktop IGV (``localhost:60151``),
     UCSC Genome Browser, linked ``igv-reports`` HTMLs, and 1-click BED export
     for selected, pinned, or brushed loci.
"""
from __future__ import annotations

import base64
import csv
import json
import os
import re
import warnings
import zlib
from pathlib import Path
from typing import Any

__all__ = [
    "normalize_genome_name",
    "parse_locus_string",
    "build_igv_payload",
    "load_igv_gallery_manifest",
    "extract_embedded_mini_tracks",
]

# Canonical UCSC genome aliases (aligned with igv-screenshots/references/genome-aliases.md)
GENOME_ALIASES: dict[str, str] = {
    "grch38": "hg38",
    "hg38": "hg38",
    "hs38": "hg38",
    "grch37": "hg19",
    "hg19": "hg19",
    "hs37d5": "hg19",
    "b37": "hg19",
    "t2t": "hs1",
    "chm13": "hs1",
    "hs1": "hs1",
    "grcm39": "mm39",
    "mm39": "mm39",
    "grcm38": "mm10",
    "mm10": "mm10",
    "mm9": "mm9",
    "rn6": "rn6",
    "rn7": "rn7",
    "dm6": "dm6",
    "ce11": "ce11",
    "saccer3": "sacCer3",
    "danrer11": "danRer11",
}

_LOCUS_RE = re.compile(
    r"(?:^|[\s.|;/])((?:chr)?(?:[0-9]{1,2}|[XYM]|MT|Un_[A-Za-z0-9_]+|[A-Za-z0-9_]+))"
    r":([0-9][0-9,]*)\s*[-–]\s*([0-9][0-9,]*)(?:[:.|;\s]([+-]))?"
)


def normalize_genome_name(genome: str | None) -> str:
    if not genome:
        return "hg38"
    g = str(genome).strip()
    return GENOME_ALIASES.get(g.lower(), g)


def parse_locus_string(text: Any) -> dict[str, Any] | None:
    """Parse genomic coordinates from common locus formats.

    Accepts formats such as:
      - ``chr11:105919071-105924386``
      - ``IAPEz-int.1.chr11:105919071-105924386.-``
      - ``chr7:47,773,871-47,782,189:+``
      - ``1:112500000-112510000``
    """
    if text is None:
        return None
    s = str(text).strip()
    if not s or ":" not in s:
        return None
    m = _LOCUS_RE.search(s)
    if not m:
        return None
    chrom = m.group(1)
    try:
        start = int(m.group(2).replace(",", ""))
        end = int(m.group(3).replace(",", ""))
    except ValueError:
        return None
    if end < start:
        start, end = end, start
    strand = m.group(4) or ""
    return {"chr": chrom, "start": start, "end": end, "strand": strand}


def _rel_url(from_dir: Path | None, target: str | Path) -> str:
    t = str(target)
    if t.startswith(("http://", "https://", "data:", "file://")):
        return t
    if from_dir is None:
        return t.replace("\\", "/")
    try:
        return os.path.relpath(str(Path(t).resolve()), str(from_dir.resolve())).replace("\\", "/")
    except Exception:
        return t.replace("\\", "/")


def load_igv_gallery_manifest(
    manifest_path: str | Path,
    html_dir: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Load an ``igv-batch-gallery`` manifest (TSV/JSONL) or an ``igver`` PNG directory.

    Returns a dictionary keyed by lowercase locus IDs, UIDs, and ``chr:start-end``
    strings pointing to snapshot metadata (``img``, ``img_alt``, ``window``,
    ``ymax``, ``report``, ``uid``).
    """
    p = Path(manifest_path).resolve()
    lookup: dict[str, dict[str, Any]] = {}
    if not p.exists():
        return lookup

    if p.is_dir():
        # Scan an igver output directory of PNG/SVG screenshots
        for f in sorted(p.iterdir()):
            if not f.is_file() or f.suffix.lower() not in (".png", ".svg", ".jpg", ".jpeg", ".webp"):
                continue
            rel = _rel_url(html_dir, f)
            stem = f.stem
            rec = {"img": rel, "uid": stem}
            lookup[stem.lower()] = rec
            # Match chr1-100-200 or chr1_100_200 patterns produced by igver
            m = re.search(r"((?:chr)?[0-9XYM]+)[-_]([0-9]+)[-_]([0-9]+)", stem)
            if m:
                coord = f"{m.group(1)}:{m.group(2)}-{m.group(3)}"
                rec["window"] = coord
                lookup[coord.lower()] = rec
        return lookup

    base_dir = p.parent
    rows: list[dict[str, Any]] = []
    if p.suffix.lower() == ".jsonl":
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
    elif p.suffix.lower() == ".json":
        try:
            obj = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(obj, list):
                rows = [r for r in obj if isinstance(r, dict)]
            elif isinstance(obj, dict):
                rows = list(obj.get("records") or obj.get("loci") or [])
        except Exception:
            rows = []
    else:
        # TSV / CSV manifest (including master_gallery_manifest.tsv)
        delim = "\t" if p.suffix.lower() in (".tsv", ".txt", ".tab") else ","
        with p.open("r", encoding="utf-8", errors="ignore", newline="") as fh:
            lines = [ln for ln in fh if ln.strip() and not ln.startswith("##")]
        if lines:
            if lines[0].startswith("#"):
                lines[0] = lines[0].lstrip("#")
            reader = csv.DictReader(lines, delimiter=delim)
            rows = [dict(r) for r in reader]

    for r in rows:
        img = r.get("img_rel") or r.get("png") or r.get("img") or r.get("snapshot") or ""
        img_alt = r.get("img_rel_6rep") or r.get("img_alt") or ""
        report = r.get("report_url") or r.get("igv_report") or ""
        rec: dict[str, Any] = {}
        if img:
            rec["img"] = _rel_url(html_dir, base_dir / img if not os.path.isabs(str(img)) else img)
        if img_alt:
            rec["img_alt"] = _rel_url(html_dir, base_dir / img_alt if not os.path.isabs(str(img_alt)) else img_alt)
        if report:
            rec["report"] = _rel_url(html_dir, base_dir / report if not os.path.isabs(str(report)) else report)
        if r.get("window"):
            rec["window"] = str(r["window"])
        if r.get("uid"):
            rec["uid"] = str(r["uid"])
        if r.get("ymax"):
            try:
                rec["ymax"] = float(r["ymax"])
            except Exception:
                pass
        if r.get("dmso_sample") or r.get("arm_sample"):
            rec["samples"] = f"{r.get('dmso_sample', '')} vs {r.get('arm_sample', '')}".strip(" vs")
        if not rec:
            continue
        keys = set()
        for col in ("locus", "uid", "locus_id", "id", "gene", "name", "tag", "window"):
            val = r.get(col)
            if val:
                keys.add(str(val).strip().lower())
        chrom = r.get("chr") or r.get("chrom")
        st = r.get("start")
        en = r.get("end")
        if chrom and st and en:
            keys.add(f"{chrom}:{st}-{en}".lower())
        for k in keys:
            lookup[k] = rec

    return lookup


def _compress_json_b64(obj: Any) -> dict[str, Any]:
    raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    comp = zlib.compressobj(level=6, method=zlib.DEFLATED, wbits=-15)
    z = comp.compress(raw) + comp.flush()
    if len(z) < len(raw) * 0.9:
        return {"b64": base64.b64encode(z).decode("ascii"), "enc": "deflate-raw", "bytes": len(z)}
    return {"b64": base64.b64encode(raw).decode("ascii"), "enc": "raw", "bytes": len(raw)}


def extract_embedded_mini_tracks(
    loci: list[dict[str, Any]],
    bams: list[dict[str, Any]] | None = None,
    annotations: list[dict[str, Any]] | None = None,
    flank: int = 2000,
    nbins: int = 160,
    max_reads: int = 120,
    max_loci: int = 80,
) -> dict[str, Any]:
    """Pre-bake compact mini-IGV track slices for priority loci (for offline HTML).

    Uses ``igv_locus_server.extract_window_tracks`` when ``pysam`` and BAM paths
    are available locally; silently returns an empty dict if BAMs are remote.
    """
    if not loci or not bams:
        return {}
    try:
        import importlib.util
        here = Path(__file__).resolve().parent
        srv_path = here / "igv_locus_server.py"
        spec = importlib.util.spec_from_file_location("_lab_igv_locus_server", srv_path)
        srv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(srv)
    except Exception:
        return {}

    out: dict[str, Any] = {}
    for item in loci[:max_loci]:
        key = str(item.get("key") or item.get("locus") or "").strip()
        chrom = item.get("chr")
        start = item.get("start")
        end = item.get("end")
        if not (key and chrom and start is not None and end is not None):
            continue
        ws = max(0, int(start) - int(flank))
        we = int(end) + int(flank)
        try:
            payload = srv.extract_window_tracks(
                chrom=str(chrom),
                start=ws,
                end=we,
                target_start=int(start),
                target_end=int(end),
                target_strand=str(item.get("strand") or ""),
                bam_specs=bams,
                annotation_specs=annotations or [],
                nbins=nbins,
                max_reads=max_reads,
            )
            out[key.lower()] = payload
        except Exception:
            continue
    return out


def build_igv_payload(
    igv_spec: dict[str, Any] | bool | None,
    *,
    html_path: str | Path | None = None,
    has_genomic_columns: bool = False,
) -> dict[str, Any] | None:
    """Compile the ``scene["igv"]`` configuration block embedded in interactive HTML.

    Parameters
    ----------
    igv_spec : dict, bool, or None
        - ``None``: enable lightweight zero-config IGV bridge automatically if
          genomic coordinate columns were detected in the figure's point data.
        - ``False``: disable IGV UI completely.
        - ``True``: enable default IGV bridge.
        - ``dict``: full config supporting ``genome``, ``flank``, ``server_url``,
          ``manifest``, ``snapshots`` (explicit dict ``key -> path``), ``reports``
          (explicit dict ``group_or_key -> html_path``), ``embedded_tracks``
          (pre-baked mini-IGV track dict ``key -> track_payload``), ``tracks_label``,
          ``desktop_port`` (default 60151), ``ssh_hint``, and ``igver_template``.
    """
    if igv_spec is False:
        return None
    if igv_spec is None and not has_genomic_columns:
        return None

    cfg = dict(igv_spec) if isinstance(igv_spec, dict) else {}
    html_dir = Path(html_path).resolve().parent if html_path else None
    genome = normalize_genome_name(cfg.get("genome") or "hg38")
    flank = int(cfg.get("flank", 2000))
    server_url = str(cfg.get("server_url") or "http://127.0.0.1:8765").rstrip("/")
    desktop_port = int(cfg.get("desktop_port", 60151))

    snapshots: dict[str, dict[str, Any]] = {}
    manifest_arg = cfg.get("manifest")
    manifest_dirs: list[Path] = []
    if manifest_arg:
        manifests = manifest_arg if isinstance(manifest_arg, (list, tuple)) else [manifest_arg]
        for mp in manifests:
            mp_p = Path(mp).expanduser()
            if mp_p.exists():
                manifest_dirs.append(mp_p.resolve().parent if mp_p.is_file() else mp_p.resolve())
            snapshots.update(load_igv_gallery_manifest(mp, html_dir=html_dir))

    # Auto-discover igv_tracks*.json beside manifest when config_path was omitted
    config_path = str(cfg.get("config_path") or "").strip()
    if not config_path and manifest_dirs:
        for mdir in manifest_dirs:
            exact = mdir / "igv_tracks.json"
            if exact.is_file():
                config_path = str(exact)
                break
            cands = sorted(mdir.glob("igv_tracks*.json"))
            if cands:
                config_path = str(cands[0])
                break

    # Build-time portability & config validation
    if config_path:
        cp = Path(config_path).expanduser()
        if not cp.is_file():
            warnings.warn(
                f"IGV config_path does not exist: {config_path} — live iris tracks will fail to load.",
                stacklevel=2,
            )
        else:
            try:
                cdata = json.loads(cp.read_text(encoding="utf-8")) if cp.suffix.lower() == ".json" else {}
                if cp.suffix.lower() == ".json":
                    if not cdata.get("bams"):
                        warnings.warn(
                            f"IGV config_path {config_path} defines 0 BAM tracks — live iris Tracks tab will be empty.",
                            stacklevel=2,
                        )
                    if snapshots and not cdata.get("gallery_dir"):
                        warnings.warn(
                            f"IGV config_path {config_path} is missing 'gallery_dir' — Snapshot/6-Rep PNGs will break when HTML is downloaded standalone.",
                            stacklevel=2,
                        )
            except Exception as exc:
                warnings.warn(f"IGV config_path {config_path} failed to parse: {exc}", stacklevel=2)
    elif snapshots and not (cfg.get("embedded_tracks") or {}):
        warnings.warn(
            "IGV bridge has relative manifest/snapshot PNGs but no 'config_path' (igv_tracks*.json) or embedded_tracks. "
            "If this HTML is downloaded standalone (e.g. to ~/Downloads/), live iris tracks will be empty and relative Snapshot PNGs will break. "
            "Emit igv_tracks.json (with bams + gallery_dir) beside the manifest or pass igv['config_path'].",
            stacklevel=2,
        )

    # Merge explicit snapshot mapping: {locus_or_uid: path_or_dict}
    for k, v in (cfg.get("snapshots") or {}).items():
        lk = str(k).strip().lower()
        if isinstance(v, dict):
            rec = dict(v)
            if rec.get("img"):
                rec["img"] = _rel_url(html_dir, rec["img"])
            if rec.get("img_alt"):
                rec["img_alt"] = _rel_url(html_dir, rec["img_alt"])
            if rec.get("report"):
                rec["report"] = _rel_url(html_dir, rec["report"])
            snapshots[lk] = rec
        else:
            snapshots[lk] = {"img": _rel_url(html_dir, str(v))}

    reports: dict[str, str] = {}
    for k, v in (cfg.get("reports") or {}).items():
        reports[str(k).strip().lower()] = _rel_url(html_dir, str(v))

    embedded_raw = cfg.get("embedded_tracks") or {}
    embedded_norm = {str(k).strip().lower(): v for k, v in embedded_raw.items() if isinstance(v, dict)}

    payload: dict[str, Any] = {
        "enabled": True,
        "genome": genome,
        "flank": flank,
        "server_url": server_url,
        "config_path": config_path,
        "auto_probe": bool(cfg.get("auto_probe", bool(cfg.get("server_url") or config_path))),
        "desktop_port": desktop_port,
        "tracks_label": str(cfg.get("tracks_label") or ""),
        "ssh_hint": str(cfg.get("ssh_hint") or "python3 ~/projects/llm_configs/science-skills/lab-figure-format/igv_session.py up"),
        "igver_template": str(
            cfg.get("igver_template")
            or f"apptainer exec --bind /data1/greenbab /data1/greenbab/software/images/igver_latest.sif igver -i <BAMs> -r {{region}} -o IGV_{genome}_check -g {genome} --no-singularity -d collapse -p 300 --dpi 300"
        ),
        "snapshot_count": len(snapshots),
        "embedded_count": len(embedded_norm),
        "reports": reports,
    }
    if snapshots:
        payload["snapshots_packed"] = _compress_json_b64(snapshots)
    if embedded_norm:
        payload["embedded_packed"] = _compress_json_b64(embedded_norm)
    return payload


# ---------------------------------------------------------------------------
# Self-contained HTML5 Canvas Mini-IGV Track Viewer + Snapshot Loupe + Compare
# ---------------------------------------------------------------------------

IGV_DRAWER_CSS = r"""
.igv-drawer {
  display: none;
  flex-direction: column;
  height: 300px;
  min-height: 170px;
  max-height: 62vh;
  background: var(--surface);
  border-top: 2px solid var(--accent);
  box-shadow: 0 -4px 18px rgba(15, 23, 42, 0.12);
  z-index: 15;
  flex-shrink: 0;
  position: relative;
}
.igv-drawer.open { display: flex; }
.igv-resize-handle {
  position: absolute;
  top: -5px;
  left: 0;
  right: 0;
  height: 9px;
  cursor: ns-resize;
  z-index: 20;
}
.igv-head {
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 5px 10px;
  background: var(--surface-2);
  border-bottom: 1px solid var(--border);
  flex-wrap: wrap;
  font-size: 11px;
}
.igv-locus-badge {
  font-family: var(--mono);
  font-weight: 700;
  font-size: 11px;
  color: var(--accent);
  background: var(--accent-soft);
  border: 1px solid var(--accent);
  padding: 2px 6px;
  border-radius: 5px;
  white-space: nowrap;
}
.igv-meta-badge {
  font-size: 10.5px;
  color: var(--text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 170px;
}
.igv-spacer { flex: 1; min-width: 6px; }
.igv-status-dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #94a3b8;
  margin-right: 4px;
}
.igv-status-dot.live { background: #009e73; box-shadow: 0 0 0 2px rgba(0, 158, 115, 0.22); }
.igv-status-dot.cached { background: #0072b2; }
.igv-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: row;
  gap: 8px;
  padding: 8px 12px;
  overflow: hidden;
  background: var(--canvas-bg);
}
.igv-pane {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  border: 1px solid var(--border);
  border-radius: 6px;
  overflow: hidden;
  background: var(--canvas-bg);
  position: relative;
}
.igv-pane-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 3px 8px;
  background: var(--surface-2);
  border-bottom: 1px solid var(--border);
  font-size: 10.5px;
  color: var(--text-muted);
  white-space: nowrap;
}
.igv-pane-head strong {
  overflow: hidden;
  text-overflow: ellipsis;
  min-width: 0;
  color: var(--text);
}
.igv-pane-head span {
  flex-shrink: 0;
  font-family: var(--mono);
  font-size: 10px;
}
.igv-canvas-wrap {
  flex: 1;
  min-height: 0;
  position: relative;
  overflow-x: hidden;
  overflow-y: auto;
}
.igv-canvas {
  display: block;
  width: 100%;
}
.igv-img-wrap {
  flex: 1;
  min-height: 0;
  position: relative;
  overflow: auto;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  background: #ffffff;
  cursor: zoom-in;
}
.igv-img-wrap.zoomed { cursor: zoom-out; align-items: flex-start; justify-content: flex-start; }
.igv-img-wrap img {
  max-width: 100%;
  height: auto;
  display: block;
  transition: transform 0.12s ease;
  transform-origin: top left;
}
.igv-img-wrap.zoomed img { max-width: none; width: 175%; }
.igv-empty {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 14px;
  text-align: center;
  color: var(--text-muted);
  font-size: 12px;
}
.igv-foot {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 12px;
  background: var(--surface-2);
  border-top: 1px solid var(--border);
  font-size: 11px;
  color: var(--text-muted);
  flex-wrap: wrap;
}
.igv-server-pop {
  display: none;
  position: absolute;
  bottom: 34px;
  left: 12px;
  z-index: 40;
  width: 360px;
  max-width: calc(100vw - 32px);
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.22);
  padding: 10px 12px;
  font-size: 11.5px;
  color: var(--text);
}
.igv-server-pop.open { display: block; }
.igv-server-pop input {
  width: 100%;
  padding: 4px 8px;
  border-radius: 5px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text);
  font-family: var(--mono);
  font-size: 11px;
  margin: 4px 0 6px;
}
.igv-code {
  display: block;
  font-family: var(--mono);
  font-size: 10.5px;
  padding: 5px 7px;
  border-radius: 5px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  overflow-x: auto;
  white-space: nowrap;
  margin: 4px 0;
  user-select: all;
}
.igv-marks-bar {
  display: none;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  overflow-x: auto;
  font-size: 11px;
  flex-shrink: 0;
}
.igv-marks-bar.has-marks { display: flex; }
.igv-mark-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 7px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text);
  font-size: 10.5px;
  cursor: pointer;
  white-space: nowrap;
  flex-shrink: 0;
}
.igv-mark-chip:hover { border-color: var(--accent); }
.igv-mark-dot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; }
.igv-mark-del {
  border: none;
  background: transparent;
  color: var(--text-muted);
  cursor: pointer;
  padding: 0 2px;
  font-size: 12px;
  line-height: 1;
}
.igv-mark-del:hover { color: #d55e00; }
.igv-mark-pop {
  display: none;
  position: absolute;
  top: 38px;
  right: 12px;
  z-index: 45;
  width: 320px;
  max-width: calc(100vw - 32px);
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.24);
  padding: 10px 12px;
  font-size: 11.5px;
  color: var(--text);
}
.igv-mark-pop.open { display: block; }
.igv-mark-pop input {
  width: 100%;
  padding: 5px 8px;
  border-radius: 5px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text);
  font-size: 11.5px;
  margin: 6px 0 8px;
}
.igv-verdict-row { display: flex; gap: 5px; flex-wrap: wrap; margin: 5px 0; }
.igv-verdict-btn {
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text);
  font-size: 11px;
  cursor: pointer;
}
.igv-verdict-btn.active { border-color: var(--accent); background: var(--accent-soft); font-weight: 700; }
body.embedded .igv-drawer { height: 220px; }
"""

IGV_DRAWER_HTML = r"""
      <section class="igv-drawer" id="igv-drawer" aria-label="IGV Locus Inspector">
        <div class="igv-resize-handle" id="igv-resize-handle" title="Drag to resize IGV panel"></div>
        <div class="igv-head">
          <strong style="font-size:12px">IGV</strong>
          <span class="igv-locus-badge" id="igv-locus-badge">No locus selected</span>
          <span class="igv-meta-badge" id="igv-meta-badge"></span>
          <div class="btn-group" id="igv-source-tabs" role="group" aria-label="IGV view source">
            <button class="btn active" id="igv-tab-tracks" style="font-size:11px;padding:3px 7px">Tracks</button>
            <button class="btn" id="igv-tab-png" style="font-size:11px;padding:3px 7px;display:none">Snapshot</button>
            <button class="btn" id="igv-tab-png6" style="font-size:11px;padding:3px 7px;display:none">6-Rep</button>
            <button class="btn" id="igv-tab-cmp" style="font-size:11px;padding:3px 7px;display:none">Compare 2</button>
          </div>
          <div class="btn-group" id="igv-nav-group" role="group" aria-label="IGV window navigation">
            <button class="btn" id="igv-pan-left" title="Pan upstream" style="font-size:11px;padding:3px 6px">←</button>
            <button class="btn" id="igv-zoom-in" title="Zoom in 2x" style="font-size:11px;padding:3px 6px">+</button>
            <button class="btn" id="igv-zoom-out" title="Zoom out 2x" style="font-size:11px;padding:3px 6px">−</button>
            <button class="btn" id="igv-pan-right" title="Pan downstream" style="font-size:11px;padding:3px 6px">→</button>
            <button class="btn" id="igv-reset-win" title="Reset locus window" style="font-size:11px;padding:3px 7px">Reset</button>
          </div>
          <select id="igv-display-mode" aria-label="Read display mode" style="font-size:11px;padding:3px 6px;border-radius:5px;border:1px solid var(--border);background:var(--surface);color:var(--text)">
            <option value="squish">Squish</option>
            <option value="collapse">Collapse</option>
            <option value="coverage">Coverage only</option>
          </select>
          <select id="igv-color-mode" aria-label="Read color mode" style="font-size:11px;padding:3px 6px;border-radius:5px;border:1px solid var(--border);background:var(--surface);color:var(--text)">
            <option value="FIRST_OF_PAIR_STRAND">Strand (1st pair)</option>
            <option value="READ_STRAND">Read strand</option>
            <option value="BASE_MODIFICATION">5mC / 5hmC</option>
          </select>
          <div class="btn-group" id="igv-tools-group" role="group" aria-label="IGV inspection tools">
            <button class="btn active" id="igv-btn-xhair" title="Toggle live vertical crosshair & depth readout (Shift+Click on tracks to drop a guide)" style="font-size:11px;padding:3px 7px">⊕ Crosshair</button>
            <button class="btn" id="igv-btn-locky" title="Lock coverage Y-axis ceiling while panning/zooming" style="font-size:11px;padding:3px 7px">Lock Y</button>
            <button class="btn" id="igv-btn-mark" title="Bookmark this exact view with a verdict and note" style="font-size:11px;padding:3px 7px">★ Mark View</button>
          </div>
          <div class="igv-spacer"></div>
          <button class="btn" id="igv-btn-png-dl" title="Download current IGV view as 2x PNG" style="font-size:11px;padding:3px 7px">Track PNG</button>
          <button class="btn" id="igv-btn-close" title="Close IGV drawer (Esc)" style="font-size:11px;padding:3px 7px">×</button>
        </div>
        <div class="igv-marks-bar" id="igv-marks-bar" aria-label="Marked IGV views"></div>
        <div class="igv-mark-pop" id="igv-mark-pop">
          <div style="font-weight:700;margin-bottom:2px">Mark Current IGV View</div>
          <div id="igv-mark-coord" style="font-family:var(--mono);font-size:10.5px;color:var(--accent)"></div>
          <div class="igv-verdict-row" id="igv-verdict-row">
            <button type="button" class="igv-verdict-btn active" data-verdict="Real">● Real</button>
            <button type="button" class="igv-verdict-btn" data-verdict="Artifact">● Artifact</button>
            <button type="button" class="igv-verdict-btn" data-verdict="Follow-up">● Follow-up</button>
            <button type="button" class="igv-verdict-btn" data-verdict="Note">● Note</button>
          </div>
          <input id="igv-mark-note" type="text" placeholder="Optional note (e.g. 5' LTR start, clean strand bias)">
          <div style="display:flex;gap:6px">
            <button class="btn primary" id="igv-mark-save" style="font-size:11px;padding:3px 9px">Save Mark</button>
            <button class="btn" id="igv-mark-cancel" style="font-size:11px;padding:3px 8px">Cancel</button>
          </div>
        </div>
        <div class="igv-body" id="igv-body"></div>
        <div class="igv-foot">
          <button class="btn" id="igv-btn-server" style="font-size:11px;padding:2px 7px">
            <span class="igv-status-dot" id="igv-status-dot"></span>
            <span id="igv-status-text">Live server: checking…</span>
          </button>
          <button class="btn" id="igv-btn-desktop" title="Jump local IGV Desktop app via port 60151" style="font-size:11px;padding:2px 7px">Desktop IGV</button>
          <button class="btn" id="igv-btn-ucsc" title="Open locus in UCSC Genome Browser" style="font-size:11px;padding:2px 7px">UCSC</button>
          <button class="btn" id="igv-btn-report" style="font-size:11px;padding:2px 7px;display:none">igv.js Report</button>
          <button class="btn" id="igv-btn-copy-loc" style="font-size:11px;padding:2px 7px">Copy Locus</button>
          <button class="btn" id="igv-btn-copy-cmd" style="font-size:11px;padding:2px 7px">Copy igver</button>
          <button class="btn" id="igv-btn-bed" style="font-size:11px;padding:2px 7px">Export BED</button>
          <div class="igv-spacer"></div>
          <span id="igv-latency-pill" style="font-family:var(--mono);font-size:10.5px"></span>
        </div>
        <div class="igv-server-pop" id="igv-server-pop">
          <div style="font-weight:700;margin-bottom:4px">Live IGV Locus Server Connection</div>
          <div style="color:var(--text-muted);font-size:11px">Streams stranded coverage, reads, splice junctions &amp; 5mC from HPC BAMs in &lt;20 ms/click.</div>
          <label for="igv-server-input" style="display:block;margin-top:6px;font-weight:600;font-size:11px">Server URL</label>
          <input id="igv-server-input" type="text" value="http://127.0.0.1:8765">
          <div style="display:flex;gap:6px;margin-bottom:6px">
            <button class="btn primary" id="igv-server-connect" style="font-size:11px;padding:3px 8px">Connect / Wake iris</button>
            <button class="btn" id="igv-server-close" style="font-size:11px;padding:3px 8px">Close</button>
          </div>
          <div style="font-size:11px;color:var(--text-muted)">Agent one-command launcher (dynamic iris compute node + tunnel):</div>
          <code class="igv-code" id="igv-ssh-hint">python3 ~/projects/llm_configs/science-skills/lab-figure-format/igv_session.py up</code>
        </div>
      </section>
"""

IGV_DRAWER_JS = r"""
  // ---- Instant Click-a-Dot IGV Bridge & Canvas Track Renderer -------------
  const IGV_CFG = SCENE.igv || null;
  const igvState = {
    enabled: Boolean(IGV_CFG && IGV_CFG.enabled),
    open: false,
    mode: "tracks",      // "tracks" | "png" | "png6" | "cmp"
    displayMode: "squish",
    colorMode: "FIRST_OF_PAIR_STRAND",
    serverUrl: (IGV_CFG && IGV_CFG.server_url) || "http://127.0.0.1:8765",
    configPath: (IGV_CFG && IGV_CFG.config_path) || "",
    serverLive: false,
    proxySleeping: false,
    serverInfo: null,
    snapshots: {},
    embedded: {},
    reports: (IGV_CFG && IGV_CFG.reports) || {},
    activeLocus: null,
    viewWindow: null,    // { chr, ws, we, ts, te, strand }
    trackData: null,     // primary fetched/embedded payload
    cmpPayloads: [],     // for 2-locus compare
    cache: new Map(),
    hitReads: [],        // per-canvas hover boxes
    lastLatencyMs: null,
    loadSeq: 0,
    probedOnce: false,
    crosshairOn: true,
    lockedYmax: null,
    trackScroll: {},     // trackIndex -> vertical row scroll offset (px)
    guides: [],          // pinned genomic vertical guides [{chr, pos}]
    marks: [],           // bookmarked views [{id, label, chr, ws, we, ts, te, strand, verdict, note, displayMode, colorMode}]
    markVerdict: "Real",
    wheelTimer: null,
  };
  const IGV_MARKS_KEY = `lab_igv_marks:${SCENE.stem || "figure"}`;
  const VERDICT_COLORS = { Real: "#009e73", Artifact: "#d55e00", "Follow-up": "#0072b2", Note: "#64748b" };

  const igvDrawerEl = document.getElementById("igv-drawer");
  const igvBodyEl = document.getElementById("igv-body");
  const igvLocusBadge = document.getElementById("igv-locus-badge");
  const igvMetaBadge = document.getElementById("igv-meta-badge");
  const igvStatusDot = document.getElementById("igv-status-dot");
  const igvStatusText = document.getElementById("igv-status-text");
  const igvLatencyPill = document.getElementById("igv-latency-pill");
  const igvTabTracks = document.getElementById("igv-tab-tracks");
  const igvTabPng = document.getElementById("igv-tab-png");
  const igvTabPng6 = document.getElementById("igv-tab-png6");
  const igvTabCmp = document.getElementById("igv-tab-cmp");
  const igvBtnReport = document.getElementById("igv-btn-report");
  const igvServerPop = document.getElementById("igv-server-pop");
  const igvServerInput = document.getElementById("igv-server-input");

  const LOCUS_RE = /(?:^|[\s.|;/])((?:chr)?(?:[0-9]{1,2}|[XYM]|MT|Un_[A-Za-z0-9_]+|[A-Za-z0-9_]+)):([0-9][0-9,]*)\s*[-–]\s*([0-9][0-9,]*)(?:[:.|;\s]([+-]))?/;

  function parseLocusText(txt) {
    if (txt === null || txt === undefined) return null;
    const s = String(txt).trim();
    if (!s || !s.includes(":")) return null;
    const m = LOCUS_RE.exec(s);
    if (!m) return null;
    let st = parseInt(m[2].replace(/,/g, ""), 10);
    let en = parseInt(m[3].replace(/,/g, ""), 10);
    if (!Number.isFinite(st) || !Number.isFinite(en)) return null;
    if (en < st) { const tmp = st; st = en; en = tmp; }
    return { chr: m[1], start: st, end: en, strand: m[4] || "" };
  }

  function extractLocusFromItem(item) {
    if (!item) return null;
    const f = item.fields || {};
    const lower = {};
    for (const [k, v] of Object.entries(f)) lower[k.toLowerCase()] = v;
    const chrVal = lower.chr || lower.chrom || lower.chromosome || lower.seqnames || lower.seqname;
    const stVal = lower.start ?? lower.pos ?? lower.txstart ?? lower.begin;
    const enVal = lower.end ?? lower.stop ?? lower.txend;
    const strandVal = lower.strand || "";
    const keys = [];
    for (const col of ["locus", "uid", "locus_id", "id", "gene", "name", "tag", "window", "region"]) {
      if (lower[col] !== undefined && lower[col] !== null && String(lower[col]).trim() !== "") {
        keys.push(String(lower[col]).trim().toLowerCase());
      }
    }
    if (item.label) keys.push(String(item.label).trim().toLowerCase());

    let parsed = null;
    if (chrVal !== undefined && stVal !== undefined && Number.isFinite(Number(stVal))) {
      const s = Math.round(Number(stVal));
      const e = (enVal !== undefined && Number.isFinite(Number(enVal))) ? Math.round(Number(enVal)) : (s + 1);
      parsed = { chr: String(chrVal).trim(), start: Math.min(s, e), end: Math.max(s, e), strand: String(strandVal || "").trim() };
    } else {
      for (const cand of [lower.locus, lower.window, lower.region, lower.coord, lower.coordinates, item.label, ...Object.values(f)]) {
        const p = parseLocusText(cand);
        if (p) { parsed = p; break; }
      }
    }
    if (!parsed) return null;
    const coordKey = `${parsed.chr}:${parsed.start}-${parsed.end}`.toLowerCase();
    if (!keys.includes(coordKey)) keys.push(coordKey);
    const flank = (IGV_CFG && IGV_CFG.flank) || 2000;
    let ws = Math.max(0, parsed.start - flank);
    let we = parsed.end + flank;
    if (lower.ws !== undefined && lower.we !== undefined && Number.isFinite(Number(lower.ws)) && Number.isFinite(Number(lower.we))) {
      ws = Math.max(0, Math.round(Number(lower.ws)));
      we = Math.round(Number(lower.we));
    }
    let snap = null;
    for (const k of keys) {
      if (igvState.snapshots[k]) { snap = igvState.snapshots[k]; break; }
    }
    let embedded = null;
    for (const k of keys) {
      if (igvState.embedded[k]) { embedded = igvState.embedded[k]; break; }
    }
    let reportUrl = snap && snap.report ? snap.report : null;
    if (!reportUrl) {
      for (const k of [...keys, ...Object.values(f).map(v => String(v || "").trim().toLowerCase())]) {
        if (igvState.reports[k]) { reportUrl = igvState.reports[k]; break; }
      }
      if (!reportUrl && igvState.reports["default"]) reportUrl = igvState.reports["default"];
    }
    return {
      chr: parsed.chr,
      start: parsed.start,
      end: parsed.end,
      strand: parsed.strand || String(strandVal || ""),
      ws,
      we,
      label: item.label || `${parsed.chr}:${parsed.start}-${parsed.end}`,
      subfamily: lower.subfamily || lower.gene || lower.class || lower.te_class || "",
      keys,
      snap,
      embedded,
      reportUrl,
      item,
    };
  }

  async function initIgvBridge() {
    if (!igvState.enabled || !igvDrawerEl) return;
    if (igvServerInput) igvServerInput.value = igvState.serverUrl;
    const hintEl = document.getElementById("igv-ssh-hint");
    if (hintEl && IGV_CFG.ssh_hint) hintEl.textContent = IGV_CFG.ssh_hint;
    const decoder = new TextDecoder("utf-8");
    if (IGV_CFG.snapshots_packed && IGV_CFG.snapshots_packed.b64) {
      try {
        let bytes = b64ToBytes(IGV_CFG.snapshots_packed.b64);
        if (IGV_CFG.snapshots_packed.enc === "deflate-raw") bytes = await inflateRaw(bytes);
        igvState.snapshots = JSON.parse(decoder.decode(bytes));
      } catch (e) { console.warn("IGV snapshots unpack failed:", e); }
    }
    if (IGV_CFG.embedded_packed && IGV_CFG.embedded_packed.b64) {
      try {
        let bytes = b64ToBytes(IGV_CFG.embedded_packed.b64);
        if (IGV_CFG.embedded_packed.enc === "deflate-raw") bytes = await inflateRaw(bytes);
        igvState.embedded = JSON.parse(decoder.decode(bytes));
      } catch (e) { console.warn("IGV embedded tracks unpack failed:", e); }
    }
    if (IGV_CFG.auto_probe) {
      probeIgvServer(true);
    } else {
      updateOfflineStatusPill();
    }
    loadSavedMarks();
    renderMarksBar();
  }

  function loadSavedMarks() {
    try {
      const raw = localStorage.getItem(IGV_MARKS_KEY);
      if (raw) {
        const arr = JSON.parse(raw);
        if (Array.isArray(arr)) igvState.marks = arr;
      }
    } catch (_) {}
  }

  function persistMarks() {
    try { localStorage.setItem(IGV_MARKS_KEY, JSON.stringify(igvState.marks.slice(0, 200))); } catch (_) {}
  }

  function renderMarksBar() {
    const bar = document.getElementById("igv-marks-bar");
    if (!bar) return;
    const hasGuides = igvState.guides.length > 0;
    const hasMarks = igvState.marks.length > 0;
    bar.classList.toggle("has-marks", hasMarks || hasGuides);
    if (!hasMarks && !hasGuides) { bar.innerHTML = ""; return; }
    let html = "";
    if (hasMarks) {
      html += `<span style="font-weight:700;color:var(--text-muted);flex-shrink:0">Marks (${igvState.marks.length}):</span>`;
      html += igvState.marks.map((m, idx) => {
        const col = VERDICT_COLORS[m.verdict] || "#64748b";
        const tip = `${m.verdict}${m.note ? ": " + m.note : ""} · ${m.chr}:${m.ws.toLocaleString()}-${m.we.toLocaleString()}`;
        const shortLbl = m.note ? `${m.verdict}: ${m.note.slice(0, 24)}` : `${m.verdict} · ${m.chr}:${Math.round(m.ws / 1000)}k`;
        return `<span class="igv-mark-chip" data-mark-jump="${idx}" title="${escapeHtml(tip)}"><span class="igv-mark-dot" style="background:${col}"></span><span>${escapeHtml(shortLbl)}</span><button type="button" class="igv-mark-del" data-mark-del="${idx}" title="Delete mark">×</button></span>`;
      }).join("");
      html += `<button type="button" class="btn" id="igv-marks-export" style="font-size:10.5px;padding:1px 7px;flex-shrink:0">Export Marks TSV</button>`;
    }
    if (hasGuides) {
      const gtxt = igvState.guides.length === 2 && igvState.guides[0].chr === igvState.guides[1].chr
        ? `Guides (${igvState.guides.length}, Δ ${Math.abs(igvState.guides[1].pos - igvState.guides[0].pos).toLocaleString()} bp)`
        : `Guides (${igvState.guides.length})`;
      html += `<span style="color:#d55e00;font-family:var(--mono);font-size:10.5px;flex-shrink:0;margin-left:auto">${escapeHtml(gtxt)}</span>`;
      html += `<button type="button" class="btn" id="igv-guides-clear" style="font-size:10.5px;padding:1px 6px;flex-shrink:0">Clear Guides</button>`;
    }
    bar.innerHTML = html;
    bar.querySelectorAll("[data-mark-jump]").forEach(chip => {
      chip.addEventListener("click", (ev) => {
        if (ev.target.closest("[data-mark-del]")) return;
        const m = igvState.marks[Number(chip.dataset.markJump)];
        if (!m) return;
        igvState.activeLocus = {
          chr: m.chr, start: m.ts, end: m.te, strand: m.strand || "",
          ws: m.ws, we: m.we, label: m.label, keys: [], snap: null, embedded: null, reportUrl: null, item: state.selected,
        };
        igvState.viewWindow = { chr: m.chr, ws: m.ws, we: m.we, ts: m.ts, te: m.te, strand: m.strand || "" };
        igvState.displayMode = m.displayMode || "squish";
        igvState.colorMode = m.colorMode || "FIRST_OF_PAIR_STRAND";
        document.getElementById("igv-display-mode").value = igvState.displayMode;
        document.getElementById("igv-color-mode").value = igvState.colorMode;
        igvState.mode = "tracks";
        igvState.trackScroll = {};
        loadActiveIgvLocus(true);
        showToast(`Jumped to mark: ${m.verdict}${m.note ? " — " + m.note : ""}`);
      });
    });
    bar.querySelectorAll("[data-mark-del]").forEach(btn => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        igvState.marks.splice(Number(btn.dataset.markDel), 1);
        persistMarks();
        renderMarksBar();
      });
    });
    const expBtn = document.getElementById("igv-marks-export");
    if (expBtn) expBtn.addEventListener("click", () => {
      const lines = ["#chrom\tstart\tend\tlocus\tverdict\tnote\twindow\tdisplay\tcolor"];
      for (const m of igvState.marks) {
        lines.push([m.chr, m.ts, m.te, m.label, m.verdict, (m.note || "").replace(/\t|\n/g, " "), `${m.chr}:${m.ws}-${m.we}`, m.displayMode, m.colorMode].join("\t"));
      }
      const blob = new Blob([lines.join("\n") + "\n"], { type: "text/tab-separated-values" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `${SCENE.stem || "figure"}_igv_marks.tsv`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1500);
      showToast(`Exported ${igvState.marks.length} marked views`);
    });
    const clrG = document.getElementById("igv-guides-clear");
    if (clrG) clrG.addEventListener("click", () => {
      igvState.guides = [];
      renderMarksBar();
      loadActiveIgvLocus(false);
    });
  }

  function updateOfflineStatusPill() {
    const nSnap = Object.keys(igvState.snapshots).length;
    const nEmb = Object.keys(igvState.embedded).length;
    if (igvStatusDot) igvStatusDot.className = (nSnap || nEmb) ? "igv-status-dot cached" : "igv-status-dot";
    if (igvStatusText) {
      if (nSnap && nEmb) igvStatusText.textContent = `Offline (${nSnap} PNGs + ${nEmb} embedded)`;
      else if (nSnap) igvStatusText.textContent = `Offline (${nSnap} pre-rendered PNGs)`;
      else if (nEmb) igvStatusText.textContent = `Offline (${nEmb} embedded tracks)`;
      else igvStatusText.textContent = "Live server: click to connect";
    }
  }

  async function probeIgvServer(silent = false, wakeIfSleeping = false) {
    if (!igvState.enabled) return false;
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), wakeIfSleeping ? 45000 : 1200);
    try {
      const t0 = performance.now();
      const cfgQ = igvState.configPath ? `?config=${encodeURIComponent(igvState.configPath)}&genome=${encodeURIComponent(IGV_CFG.genome || "mm39")}` : `?genome=${encodeURIComponent(IGV_CFG.genome || "mm39")}`;
      const endpoint = wakeIfSleeping ? `${igvState.serverUrl}/ensure${cfgQ}` : `${igvState.serverUrl}/health${cfgQ}`;
      if (wakeIfSleeping && igvStatusText) igvStatusText.textContent = "Waking iris worker…";
      const resp = await fetch(endpoint, { signal: ctrl.signal });
      clearTimeout(timer);
      if (resp.ok) {
        const info = await resp.json();
        igvState.serverInfo = info;
        if (info.proxy && info.state === "sleeping") {
          igvState.serverLive = false;
          igvState.proxySleeping = true;
          if (igvStatusDot) igvStatusDot.className = "igv-status-dot cached";
          if (igvStatusText) igvStatusText.textContent = "iris proxy asleep (click to wake)";
          if (!silent && !wakeIfSleeping) return probeIgvServer(false, true);
          return false;
        }
        igvState.serverLive = true;
        igvState.proxySleeping = false;
        const dt = Math.round(performance.now() - t0);
        if (igvStatusDot) { igvStatusDot.className = "igv-status-dot live"; }
        if (igvStatusText) {
          const nt = (info.tracks || []).length;
          const nodeTag = info.node ? ` · ${String(info.node).split(".")[0]}` : "";
          igvStatusText.textContent = `Live IGV${nodeTag} (${nt || "multi"} tracks, ${dt} ms)`;
        }
        if (!silent) showToast(`Connected to IGV Locus Server (${dt} ms)`);
        if (igvState.open && igvState.activeLocus) {
          if (igvState.mode === "png" || igvState.mode === "png6") {
            igvState.mode = "tracks";
            updateIgvChrome();
          }
          loadActiveIgvLocus(false);
        }
        return true;
      }
    } catch (_) {
      clearTimeout(timer);
    }
    igvState.serverLive = false;
    igvState.proxySleeping = false;
    updateOfflineStatusPill();
    if (!silent) showToast("IGV Locus Server unreachable — agent can run igv_session.py up");
    return false;
  }

  async function fetchLiveWindow(loc, win) {
    const cacheKey = `${igvState.serverUrl}|${igvState.configPath}|${win.chr}:${win.ws}-${win.we}|${igvState.colorMode}`;
    if (igvState.cache.has(cacheKey)) {
      igvState.lastLatencyMs = 0.2;
      return igvState.cache.get(cacheKey);
    }
    const cfgParam = igvState.configPath ? `&config=${encodeURIComponent(igvState.configPath)}` : "";
    const url = `${igvState.serverUrl}/window?chr=${encodeURIComponent(win.chr)}&start=${win.ws}&end=${win.we}&ts=${loc.start}&te=${loc.end}&strand=${encodeURIComponent(loc.strand || "")}&color_by=${encodeURIComponent(igvState.colorMode)}${cfgParam}`;
    const t0 = performance.now();
    const resp = await fetch(url);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    igvState.lastLatencyMs = Math.round((performance.now() - t0) * 10) / 10;
    igvState.cache.set(cacheKey, data);
    if (igvState.cache.size > 128) {
      const firstKey = igvState.cache.keys().next().value;
      igvState.cache.delete(firstKey);
    }
    return data;
  }

  function openIgvForItem(item, forceOpen = true) {
    if (!igvState.enabled || !igvDrawerEl) return false;
    const loc = extractLocusFromItem(item);
    if (!loc) return false;
    igvState.activeLocus = loc;
    igvState.viewWindow = { chr: loc.chr, ws: loc.ws, we: loc.we, ts: loc.start, te: loc.end, strand: loc.strand };
    if (forceOpen && !igvState.open) {
      igvState.open = true;
      igvDrawerEl.classList.add("open");
      setTimeout(() => resizeCanvas(), 20);
    }
    // Auto-choose best available default view mode
    if (igvState.mode !== "cmp") {
      if (igvState.serverLive || loc.embedded) igvState.mode = "tracks";
      else if (loc.snap && loc.snap.img) igvState.mode = "png";
      else igvState.mode = "tracks";
    }
    updateIgvChrome();
    if (igvState.open) loadActiveIgvLocus(true);
    return true;
  }

  function openIgvComparePinned() {
    if (!igvState.enabled || !igvDrawerEl) return;
    const pinnedLocs = state.pins.map(extractLocusFromItem).filter(Boolean).slice(0, 2);
    if (pinnedLocs.length < 2) {
      showToast("Pin 2 genomic loci (Shift+Click) to compare in IGV");
      return;
    }
    igvState.activeLocus = pinnedLocs[0];
    igvState.viewWindow = { chr: pinnedLocs[0].chr, ws: pinnedLocs[0].ws, we: pinnedLocs[0].we, ts: pinnedLocs[0].start, te: pinnedLocs[0].end, strand: pinnedLocs[0].strand };
    igvState.mode = "cmp";
    if (!igvState.open) {
      igvState.open = true;
      igvDrawerEl.classList.add("open");
      setTimeout(() => resizeCanvas(), 20);
    }
    updateIgvChrome();
    loadActiveIgvLocus(true);
  }

  function closeIgvDrawer() {
    if (!igvState.open) return;
    igvState.open = false;
    igvDrawerEl.classList.remove("open");
    if (igvServerPop) igvServerPop.classList.remove("open");
    setTimeout(() => resizeCanvas(), 20);
  }

  function updateIgvChrome() {
    const loc = igvState.activeLocus;
    const win = igvState.viewWindow;
    if (!loc || !win) return;
    const spanKb = ((win.we - win.ws) / 1000).toFixed(1);
    igvLocusBadge.textContent = `${win.chr}:${win.ws.toLocaleString()}-${win.we.toLocaleString()}${loc.strand ? " (" + loc.strand + ")" : ""}`;
    igvMetaBadge.textContent = `${loc.label} · ${spanKb} kb · ${IGV_CFG.genome}`;
    const hasPng = Boolean(loc.snap && loc.snap.img);
    const hasPng6 = Boolean(loc.snap && loc.snap.img_alt);
    const pinnedLocs = state.pins.map(extractLocusFromItem).filter(Boolean);
    igvTabPng.style.display = hasPng ? "" : "none";
    igvTabPng6.style.display = hasPng6 ? "" : "none";
    igvTabCmp.style.display = pinnedLocs.length >= 2 ? "" : "none";
    igvBtnReport.style.display = loc.reportUrl ? "" : "none";
    [
      [igvTabTracks, "tracks"],
      [igvTabPng, "png"],
      [igvTabPng6, "png6"],
      [igvTabCmp, "cmp"],
    ].forEach(([btn, m]) => btn.classList.toggle("active", igvState.mode === m));
    const showNav = igvState.mode === "tracks";
    document.getElementById("igv-nav-group").style.display = showNav ? "" : "none";
    document.getElementById("igv-display-mode").style.display = (igvState.mode === "tracks" || igvState.mode === "cmp") ? "" : "none";
    document.getElementById("igv-color-mode").style.display = (igvState.mode === "tracks" || igvState.mode === "cmp") ? "" : "none";
  }

  async function resolveTrackPayload(loc, win) {
    if (igvState.serverLive) {
      try {
        return { kind: "live", payload: await fetchLiveWindow(loc, win) };
      } catch (_) {
        igvState.serverLive = false;
      }
    }
    if (loc.embedded) {
      igvState.lastLatencyMs = 0.1;
      return { kind: "embedded", payload: loc.embedded };
    }
    return { kind: "none", payload: null };
  }

  async function loadActiveIgvLocus(updateBadge = true) {
    const loc = igvState.activeLocus;
    const win = igvState.viewWindow;
    if (!loc || !win || !igvBodyEl) return;
    const seq = ++igvState.loadSeq;
    if (updateBadge) updateIgvChrome();
    igvState.hitReads = [];

    if (igvState.mode === "cmp") {
      const pinnedLocs = state.pins.map(extractLocusFromItem).filter(Boolean).slice(0, 2);
      if (pinnedLocs.length < 2) {
        igvState.mode = "tracks";
        updateIgvChrome();
      } else {
        const results = await Promise.all(pinnedLocs.map(async (pl) => {
          const pwin = { chr: pl.chr, ws: pl.ws, we: pl.we, ts: pl.start, te: pl.end, strand: pl.strand };
          const res = await resolveTrackPayload(pl, pwin);
          return { loc: pl, win: pwin, res };
        }));
        if (seq !== igvState.loadSeq) return;
        igvBodyEl.innerHTML = "";
        // Synchronize shared Y-axis ceiling across both compared loci
        let sharedYmax = 10;
        for (const r of results) {
          if (r.res.payload && r.res.payload.tracks) {
            for (const tr of r.res.payload.tracks) sharedYmax = Math.max(sharedYmax, tr.ymax || 10);
          }
        }
        const toRender = [];
        for (const r of results) {
          const pane = document.createElement("div");
          pane.className = "igv-pane";
          pane.innerHTML = `<div class="igv-pane-head"><strong title="${escapeHtml(r.loc.label)}">${escapeHtml(r.loc.label)}</strong><span>${escapeHtml(r.loc.chr)}:${r.loc.start.toLocaleString()}-${r.loc.end.toLocaleString()}</span></div>`;
          if (r.res.payload) {
            const cw = document.createElement("div");
            cw.className = "igv-canvas-wrap";
            const cv = document.createElement("canvas");
            cv.className = "igv-canvas";
            cw.appendChild(cv);
            pane.appendChild(cw);
            igvBodyEl.appendChild(pane);
            toRender.push([cv, r.res.payload, r.win]);
          } else if (r.loc.snap && r.loc.snap.img) {
            const iw = document.createElement("div");
            iw.className = "igv-img-wrap";
            iw.innerHTML = `<img loading="lazy" src="${escapeHtml(r.loc.snap.img)}" alt="IGV snapshot for ${escapeHtml(r.loc.label)}">`;
            iw.addEventListener("click", () => iw.classList.toggle("zoomed"));
            pane.appendChild(iw);
            igvBodyEl.appendChild(pane);
          } else {
            pane.innerHTML += `<div class="igv-empty">No live server or snapshot for ${escapeHtml(r.loc.label)}.</div>`;
            igvBodyEl.appendChild(pane);
          }
        }
        // Measure and render canvases AFTER all flex siblings are mounted so both panes have exact final widths
        for (const [cv, payload, pwin] of toRender) {
          renderIgvCanvas(cv, payload, pwin, sharedYmax);
        }
        igvLatencyPill.textContent = igvState.lastLatencyMs !== null ? `Compare 2 · ${igvState.lastLatencyMs} ms` : "Compare 2";
        return;
      }
    }

    if ((igvState.mode === "png" || igvState.mode === "png6") && loc.snap) {
      if (seq !== igvState.loadSeq) return;
      const rawSrc = (igvState.mode === "png6" && loc.snap.img_alt) ? loc.snap.img_alt : loc.snap.img;
      const galleryRel = String(rawSrc || "").replace(/^(?:\.\.\/)+[^/]+\//, "").replace(/^\/+/, "");
      const serverSnapUrl = (igvState.serverLive && galleryRel)
        ? `${igvState.serverUrl}/gallery/${galleryRel}${igvState.configPath ? `?config=${encodeURIComponent(igvState.configPath)}` : ""}`
        : "";
      const preferServer = Boolean(serverSnapUrl && window.location.protocol === "file:" && String(rawSrc || "").startsWith(".."));
      const initialSrc = preferServer ? serverSnapUrl : rawSrc;
      igvBodyEl.innerHTML = `
        <div class="igv-pane">
          <div class="igv-pane-head">
            <span>Pre-rendered IGV 2.19.8 Snapshot ${igvState.mode === "png6" ? "(6-Rep)" : "(2-Rep)"}${loc.snap.samples ? " · " + escapeHtml(loc.snap.samples) : ""}</span>
            <span>Click image to toggle 1.75× loupe zoom</span>
          </div>
          <div class="igv-img-wrap" id="igv-img-wrap">
            <img loading="lazy" id="igv-snap-img" src="${escapeHtml(initialSrc)}" alt="IGV snapshot for ${escapeHtml(loc.label)}">
          </div>
        </div>
      `;
      const imgEl = document.getElementById("igv-snap-img");
      if (imgEl) {
        imgEl.addEventListener("error", () => {
          if (imgEl.dataset.fbTried) return;
          imgEl.dataset.fbTried = "1";
          if (!preferServer && serverSnapUrl) {
            imgEl.src = serverSnapUrl;
          } else if (preferServer && rawSrc && imgEl.src !== rawSrc) {
            imgEl.src = rawSrc;
          } else if (igvState.serverLive) {
            igvState.mode = "tracks";
            updateIgvChrome();
            loadActiveIgvLocus(false);
          }
        });
      }
      const iw = document.getElementById("igv-img-wrap");
      if (iw) iw.addEventListener("click", () => iw.classList.toggle("zoomed"));
      igvLatencyPill.textContent = preferServer ? "Live Gallery PNG" : "Pre-rendered PNG (0 ms)";
      return;
    }

    const res = await resolveTrackPayload(loc, win);
    if (seq !== igvState.loadSeq) return;
    if (res.payload) {
      igvState.trackData = res.payload;
      const prevWrap = igvBodyEl.querySelector(".igv-canvas-wrap");
      const prevScrollTop = prevWrap ? prevWrap.scrollTop : 0;
      igvBodyEl.innerHTML = `<div class="igv-pane"><div class="igv-canvas-wrap"><canvas class="igv-canvas" id="igv-main-canvas"></canvas></div></div>`;
      const cv = document.getElementById("igv-main-canvas");
      renderIgvCanvas(cv, res.payload, win, null);
      cv.parentElement.scrollTop = prevScrollTop; // keep the reader's place in the track stack across zoom/pan reloads
      const srvMs = res.payload.elapsed_ms !== undefined ? `server ${res.payload.elapsed_ms} ms` : "embedded offline";
      igvLatencyPill.textContent = `${res.kind === "live" ? "Live" : "Embedded"} · ${srvMs}${igvState.lastLatencyMs ? ` · RTT ${igvState.lastLatencyMs} ms` : ""}`;
    } else if (loc.snap && loc.snap.img) {
      igvState.mode = "png";
      updateIgvChrome();
      loadActiveIgvLocus(false);
    } else {
      igvBodyEl.innerHTML = `
        <div class="igv-pane">
          <div class="igv-empty">
            <div><strong>${escapeHtml(loc.label)}</strong> (${escapeHtml(loc.chr)}:${loc.start.toLocaleString()}-${loc.end.toLocaleString()})</div>
            <div>No pre-rendered snapshot or live IGV server is connected for this locus yet.</div>
            <div>Use <b>Desktop IGV</b> (port ${IGV_CFG.desktop_port}), <b>UCSC</b>, <b>Export BED</b>, or start <code>igv_locus_server.py</code> on HPC and forward port 8765.</div>
          </div>
        </div>
      `;
      igvLatencyPill.textContent = "Offline fallback";
    }
  }

  function renderIgvCanvas(cv, payload, viewWin, overrideYmax) {
    if (!cv || !payload) return;
    const wrapEl = cv.parentElement;
    const rulerH = 22;
    const tracks = payload.tracks || [];
    const annots = (payload.annotations || []).filter(a => a.features && a.features.length > 0);
    // Every track gets a readable minimum height; when the stack is taller than
    // the panel, the canvas grows and the panel scrolls instead of squeezing tracks.
    const minTrackH = igvState.displayMode === "coverage" ? 46 : 64;
    const annotRowH = 30;
    const annotH = annots.length > 0 ? annotRowH * annots.length + 6 : 0;
    const naturalH = rulerH + tracks.length * minTrackH + annotH + 4;
    // Grow the drawer to fit the stack (up to 62% of the window) unless the user sized it by hand
    if (!igvState.userResized && igvDrawerEl) {
      const chromeH = igvDrawerEl.getBoundingClientRect().height - wrapEl.clientHeight;
      const wantH = Math.min(Math.floor(window.innerHeight * 0.62), Math.ceil(naturalH + chromeH + 2));
      if (wantH > igvDrawerEl.getBoundingClientRect().height + 1) {
        igvDrawerEl.style.height = `${wantH}px`;
        // The plot above lost height to the drawer: redraw it at its new size
        if (typeof resizeCanvas === "function") setTimeout(() => resizeCanvas(), 0);
      }
    }
    const W = Math.max(260, Math.floor(wrapEl.clientWidth));
    const H = Math.max(120, Math.floor(wrapEl.clientHeight), naturalH);
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    cv.width = Math.round(W * dpr);
    cv.height = Math.round(H * dpr);
    cv.style.height = `${H}px`;
    const c = cv.getContext("2d");
    c.setTransform(dpr, 0, 0, dpr, 0, 0);

    const isDark = document.documentElement.getAttribute("data-theme") === "dark";
    const bg = isDark ? "#0c1320" : "#ffffff";
    const laneBg = isDark ? "#131e30" : "#f8fafc";
    const ink = isDark ? "#e5ece2" : "#0f172a";
    const muted = isDark ? "#94a3b8" : "#64748b";
    const borderCol = isDark ? "#23344d" : "#dbe4f0";
    const plusCol = isDark ? "#f97316" : "#d55e00";   // Okabe-Ito Vermillion (+ strand)
    const minusCol = isDark ? "#60a5fa" : "#0072b2";  // Okabe-Ito Blue (- strand)
    const targetFill = isDark ? "rgba(235, 174, 126, 0.11)" : "rgba(230, 159, 0, 0.11)";
    const targetStroke = isDark ? "rgba(235, 174, 126, 0.45)" : "rgba(213, 94, 0, 0.35)";

    c.fillStyle = bg;
    c.fillRect(0, 0, W, H);

    const ws = payload.ws;
    const we = payload.we;
    const span = Math.max(1, we - ws);
    // Label gutter is as wide as the longest track name needs (within 112-200 px)
    c.font = "700 10.5px Arial, sans-serif";
    let nameW = 0;
    for (const t of tracks) nameW = Math.max(nameW, c.measureText(t.name || "").width);
    c.font = "600 9.5px Arial, sans-serif";
    for (const a of annots) nameW = Math.max(nameW, c.measureText(a.name || "").width);
    const leftPad = Math.max(112, Math.min(200, Math.ceil(nameW) + 18));
    const fitText = (txt, maxW) => {
      txt = String(txt || "");
      if (c.measureText(txt).width <= maxW) return txt;
      while (txt.length > 1 && c.measureText(txt + "…").width > maxW) txt = txt.slice(0, -1);
      return txt + "…";
    };
    const rightPad = 12;
    const plotW = Math.max(80, W - leftPad - rightPad);
    const toX = (pos) => leftPad + ((pos - ws) / span) * plotW;

    const trackAreaH = Math.max(50, H - rulerH - annotH - 4);
    const eachH = tracks.length > 0 ? trackAreaH / tracks.length : trackAreaH;

    // Track hover registry and vertical scroll metrics
    const readBoxes = [];
    const trackMeta = [];
    const dispMode = igvState.displayMode;
    const colorMode = igvState.colorMode;
    const effYmaxGlobal = overrideYmax || igvState.lockedYmax || null;

    function drawAll(dragDx = 0, hoverX = null, hoverY = null, rulerSel = null) {
      readBoxes.length = 0;
      trackMeta.length = 0;
      c.setTransform(dpr, 0, 0, dpr, 0, 0);
      c.fillStyle = bg;
      c.fillRect(0, 0, W, H);

      const pToX = (pos) => leftPad + ((pos - ws) / span) * plotW + dragDx;
      const xToPos = (px) => Math.round(ws + ((px - leftPad - dragDx) / plotW) * span);

      // Clip plot data region horizontally so dragging never bleeds over the left gutter
      c.save();
      c.beginPath();
      c.rect(leftPad, rulerH, plotW, H - rulerH);
      c.clip();

      // Shaded target locus highlight across all tracks
      const tx0 = Math.max(leftPad, pToX(payload.target_start ?? viewWin.ts));
      const tx1 = Math.min(leftPad + plotW, pToX(payload.target_end ?? viewWin.te));
      if (tx1 > tx0) {
        c.fillStyle = targetFill;
        c.fillRect(tx0, rulerH, tx1 - tx0, H - rulerH);
        c.strokeStyle = targetStroke;
        c.lineWidth = 1;
        c.setLineDash([3, 3]);
        c.beginPath();
        c.moveTo(tx0, rulerH); c.lineTo(tx0, H);
        c.moveTo(tx1, rulerH); c.lineTo(tx1, H);
        c.stroke();
        c.setLineDash([]);
      }
      c.restore();

      // Ruler
      c.fillStyle = laneBg;
      c.fillRect(0, 0, W, rulerH);
      c.strokeStyle = borderCol;
      c.beginPath(); c.moveTo(0, rulerH); c.lineTo(W, rulerH); c.stroke();
      c.fillStyle = ink;
      c.font = "600 10px Arial, sans-serif";
      c.textAlign = "left";
      c.textBaseline = "middle";
      c.fillText(`${payload.chr} (${(span / 1000).toFixed(1)} kb)`, 8, rulerH / 2);

      const nTicks = Math.max(2, Math.min(7, Math.floor(plotW / 125)));
      c.font = "9.5px ui-monospace, Menlo, monospace";
      c.fillStyle = muted;
      c.textAlign = "center";
      let lastTickRight = leftPad;
      for (let i = 1; i < nTicks; i++) {
        const x = leftPad + (plotW * i) / nTicks;
        const pos = xToPos(x);
        const lbl = plotW < 300 ? `${(pos / 1e6).toFixed(3)}M` : pos.toLocaleString();
        const tw = c.measureText(lbl).width;
        if (x - tw / 2 < lastTickRight + 8 || x + tw / 2 > W - rightPad) continue;
        c.strokeStyle = borderCol;
        c.beginPath(); c.moveTo(x, rulerH - 5); c.lineTo(x, rulerH); c.stroke();
        c.fillText(lbl, x, rulerH / 2);
        lastTickRight = x + tw / 2;
      }

      tracks.forEach((tr, ti) => {
        const y0 = rulerH + ti * eachH;
        const ymax = effYmaxGlobal || tr.ymax || 10;
        const covH = dispMode === "coverage" ? Math.max(24, eachH - 8) : Math.min(Math.max(22, eachH * 0.36), 46);
        const readsY0 = y0 + covH + 4;
        const readsH = Math.max(0, eachH - covH - 8);
        const rowH = dispMode === "collapse" ? 2.5 : Math.max(3.5, Math.min(6, readsH / Math.max(6, Math.min(tr.n_rows || 10, 22))));
        const rowStep = rowH + 1;
        const totalRowsH = (tr.n_rows || 0) * rowStep;
        const maxScroll = Math.max(0, totalRowsH - readsH + 4);
        const curScroll = Math.max(0, Math.min(maxScroll, igvState.trackScroll[ti] || 0));
        igvState.trackScroll[ti] = curScroll;
        trackMeta.push({ ti, y0, y1: y0 + eachH, readsY0, readsH, maxScroll, tr, ymax });

        // Divider
        c.strokeStyle = borderCol;
        c.beginPath(); c.moveTo(0, y0 + eachH); c.lineTo(W, y0 + eachH); c.stroke();

        // Left label gutter
        c.fillStyle = laneBg;
        c.fillRect(0, y0, leftPad - 2, eachH - 1);
        c.fillStyle = ink;
        c.font = "700 10.5px Arial, sans-serif";
        c.textAlign = "left";
        c.textBaseline = "top";
        c.fillText(fitText(tr.name, leftPad - 14), 8, y0 + 5);
        c.fillStyle = muted;
        c.font = "9.5px ui-monospace, Menlo, monospace";
        c.fillText(`[0–${ymax}]${igvState.lockedYmax ? " 🔒" : ""}`, 8, y0 + 19);
        c.fillText(`n=${(tr.n_reads || 0).toLocaleString()}`, 8, y0 + 31);
        let modCount = 0;
        if (colorMode === "BASE_MODIFICATION" && tr.reads) {
          for (const rd of tr.reads) if (rd.m && rd.m.length) modCount += rd.m.length;
        }
        if (eachH >= 52) {
          if (colorMode === "BASE_MODIFICATION" && modCount === 0 && (tr.n_reads || 0) > 0) {
            c.fillStyle = "#d97706";
            c.fillText("no MM/ML", 8, y0 + 43);
            c.fillStyle = muted;
          } else if (tr.n_mapq0 > 0) {
            c.fillText(`MQ0:${tr.n_mapq0}`, 8, y0 + 43);
          }
        }

        // Clip plot lane horizontally + vertically
        c.save();
        c.beginPath();
        c.rect(leftPad, y0, plotW, eachH - 1);
        c.clip();

        // Coverage histogram
        const covP = tr.cov_p || [];
        const covM = tr.cov_m || [];
        const nb = Math.max(covP.length, covM.length);
        if (nb > 0) {
          const bw = plotW / nb;
          const baseY = y0 + covH;
          for (let i = 0; i < nb; i++) {
            const vp = covP[i] || 0;
            const vm = covM[i] || 0;
            if (vp + vm <= 0) continue;
            const x = leftPad + i * bw + dragDx;
            if (x + bw < leftPad || x > leftPad + plotW) continue;
            const hp = Math.min(covH - 2, (vp / ymax) * (covH - 2));
            const hm = Math.min(covH - 2 - hp, (vm / ymax) * (covH - 2));
            if (hp > 0) {
              c.fillStyle = plusCol;
              c.globalAlpha = 0.78;
              c.fillRect(x, baseY - hp, Math.max(1, bw + 0.3), hp);
            }
            if (hm > 0) {
              c.fillStyle = minusCol;
              c.globalAlpha = 0.78;
              c.fillRect(x, baseY - hp - hm, Math.max(1, bw + 0.3), hm);
            }
          }
          c.globalAlpha = 1;
          const juncs = tr.junctions || [];
          for (const [js, je, jcnt, jst] of juncs.slice(0, 18)) {
            const x1 = pToX(js);
            const x2 = pToX(je);
            if (x2 - x1 < 4) continue;
            const arcH = Math.min(covH * 0.75, 6 + Math.log2(jcnt + 1) * 3.5);
            c.strokeStyle = jst ? minusCol : plusCol;
            c.globalAlpha = 0.45;
            c.lineWidth = Math.min(2.2, 0.7 + Math.log10(jcnt + 1) * 0.8);
            c.beginPath();
            c.moveTo(x1, baseY);
            c.quadraticCurveTo((x1 + x2) / 2, baseY - arcH, x2, baseY);
            c.stroke();
          }
          c.globalAlpha = 1;
          c.lineWidth = 1;
        }

        // Vertically-scrollable read pileup
        if (dispMode !== "coverage" && readsH >= 10 && tr.reads && tr.reads.length > 0) {
          c.save();
          c.beginPath();
          c.rect(leftPad, readsY0, plotW, readsH);
          c.clip();
          for (const rd of tr.reads) {
            const ry = readsY0 + rd.r * rowStep - curScroll;
            if (ry + rowH < readsY0 || ry > readsY0 + readsH) continue;
            const rx0 = Math.max(leftPad, pToX(rd.s));
            const rx1 = Math.min(leftPad + plotW, pToX(rd.e));
            if (rx1 <= rx0) continue;
            const alpha = rd.mq === 0 ? 0.32 : 0.88;
            let rcol = rd.st ? minusCol : plusCol;
            if (colorMode === "BASE_MODIFICATION") rcol = isDark ? "#64748b" : "#94a3b8";
            c.globalAlpha = alpha;
            if (rd.b && rd.b.length > 1) {
              c.strokeStyle = rcol;
              c.lineWidth = 0.9;
              c.beginPath();
              c.moveTo(rx0, ry + rowH / 2);
              c.lineTo(rx1, ry + rowH / 2);
              c.stroke();
              c.fillStyle = rcol;
              for (const [bs, be] of rd.b) {
                const bx0 = Math.max(leftPad, pToX(bs));
                const bx1 = Math.min(leftPad + plotW, pToX(be));
                if (bx1 > bx0) c.fillRect(bx0, ry, Math.max(1.2, bx1 - bx0), rowH);
              }
            } else {
              c.fillStyle = rcol;
              c.fillRect(rx0, ry, Math.max(1.5, rx1 - rx0), rowH);
            }
            if (rd.m && rd.m.length > 0) {
              c.globalAlpha = 0.95;
              for (const [mp, mq, isHmc] of rd.m) {
                const mx = pToX(mp);
                if (mx < leftPad || mx > leftPad + plotW) continue;
                c.fillStyle = isHmc ? "#009e73" : (mq >= 128 ? "#dc2626" : "#2563eb");
                c.fillRect(mx - 0.8, ry, 1.8, rowH);
              }
            }
            if (dragDx === 0 && readBoxes.length < 800) {
              readBoxes.push({ x0: rx0, y0: ry, x1: rx1, y1: ry + rowH, rd, track: tr.name });
            }
          }
          c.globalAlpha = 1;
          c.restore();

          // Subtle vertical scrollbar thumb when deeper reads exist
          if (maxScroll > 2) {
            const thumbH = Math.max(12, (readsH / (totalRowsH + 4)) * readsH);
            const thumbY = readsY0 + (curScroll / maxScroll) * (readsH - thumbH);
            c.fillStyle = isDark ? "rgba(148,163,184,0.45)" : "rgba(71,85,105,0.35)";
            c.fillRect(leftPad + plotW - 4, thumbY, 3, thumbH);
          }
        }
        c.restore();
      });

      // Annotation tracks
      if (annots.length > 0) {
        const ayStart = rulerH + trackAreaH + 2;
        const aRowH = Math.max(annotRowH, (H - ayStart - 2) / annots.length);
        annots.forEach((an, ai) => {
          const ay = ayStart + ai * aRowH;
          c.fillStyle = laneBg;
          c.fillRect(0, ay, leftPad - 2, aRowH);
          c.fillStyle = muted;
          c.font = "600 9.5px Arial, sans-serif";
          c.textAlign = "left";
          c.textBaseline = "middle";
          c.fillText(fitText(an.name, leftPad - 14), 8, ay + aRowH / 2);
          // Bar sits in the lower part of the row so the feature name has clear space above it
          const midY = ay + aRowH / 2 + 6;
          c.save();
          c.beginPath();
          c.rect(leftPad, ay, plotW, aRowH);
          c.clip();
          for (const ft of an.features.slice(0, 40)) {
            const fx0 = Math.max(leftPad, pToX(ft.s));
            const fx1 = Math.min(leftPad + plotW, pToX(ft.e));
            if (fx1 <= fx0) continue;
            const col = ft.color || an.color || "#2c5f8a";
            c.strokeStyle = col;
            c.fillStyle = col;
            c.lineWidth = 1.2;
            c.beginPath(); c.moveTo(fx0, midY); c.lineTo(fx1, midY); c.stroke();
            if (ft.blocks && ft.blocks.length > 0) {
              for (const [bs, be] of ft.blocks) {
                const bx0 = Math.max(leftPad, pToX(bs));
                const bx1 = Math.min(leftPad + plotW, pToX(be));
                if (bx1 > bx0) c.fillRect(bx0, midY - 3.5, Math.max(1.5, bx1 - bx0), 7);
              }
            } else {
              c.fillRect(fx0, midY - 3.5, Math.max(2, fx1 - fx0), 7);
            }
            if (ft.name && (fx1 - fx0) > 40) {
              c.font = "9px Arial, sans-serif";
              c.fillStyle = ink;
              c.textAlign = "left";
              c.textBaseline = "alphabetic";
              c.fillText(fitText(ft.name, Math.max(40, leftPad + plotW - fx0 - 4)), fx0 + 2, midY - 7);
              c.textBaseline = "middle";
            }
          }
          c.restore();
        });
      }

      // Pinned vertical genomic guides + 2-guide base-pair measuring tape
      const chrGuides = igvState.guides.filter(g => g.chr === payload.chr);
      for (const g of chrGuides) {
        const gx = pToX(g.pos);
        if (gx < leftPad || gx > leftPad + plotW) continue;
        c.strokeStyle = "#d55e00";
        c.lineWidth = 1.3;
        c.setLineDash([4, 3]);
        c.beginPath(); c.moveTo(gx, rulerH); c.lineTo(gx, H); c.stroke();
        c.setLineDash([]);
        c.fillStyle = "#d55e00";
        const glbl = g.pos.toLocaleString();
        c.font = "700 9px ui-monospace, Menlo, monospace";
        const gw = c.measureText(glbl).width + 8;
        const gbx = Math.max(leftPad, Math.min(leftPad + plotW - gw, gx - gw / 2));
        c.fillRect(gbx, 2, gw, 15);
        c.fillStyle = "#ffffff";
        c.textAlign = "center";
        c.textBaseline = "middle";
        c.fillText(glbl, gbx + gw / 2, 9.5);
      }
      if (chrGuides.length === 2) {
        const gx0 = Math.max(leftPad, Math.min(leftPad + plotW, pToX(chrGuides[0].pos)));
        const gx1 = Math.max(leftPad, Math.min(leftPad + plotW, pToX(chrGuides[1].pos)));
        const lo = Math.min(gx0, gx1), hi = Math.max(gx0, gx1);
        if (hi - lo > 4) {
          c.fillStyle = "rgba(213, 94, 0, 0.10)";
          c.fillRect(lo, rulerH, hi - lo, H - rulerH);
          const distLbl = `Δ ${Math.abs(chrGuides[1].pos - chrGuides[0].pos).toLocaleString()} bp`;
          c.font = "700 9.5px ui-monospace, Menlo, monospace";
          const dw = c.measureText(distLbl).width + 10;
          const mid = Math.max(leftPad + dw / 2, Math.min(leftPad + plotW - dw / 2, (lo + hi) / 2));
          c.fillStyle = "#d55e00";
          c.fillRect(mid - dw / 2, rulerH + 3, dw, 15);
          c.fillStyle = "#ffffff";
          c.textAlign = "center";
          c.textBaseline = "middle";
          c.fillText(distLbl, mid, rulerH + 10.5);
        }
      }

      // Ruler drag-to-zoom highlight band
      if (rulerSel && Math.abs(rulerSel.x1 - rulerSel.x0) > 4) {
        const rx0 = Math.max(leftPad, Math.min(rulerSel.x0, rulerSel.x1));
        const rx1 = Math.min(leftPad + plotW, Math.max(rulerSel.x0, rulerSel.x1));
        c.fillStyle = "rgba(0, 114, 178, 0.16)";
        c.fillRect(rx0, 0, rx1 - rx0, H);
        c.strokeStyle = "#0072b2";
        c.lineWidth = 1.2;
        c.strokeRect(rx0, 0.5, rx1 - rx0, H - 1);
        const bpSpan = Math.abs(xToPos(rx1) - xToPos(rx0));
        const zLbl = `Zoom ${bpSpan >= 1000 ? (bpSpan / 1000).toFixed(2) + " kb" : bpSpan + " bp"}`;
        c.font = "700 9.5px ui-monospace, Menlo, monospace";
        const zw = c.measureText(zLbl).width + 10;
        const zx = Math.max(leftPad, Math.min(leftPad + plotW - zw, (rx0 + rx1) / 2 - zw / 2));
        c.fillStyle = "#0072b2";
        c.fillRect(zx, 3, zw, 16);
        c.fillStyle = "#ffffff";
        c.textAlign = "center";
        c.textBaseline = "middle";
        c.fillText(zLbl, zx + zw / 2, 11);
      }

      // Live vertical crosshair + ruler coordinate pill + per-track coverage depth readout
      if (igvState.crosshairOn && hoverX !== null && hoverX >= leftPad && hoverX <= leftPad + plotW && dragDx === 0 && !rulerSel) {
        const x = Math.round(hoverX) + 0.5;
        const pos = xToPos(hoverX);
        c.strokeStyle = isDark ? "rgba(235, 174, 126, 0.78)" : "rgba(0, 114, 178, 0.72)";
        c.lineWidth = 1;
        c.setLineDash([3, 3]);
        c.beginPath(); c.moveTo(x, rulerH); c.lineTo(x, H); c.stroke();
        c.setLineDash([]);

        // Coordinate badge on top ruler
        const cLbl = pos.toLocaleString();
        c.font = "700 9.5px ui-monospace, Menlo, monospace";
        const cw2 = c.measureText(cLbl).width + 10;
        const cx2 = Math.max(leftPad, Math.min(leftPad + plotW - cw2, hoverX - cw2 / 2));
        c.fillStyle = isDark ? "#7c9fc4" : "#0072b2";
        c.fillRect(cx2, 2, cw2, 17);
        c.fillStyle = isDark ? "#0c1320" : "#ffffff";
        c.textAlign = "center";
        c.textBaseline = "middle";
        c.fillText(cLbl, cx2 + cw2 / 2, 10.5);

        // Per-track coverage depth readout at crosshair bin
        const frac = Math.max(0, Math.min(0.9999, (hoverX - leftPad) / plotW));
        for (const tm of trackMeta) {
          const cp = tm.tr.cov_p || [], cm = tm.tr.cov_m || [];
          const nb = Math.max(cp.length, cm.length);
          if (!nb) continue;
          const bi = Math.min(nb - 1, Math.floor(frac * nb));
          const depth = (cp[bi] || 0) + (cm[bi] || 0);
          const dLbl = `${depth}×`;
          c.font = "700 9px ui-monospace, Menlo, monospace";
          const dw = c.measureText(dLbl).width + 7;
          const dx = (hoverX + dw + 6 <= leftPad + plotW) ? hoverX + 5 : hoverX - dw - 5;
          c.fillStyle = isDark ? "rgba(19,30,48,0.9)" : "rgba(255,255,255,0.92)";
          c.fillRect(dx, tm.y0 + 3, dw, 14);
          c.strokeStyle = borderCol;
          c.strokeRect(dx, tm.y0 + 3, dw, 14);
          c.fillStyle = ink;
          c.textAlign = "center";
          c.textBaseline = "middle";
          c.fillText(dLbl, dx + dw / 2, tm.y0 + 10);
        }
      }
    }

    drawAll(0, null, null, null);

    // Interactive hand panning (left/right genomic + up/down read scroll), ruler drag-to-zoom,
    // wheel zoom at cursor, Shift+Click vertical guides, and forensic read hover tooltip!
    let dragMode = null; // "pan" | "ruler" | null
    let dragStartX = 0, dragStartY = 0, dragDx = 0;
    let dragTrackIdx = -1, dragStartScroll = 0;
    let rulerSel = null;

    const findTrackAtY = (my) => {
      for (const tm of trackMeta) if (my >= tm.y0 && my <= tm.y1) return tm;
      return null;
    };

    cv.onpointerdown = (ev) => {
      if (ev.button !== 0) return;
      const r = cv.getBoundingClientRect();
      const mx = ev.clientX - r.left;
      const my = ev.clientY - r.top;
      if (mx < leftPad) return;
      if (ev.shiftKey) {
        // Shift+Click drops a persistent vertical genomic guide (max 2 for measuring bp distance)
        const pos = Math.round(ws + ((mx - leftPad) / plotW) * span);
        if (igvState.guides.length >= 2) igvState.guides.shift();
        igvState.guides.push({ chr: payload.chr, pos });
        renderMarksBar();
        drawAll(0, mx, my, null);
        showToast(`Pinned guide at ${payload.chr}:${pos.toLocaleString()}`);
        return;
      }
      cv.setPointerCapture(ev.pointerId);
      dragStartX = mx;
      dragStartY = my;
      dragDx = 0;
      if (my <= rulerH) {
        dragMode = "ruler";
        rulerSel = { x0: mx, x1: mx };
        cv.style.cursor = "col-resize";
      } else {
        dragMode = "pan";
        const tm = findTrackAtY(my);
        dragTrackIdx = tm ? tm.ti : -1;
        dragStartScroll = tm ? (igvState.trackScroll[tm.ti] || 0) : 0;
        cv.style.cursor = "grabbing";
        tooltipEl.style.display = "none";
      }
    };

    cv.onpointermove = (ev) => {
      const r = cv.getBoundingClientRect();
      const mx = ev.clientX - r.left;
      const my = ev.clientY - r.top;

      if (dragMode === "ruler") {
        rulerSel = { x0: dragStartX, x1: Math.max(leftPad, Math.min(leftPad + plotW, mx)) };
        drawAll(0, null, null, rulerSel);
        return;
      }
      if (dragMode === "pan") {
        dragDx = mx - dragStartX;
        const dy = my - dragStartY;
        if (dragTrackIdx >= 0 && Math.abs(dy) > 2) {
          igvState.trackScroll[dragTrackIdx] = Math.max(0, dragStartScroll - dy);
        }
        drawAll(dragDx, null, null, null);
        return;
      }

      // Hover state: crosshair + read tooltip + context-aware cursor
      if (mx < leftPad) {
        cv.style.cursor = "default";
        tooltipEl.style.display = "none";
        if (igvState.crosshairOn) drawAll(0, null, null, null);
        return;
      }
      if (my <= rulerH) {
        cv.style.cursor = "col-resize";
        tooltipEl.style.display = "none";
        if (igvState.crosshairOn) drawAll(0, mx, my, null);
        return;
      }
      if (igvState.crosshairOn) drawAll(0, mx, my, null);
      let hit = null;
      for (const b of readBoxes) {
        if (mx >= b.x0 && mx <= b.x1 && my >= b.y0 - 1 && my <= b.y1 + 1) { hit = b; break; }
      }
      cv.style.cursor = hit ? "grab" : "grab";
      if (hit) {
        const rd = hit.rd;
        const rows = [
          ["Track", hit.track],
          ["Span", `${rd.s.toLocaleString()}–${rd.e.toLocaleString()}`],
          ["Strand", rd.st ? "− (reverse)" : "+ (forward)"],
          ["MAPQ", rd.mq === 0 ? "0 (multimapper)" : String(rd.mq)],
          ["Blocks", String((rd.b && rd.b.length) || 1)],
        ];
        if (rd.m && rd.m.length) {
          const meth = rd.m.filter(x => x[1] >= 128).length;
          rows.push(["5mC calls", `${meth}/${rd.m.length} methylated`]);
        }
        tooltipEl.innerHTML = `<div class="tooltip-title">${escapeHtml(rd.q || "Read")}</div>${rows.map(([k, v]) => `<div class="tooltip-row"><span>${escapeHtml(k)}</span><span class="tooltip-val">${escapeHtml(v)}</span></div>`).join("")}`;
        tooltipEl.style.display = "block";
        const tw = tooltipEl.offsetWidth || 240;
        const th = tooltipEl.offsetHeight || 110;
        let lx = ev.clientX + 14;
        let ly = ev.clientY - th - 12;
        if (lx + tw > window.innerWidth - 10) lx = ev.clientX - tw - 14;
        if (ly < 8) ly = ev.clientY + 14;
        tooltipEl.style.left = `${Math.max(8, lx)}px`;
        tooltipEl.style.top = `${Math.max(8, ly)}px`;
      } else {
        tooltipEl.style.display = "none";
      }
    };

    cv.onpointerup = (ev) => {
      if (!dragMode) return;
      const mode = dragMode;
      dragMode = null;
      cv.style.cursor = "grab";
      if (mode === "ruler" && rulerSel) {
        const rx0 = Math.min(rulerSel.x0, rulerSel.x1);
        const rx1 = Math.max(rulerSel.x0, rulerSel.x1);
        rulerSel = null;
        if (rx1 - rx0 >= 8 && igvState.mode === "tracks" && igvState.viewWindow) {
          const nws = Math.max(0, Math.round(ws + ((rx0 - leftPad) / plotW) * span));
          const nwe = Math.max(nws + 80, Math.round(ws + ((rx1 - leftPad) / plotW) * span));
          igvState.viewWindow.ws = nws;
          igvState.viewWindow.we = nwe;
          loadActiveIgvLocus(true);
        } else {
          drawAll(0, null, null, null);
        }
        return;
      }
      if (mode === "pan") {
        const shiftedPx = dragDx;
        dragDx = 0;
        if (Math.abs(shiftedPx) >= 8 && igvState.mode === "tracks" && igvState.viewWindow) {
          const deltaBp = Math.round(-(shiftedPx / plotW) * span);
          const nws = Math.max(0, igvState.viewWindow.ws + deltaBp);
          const curSpan = igvState.viewWindow.we - igvState.viewWindow.ws;
          igvState.viewWindow.ws = nws;
          igvState.viewWindow.we = nws + curSpan;
          loadActiveIgvLocus(true);
        } else {
          drawAll(0, null, null, null);
        }
      }
    };

    cv.onwheel = (ev) => {
      const r = cv.getBoundingClientRect();
      const mx = ev.clientX - r.left;
      const my = ev.clientY - r.top;
      if (mx < leftPad) return;
      const canScroll = wrapEl.scrollHeight > wrapEl.clientHeight + 1;
      if (canScroll && !ev.shiftKey && !ev.ctrlKey && !ev.metaKey) return; // let the panel scroll through tracks
      ev.preventDefault();
      if (ev.shiftKey) {
        // Shift+Wheel scrolls deep read pileup vertically
        const tm = findTrackAtY(my);
        if (tm && tm.maxScroll > 0) {
          igvState.trackScroll[tm.ti] = Math.max(0, Math.min(tm.maxScroll, (igvState.trackScroll[tm.ti] || 0) + ev.deltaY * 0.6));
          drawAll(0, mx, my, null);
        }
        return;
      }
      if (igvState.mode !== "tracks" || !igvState.viewWindow) return;
      const w = igvState.viewWindow;
      const curSpan = Math.max(100, w.we - w.ws);
      const frac = Math.max(0, Math.min(1, (mx - leftPad) / plotW));
      const anchor = w.ws + frac * curSpan;
      const factor = ev.deltaY > 0 ? 1.25 : 0.8;
      const newSpan = Math.max(100, Math.min(2000000, Math.round(curSpan * factor)));
      w.ws = Math.max(0, Math.round(anchor - frac * newSpan));
      w.we = w.ws + newSpan;
      updateIgvChrome();
      clearTimeout(igvState.wheelTimer);
      igvState.wheelTimer = setTimeout(() => loadActiveIgvLocus(true), 120);
    };

    cv.onpointerleave = () => {
      tooltipEl.style.display = "none";
      if (!dragMode && igvState.crosshairOn) drawAll(0, null, null, null);
    };
  }

  function exportBedForItems(items, filename) {
    const lines = ["#chrom\tstart\tend\tname\tscore\tstrand"];
    const seen = new Set();
    for (const it of items) {
      const loc = extractLocusFromItem(it);
      if (!loc) continue;
      const key = `${loc.chr}:${loc.start}-${loc.end}`;
      if (seen.has(key)) continue;
      seen.add(key);
      lines.push(`${loc.chr}\t${loc.start}\t${loc.end}\t${String(loc.label).replace(/\s+/g, "_")}\t0\t${loc.strand || "."}`);
    }
    if (lines.length <= 1) {
      showToast("No genomic loci to export as BED");
      return;
    }
    const blob = new Blob([lines.join("\n") + "\n"], { type: "text/tab-separated-values" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1500);
    showToast(`Exported ${lines.length - 1} loci to ${filename}`);
  }

  function wireIgvEvents() {
    if (!igvState.enabled || !igvDrawerEl) return;
    document.getElementById("igv-btn-close").addEventListener("click", closeIgvDrawer);
    igvTabTracks.addEventListener("click", () => { igvState.mode = "tracks"; loadActiveIgvLocus(true); });
    igvTabPng.addEventListener("click", () => { igvState.mode = "png"; loadActiveIgvLocus(true); });
    igvTabPng6.addEventListener("click", () => { igvState.mode = "png6"; loadActiveIgvLocus(true); });
    igvTabCmp.addEventListener("click", openIgvComparePinned);

    const navShift = (frac, zoomFac) => {
      const w = igvState.viewWindow;
      if (!w) return;
      const span = Math.max(100, w.we - w.ws);
      const mid = (w.ws + w.we) / 2 + span * frac;
      const nspan = Math.max(100, Math.min(2000000, span * zoomFac));
      w.ws = Math.max(0, Math.round(mid - nspan / 2));
      w.we = Math.round(mid + nspan / 2);
      loadActiveIgvLocus(true);
    };
    document.getElementById("igv-pan-left").addEventListener("click", () => navShift(-0.35, 1));
    document.getElementById("igv-pan-right").addEventListener("click", () => navShift(0.35, 1));
    document.getElementById("igv-zoom-in").addEventListener("click", () => navShift(0, 0.5));
    document.getElementById("igv-zoom-out").addEventListener("click", () => navShift(0, 2.0));
    document.getElementById("igv-reset-win").addEventListener("click", () => {
      if (!igvState.activeLocus) return;
      const l = igvState.activeLocus;
      igvState.viewWindow = { chr: l.chr, ws: l.ws, we: l.we, ts: l.start, te: l.end, strand: l.strand };
      igvState.trackScroll = {};
      igvState.lockedYmax = null;
      document.getElementById("igv-btn-locky")?.classList.remove("active");
      loadActiveIgvLocus(true);
    });
    const xhairBtn = document.getElementById("igv-btn-xhair");
    if (xhairBtn) xhairBtn.addEventListener("click", () => {
      igvState.crosshairOn = !igvState.crosshairOn;
      xhairBtn.classList.toggle("active", igvState.crosshairOn);
      loadActiveIgvLocus(false);
    });
    const lockYBtn = document.getElementById("igv-btn-locky");
    if (lockYBtn) lockYBtn.addEventListener("click", () => {
      if (igvState.lockedYmax) {
        igvState.lockedYmax = null;
        lockYBtn.classList.remove("active");
        showToast("Unlocked coverage Y-axis");
      } else if (igvState.trackData && igvState.trackData.tracks && igvState.trackData.tracks.length) {
        igvState.lockedYmax = Math.max(...igvState.trackData.tracks.map(t => t.ymax || 10));
        lockYBtn.classList.add("active");
        showToast(`Locked coverage Y-axis at 0–${igvState.lockedYmax}`);
      }
      loadActiveIgvLocus(false);
    });
    const markPop = document.getElementById("igv-mark-pop");
    const markNoteInput = document.getElementById("igv-mark-note");
    const markCoordEl = document.getElementById("igv-mark-coord");
    const openMarkPop = () => {
      if (!igvState.viewWindow || !markPop) return;
      const w = igvState.viewWindow;
      markCoordEl.textContent = `${w.chr}:${w.ws.toLocaleString()}–${w.we.toLocaleString()} (${((w.we - w.ws) / 1000).toFixed(1)} kb)`;
      markNoteInput.value = "";
      markPop.classList.add("open");
      setTimeout(() => markNoteInput.focus(), 20);
    };
    const saveCurrentMark = () => {
      const w = igvState.viewWindow;
      const l = igvState.activeLocus;
      if (!w) return;
      igvState.marks.push({
        id: Date.now(),
        label: (l && l.label) || `${w.chr}:${w.ws}-${w.we}`,
        chr: w.chr, ws: w.ws, we: w.we, ts: w.ts, te: w.te, strand: w.strand || "",
        verdict: igvState.markVerdict || "Real",
        note: (markNoteInput.value || "").trim(),
        displayMode: igvState.displayMode,
        colorMode: igvState.colorMode,
      });
      persistMarks();
      renderMarksBar();
      markPop.classList.remove("open");
      showToast(`Marked view (${igvState.markVerdict})`);
    };
    document.getElementById("igv-btn-mark")?.addEventListener("click", openMarkPop);
    document.getElementById("igv-mark-cancel")?.addEventListener("click", () => markPop.classList.remove("open"));
    document.getElementById("igv-mark-save")?.addEventListener("click", saveCurrentMark);
    markNoteInput?.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") { ev.preventDefault(); saveCurrentMark(); }
      else if (ev.key === "Escape") { markPop.classList.remove("open"); }
    });
    document.querySelectorAll("#igv-verdict-row .igv-verdict-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        igvState.markVerdict = btn.dataset.verdict;
        document.querySelectorAll("#igv-verdict-row .igv-verdict-btn").forEach(b => b.classList.toggle("active", b === btn));
      });
    });
    document.getElementById("igv-display-mode").addEventListener("change", (ev) => {
      igvState.displayMode = ev.target.value;
      loadActiveIgvLocus(false);
    });
    document.getElementById("igv-color-mode").addEventListener("change", (ev) => {
      igvState.colorMode = ev.target.value;
      loadActiveIgvLocus(false);
    });
    document.getElementById("igv-btn-png-dl").addEventListener("click", () => {
      const cv = igvBodyEl.querySelector("canvas");
      if (cv) {
        const a = document.createElement("a");
        a.href = cv.toDataURL("image/png");
        const l = igvState.activeLocus;
        a.download = `igv_${l ? l.chr + "_" + l.start : "locus"}.png`;
        a.click();
        showToast("Downloaded IGV track PNG");
      } else {
        const img = igvBodyEl.querySelector("img");
        if (img) window.open(img.src, "_blank");
      }
    });
    document.getElementById("igv-btn-server").addEventListener("click", () => {
      igvServerPop.classList.toggle("open");
    });
    document.getElementById("igv-server-close").addEventListener("click", () => {
      igvServerPop.classList.remove("open");
    });
    document.getElementById("igv-server-connect").addEventListener("click", () => {
      igvState.serverUrl = (igvServerInput.value || "http://127.0.0.1:8765").trim().replace(/\/+$/, "");
      igvServerPop.classList.remove("open");
      probeIgvServer(false, true);
    });
    document.getElementById("igv-btn-desktop").addEventListener("click", () => {
      const w = igvState.viewWindow;
      if (!w) return;
      const locus = `${w.chr}:${w.ws}-${w.we}`;
      const port = (IGV_CFG && IGV_CFG.desktop_port) || 60151;
      const url = `http://localhost:${port}/goto?locus=${encodeURIComponent(locus)}`;
      fetch(url, { mode: "no-cors" }).then(() => showToast(`Sent ${locus} to Desktop IGV (:${port})`)).catch(() => window.open(url, "_blank"));
    });
    document.getElementById("igv-btn-ucsc").addEventListener("click", () => {
      const w = igvState.viewWindow;
      if (!w) return;
      const db = (IGV_CFG && IGV_CFG.genome) || "hg38";
      const pos = `${w.chr}:${w.ws}-${w.we}`;
      window.open(`https://genome.ucsc.edu/cgi-bin/hgTracks?db=${encodeURIComponent(db)}&position=${encodeURIComponent(pos)}`, "_blank", "noopener");
    });
    igvBtnReport.addEventListener("click", () => {
      if (igvState.activeLocus && igvState.activeLocus.reportUrl) {
        window.open(igvState.activeLocus.reportUrl, "_blank", "noopener");
      }
    });
    document.getElementById("igv-btn-copy-loc").addEventListener("click", () => {
      const w = igvState.viewWindow;
      if (!w) return;
      const locStr = `${w.chr}:${w.ws}-${w.we}`;
      navigator.clipboard?.writeText(locStr).then(() => showToast(`Copied ${locStr}`));
    });
    document.getElementById("igv-btn-copy-cmd").addEventListener("click", () => {
      const w = igvState.viewWindow;
      if (!w) return;
      const locStr = `${w.chr}:${w.ws}-${w.we}`;
      const cmd = ((IGV_CFG && IGV_CFG.igver_template) || "igver -r {region}").replace("{region}", locStr);
      navigator.clipboard?.writeText(cmd).then(() => showToast("Copied igver command"));
    });
    document.getElementById("igv-btn-bed").addEventListener("click", () => {
      const items = state.pins.length > 0 ? state.pins : (igvState.activeLocus ? [igvState.activeLocus.item] : []);
      exportBedForItems(items, `${SCENE.stem || "loci"}_${IGV_CFG.genome || "genome"}.bed`);
    });

    // Vertical resize handle for IGV drawer
    const handle = document.getElementById("igv-resize-handle");
    let dragY = null, startH = 300;
    handle.addEventListener("pointerdown", (ev) => {
      dragY = ev.clientY;
      startH = igvDrawerEl.getBoundingClientRect().height;
      handle.setPointerCapture(ev.pointerId);
    });
    handle.addEventListener("pointermove", (ev) => {
      if (dragY === null) return;
      const nh = Math.max(170, Math.min(window.innerHeight * 0.65, startH + (dragY - ev.clientY)));
      igvDrawerEl.style.height = `${Math.round(nh)}px`;
      igvState.userResized = true;
    });
    handle.addEventListener("pointerup", () => {
      if (dragY !== null) {
        dragY = null;
        resizeCanvas();
        if (igvState.open) loadActiveIgvLocus(false);
      }
    });
  }
"""
