"""Self-contained, memory-safe interactive HTML scientific figure compiler.

Converts any Matplotlib Figure (single-panel or multi-panel GridSpec, scatter,
volcano, MA, UMAP, line, bar, polygon/violin/ribbon, heatmap/imshow, colorbars,
log scales, shared axes, annotations) into a single offline, zero-CDN HTML5
Canvas + Uniform Spatial Grid viewer.

Design invariants:
  - Zero DOM nodes per point: all data render on HiDPI HTML5 Canvas.
  - TypedArray binary packing (Float32Array + palette Uint16Array + optional
    raw-deflate base64) keeps 100,000-point figures compact on disk and low-RAM
    in the browser.
  - O(1) flat CSR uniform spatial grid enables sub-millisecond dot clicking and
    hover inspection even at 100,000+ points.
  - Progressive LOD keeps pan/zoom at 60 fps during drag/wheel and snaps to
    100% full fidelity on settle.
  - Zero external CDN dependencies; works offline on Mac, HPC, or email.
"""
from __future__ import annotations

import base64
import datetime as _dt
import html as _html
import importlib.util
import json
import math
import os
import re
import struct
import sys
import zlib
from typing import Any

import numpy as np


def _load_igv_bridge():
    here = os.path.dirname(os.path.abspath(__file__))
    mod_path = os.path.join(here, "igv_bridge.py")
    if not os.path.exists(mod_path):
        return None
    spec = importlib.util.spec_from_file_location("_lab_figure_igv_bridge", mod_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_IGV_BRIDGE = _load_igv_bridge()

__all__ = [
    "attach_point_data",
    "extract_figure_scene",
    "render_scene_html",
    "export_interactive_html",
    "verify_interactive_html",
]

# Compress binary buffers with raw deflate above this point count.
DEFAULT_COMPRESS_THRESHOLD = 8_000
DEFAULT_LOD_THRESHOLD = 25_000


# ---------------------------------------------------------------------------
# Public metadata attachment helper
# ---------------------------------------------------------------------------

def attach_point_data(artist, data, id_col=None, label_col=None, link_key=None):
    """Attach per-point metadata to a Matplotlib artist for interactive HTML.

    Parameters
    ----------
    artist : matplotlib Artist (PathCollection, Line2D, BarContainer, AxesImage, etc.)
        Artist returned by ``ax.scatter``, ``ax.plot``, ``ax.bar``, ``ax.imshow``.
    data : pandas.DataFrame or dict[str, Sequence]
        Tabular metadata aligned with the points/bars/rows of ``artist``.
    id_col : str, optional
        Column to display first in the inspector header.
    label_col : str, optional
        Column used as the primary hover/search label (defaults to ``id_col``
        or the first string column).
    link_key : str or list[str], optional
        Column name(s) used to cross-highlight matching entities across panels
        and across linked figures (e.g. ``"gene"``, ``"subfamily"``,
        ``["locus_id", "subfamily", "class"]``).

    Returns
    -------
    artist
        The same artist (for chaining).
    """
    if isinstance(link_key, str):
        link_keys = [link_key]
    elif isinstance(link_key, (list, tuple)):
        link_keys = [str(k) for k in link_key if k]
    else:
        link_keys = []
    payload = {
        "data": data,
        "id_col": id_col,
        "label_col": label_col or id_col,
        "link_keys": link_keys,
    }
    # BarContainer is a tuple subclass; attach to container or first patch
    try:
        setattr(artist, "_lab_interactive_meta", payload)
    except Exception:
        pass
    if hasattr(artist, "patches") and getattr(artist, "patches", None):
        try:
            setattr(artist.patches[0], "_lab_interactive_container_meta", payload)
        except Exception:
            pass
    return artist


# ---------------------------------------------------------------------------
# Helpers: colors, mathtext -> Unicode, binary packing
# ---------------------------------------------------------------------------

_SUP_MAP = str.maketrans("0123456789+-=()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿ")
_SUB_MAP = str.maketrans("0123456789+-=()aeoxhklmnpst", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₒₓₕₖₗₘₙₚₛₜ")
_GREEK = {
    r"\alpha": "α", r"\beta": "β", r"\gamma": "γ", r"\delta": "δ",
    r"\epsilon": "ε", r"\varepsilon": "ε", r"\zeta": "ζ", r"\eta": "η",
    r"\theta": "θ", r"\kappa": "κ", r"\lambda": "λ", r"\mu": "μ",
    r"\nu": "ν", r"\xi": "ξ", r"\pi": "π", r"\rho": "ρ", r"\sigma": "σ",
    r"\tau": "τ", r"\phi": "φ", r"\chi": "χ", r"\psi": "ψ", r"\omega": "ω",
    r"\Delta": "Δ", r"\Gamma": "Γ", r"\Lambda": "Λ", r"\Sigma": "Σ",
    r"\Omega": "Ω", r"\times": "×", r"\pm": "±", r"\leq": "≤", r"\le": "≤",
    r"\geq": "≥", r"\ge": "≥", r"\neq": "≠", r"\approx": "≈", r"\infty": "∞",
    r"\cdot": "·", r"\rightarrow": "→", r"\leftarrow": "←",
}


def _mathtext_to_unicode(text: str) -> str:
    """Convert common Matplotlib $...$ mathtext labels into readable Unicode."""
    if not text or "$" not in text:
        return text or ""

    def _conv(match):
        s = match.group(1)
        # Strip font wrappers like \mathrm{...}, \text{...}, \mathit{...}, \mathbf{...}
        for _ in range(3):
            s = re.sub(r"\\(?:mathrm|text|mathit|mathbf|mathsf|rm|it|bf)\{([^{}]*)\}", r"\1", s)
        # Strip standard LaTeX math operator backslashes (\log, \ln, \exp, \left, \right, etc.)
        s = re.sub(r"\\(?:left|right)(?![A-Za-z])", "", s)
        s = re.sub(r"\\(log|ln|exp|sin|cos|tan|min|max|lim|det|Pr|arg|sup|inf)(?![A-Za-z])", r"\1", s)
        for cmd, ch in _GREEK.items():
            s = s.replace(cmd, ch)
        # Subscripts _{...} and _x
        s = re.sub(r"_\{([^{}]+)\}", lambda m: m.group(1).translate(_SUB_MAP), s)
        s = re.sub(r"_([0-9a-zA-Z])", lambda m: m.group(1).translate(_SUB_MAP), s)
        # Superscripts ^{...} and ^x
        s = re.sub(r"\^\{([^{}]+)\}", lambda m: m.group(1).translate(_SUP_MAP), s)
        s = re.sub(r"\^([0-9+\-n])", lambda m: m.group(1).translate(_SUP_MAP), s)
        s = s.replace("{", "").replace("}", "").replace(r"\,", " ").replace(r"\ ", " ")
        s = s.replace("-", "−")
        return s.strip()

    out = re.sub(r"\$([^$]+)\$", _conv, text)
    return out


def _rgba_to_hex(rgba) -> tuple[str, float]:
    """Convert matplotlib RGBA tuple to (#rrggbb, alpha)."""
    try:
        r, g, b = float(rgba[0]), float(rgba[1]), float(rgba[2])
        a = float(rgba[3]) if len(rgba) > 3 else 1.0
    except Exception:
        return ("#334155", 1.0)
    r = max(0, min(255, int(round(r * 255))))
    g = max(0, min(255, int(round(g * 255))))
    b = max(0, min(255, int(round(b * 255))))
    return (f"#{r:02x}{g:02x}{b:02x}", max(0.0, min(1.0, a)))


def _color_to_hex(color, fallback="#0072b2") -> tuple[str, float]:
    """Convert any matplotlib color spec to (#rrggbb, alpha)."""
    from matplotlib.colors import to_rgba
    try:
        return _rgba_to_hex(to_rgba(color))
    except Exception:
        return (fallback, 1.0)


def _raw_deflate(raw: bytes) -> bytes:
    """Raw DEFLATE stream (matches browser DecompressionStream('deflate-raw'))."""
    comp = zlib.compressobj(level=6, method=zlib.DEFLATED, wbits=-15)
    return comp.compress(raw) + comp.flush()


def _pack_bytes(raw: bytes, compress: bool) -> dict[str, Any]:
    if compress and len(raw) > 512:
        data = _raw_deflate(raw)
        if len(data) < len(raw) * 0.92:
            return {"b64": base64.b64encode(data).decode("ascii"), "enc": "deflate-raw"}
    return {"b64": base64.b64encode(raw).decode("ascii"), "enc": "raw"}


def _pack_float32(arr: np.ndarray, compress: bool) -> dict[str, Any]:
    f32 = np.ascontiguousarray(arr, dtype="<f4")
    p = _pack_bytes(f32.tobytes(), compress=compress)
    p["dtype"] = "f32"
    p["n"] = int(f32.size)
    return p


def _pack_int32(arr: np.ndarray, compress: bool) -> dict[str, Any]:
    i32 = np.ascontiguousarray(arr, dtype="<i4")
    p = _pack_bytes(i32.tobytes(), compress=compress)
    p["dtype"] = "i32"
    p["n"] = int(i32.size)
    return p


def _pack_uint(arr: np.ndarray, compress: bool) -> dict[str, Any]:
    mx = int(arr.max()) if arr.size else 0
    if mx <= 255:
        u = np.ascontiguousarray(arr, dtype="<u1")
        dt = "u8"
    elif mx <= 65535:
        u = np.ascontiguousarray(arr, dtype="<u2")
        dt = "u16"
    else:
        u = np.ascontiguousarray(arr, dtype="<u4")
        dt = "u32"
    p = _pack_bytes(u.tobytes(), compress=compress)
    p["dtype"] = dt
    p["n"] = int(u.size)
    return p


def _normalize_metadata(meta_obj, expected_len: int) -> tuple[dict[str, list[Any]], str | None, list[str]]:
    """Coerce DataFrame / dict-of-sequences into ({col: list}, label_col, link_keys)."""
    if meta_obj is None or expected_len <= 0:
        return {}, None, []
    label_col = None
    link_keys: list[str] = []
    raw = meta_obj
    if isinstance(meta_obj, dict) and "data" in meta_obj and (
        "id_col" in meta_obj or "label_col" in meta_obj or "link_keys" in meta_obj
    ):
        label_col = meta_obj.get("label_col") or meta_obj.get("id_col")
        link_keys = list(meta_obj.get("link_keys") or [])
        raw = meta_obj["data"]

    cols: dict[str, list[Any]] = {}
    if hasattr(raw, "columns") and hasattr(raw, "__getitem__"):
        # pandas DataFrame-like
        for c in list(raw.columns):
            vals = raw[c].tolist()
            if len(vals) == expected_len:
                cols[str(c)] = vals
    elif isinstance(raw, dict):
        for k, v in raw.items():
            if hasattr(v, "tolist"):
                vals = v.tolist()
            elif isinstance(v, (list, tuple)):
                vals = list(v)
            else:
                continue
            if len(vals) == expected_len:
                cols[str(k)] = vals

    if label_col is not None and str(label_col) not in cols:
        label_col = None
    link_keys = [k for k in link_keys if k in cols]
    return cols, (str(label_col) if label_col else None), link_keys


def _pack_columnar_meta(
    cols: dict[str, list[Any]],
    valid_mask: np.ndarray | None,
    compress: bool,
) -> dict[str, Any]:
    """Pack columnar metadata compactly (numeric Float32, dict-encoded cats, or UTF-8 lines)."""
    if not cols:
        return {}
    packed: dict[str, Any] = {}
    for name, vals in cols.items():
        if valid_mask is not None:
            vals = [v for v, keep in zip(vals, valid_mask) if keep]
        n = len(vals)
        if n == 0:
            continue
        # Detect numeric column
        is_num = True
        nums = []
        for v in vals:
            if v is None or (isinstance(v, float) and math.isnan(v)):
                nums.append(float("nan"))
            elif isinstance(v, (bool, np.bool_)):
                is_num = False
                break
            elif isinstance(v, (int, float, np.integer, np.floating)):
                nums.append(float(v))
            else:
                is_num = False
                break
        if is_num:
            arr64 = np.array(nums, dtype=np.float64)
            finite = arr64[np.isfinite(arr64)]
            all_finite = finite.size == arr64.size and arr64.size > 0
            is_int = bool(
                all_finite
                and np.all(finite == np.floor(finite))
                and np.max(np.abs(finite)) <= 2_147_483_647
            )
            if is_int:
                entry = _pack_int32(arr64.astype(np.int32), compress=compress)
                entry["kind"] = "int"
            else:
                arr = arr64.astype(np.float32)
                entry = _pack_float32(arr, compress=compress)
                entry["kind"] = "num"
            packed[name] = entry
            continue

        # String column: clean newlines/tabs
        strs = ["" if (v is None or (isinstance(v, float) and math.isnan(v))) else str(v).replace("\n", " ").replace("\r", " ") for v in vals]
        uniq = list(dict.fromkeys(strs))
        if len(uniq) <= max(64, int(n * 0.35)) and len(uniq) <= 65534:
            lookup = {s: i for i, s in enumerate(uniq)}
            idxs = np.array([lookup[s] for s in strs], dtype=np.uint32)
            entry = _pack_uint(idxs, compress=compress)
            entry["kind"] = "cat"
            entry["dict"] = uniq
            packed[name] = entry
        else:
            raw_utf8 = "\n".join(strs).encode("utf-8")
            entry = _pack_bytes(raw_utf8, compress=(compress or n >= 1500))
            entry["kind"] = "str"
            entry["n"] = n
            packed[name] = entry
    return packed


def _guess_label_col(cols: dict[str, list[Any]], preferred: str | None) -> str | None:
    if preferred and preferred in cols:
        return preferred
    priority = ("gene", "symbol", "locus", "locus_id", "id", "name", "label", "sample", "sample_id", "feature", "subfamily", "te")
    lower_map = {k.lower(): k for k in cols}
    for p in priority:
        if p in lower_map:
            return lower_map[p]
    # Otherwise first string-like column
    for k, vals in cols.items():
        sample = next((v for v in vals[:20] if v is not None and str(v).strip() != ""), None)
        if isinstance(sample, str):
            return k
    return next(iter(cols.keys()), None)


def _normalize_linestyle(ls) -> str:
    if ls in ("--", "dashed"):
        return "dashed"
    if ls in (":", "dotted"):
        return "dotted"
    if ls in ("-.", "dashdot"):
        return "dashdot"
    if ls in ("None", "none", "", " "):
        return "none"
    return "solid"


def _extract_legend_entries(legend) -> list[dict[str, str]]:
    """Read the entries of a Matplotlib legend: its own words and colours.

    Parameters: ``legend`` -- a ``matplotlib.legend.Legend`` or None.
    Returns: ``[{"label", "color", "kind"}]`` with kind ``box``, ``line`` or ``point``.

    Example::

        _extract_legend_entries(ax.get_legend())   # [{"label": "treated", "color": "#0072b2", "kind": "line"}]
    """
    if legend is None:
        return []
    handles = getattr(legend, "legend_handles", None) or getattr(legend, "legendHandles", None) or []
    out: list[dict[str, str]] = []
    for handle, text in zip(handles, legend.get_texts()):
        label = _mathtext_to_unicode(text.get_text().strip())
        if not label:
            continue
        colour, kind = None, "box"
        try:
            from matplotlib.collections import Collection
            from matplotlib.lines import Line2D
            from matplotlib.patches import Patch
            if isinstance(handle, Line2D):
                drawn_line = str(handle.get_linestyle()) not in ("None", "none", "", " ")
                kind = "line" if drawn_line else "point"
                colour = _color_to_hex(handle.get_color() if drawn_line else handle.get_markerfacecolor())[0]
            elif isinstance(handle, Patch):
                colour = _rgba_to_hex(handle.get_facecolor())[0]
            elif isinstance(handle, Collection):
                fc = np.atleast_2d(np.asarray(handle.get_facecolor(), dtype=float))
                if fc.size:
                    colour, kind = _rgba_to_hex(fc[0])[0], "point"
        except Exception:
            colour = None
        if colour:
            out.append({"label": label, "color": colour, "kind": kind})
    return out


def _is_colorbar_axes(ax) -> bool:
    if getattr(ax, "_colorbar", None) is not None:
        return True
    if ax.get_label() == "<colorbar>":
        return True
    return False


def _extract_colorbar_spec(ax) -> dict[str, Any] | None:
    """Extract colormap ramp, label, and limits from a colorbar Axes."""
    cb = getattr(ax, "_colorbar", None)
    pos = ax.get_position()
    bbox = [round(float(pos.x0), 4), round(float(pos.y0), 4), round(float(pos.width), 4), round(float(pos.height), 4)]
    orient = "vertical" if pos.height >= pos.width else "horizontal"
    label = _mathtext_to_unicode(ax.get_ylabel() if orient == "vertical" else ax.get_xlabel())
    vmin, vmax = (0.0, 1.0)
    ramp: list[str] = []
    if cb is not None and getattr(cb, "cmap", None) is not None:
        cmap = cb.cmap
        norm = getattr(cb, "norm", None)
        if norm is not None and norm.vmin is not None and norm.vmax is not None:
            vmin, vmax = float(norm.vmin), float(norm.vmax)
        steps = np.linspace(0.0, 1.0, 32)
        ramp = [_rgba_to_hex(cmap(t))[0] for t in steps]
    else:
        lim = ax.get_ylim() if orient == "vertical" else ax.get_xlim()
        vmin, vmax = float(lim[0]), float(lim[1])
        ramp = ["#440154", "#3b528b", "#21918c", "#5ec962", "#fde725"]
    return {
        "bbox": bbox,
        "orientation": orient,
        "label": label,
        "vmin": vmin,
        "vmax": vmax,
        "ramp": ramp,
    }


def _extract_tick_labels(ax, axis: str) -> dict[str, Any] | None:
    """Preserve explicit categorical tick labels (e.g. groups/genes) when non-numeric."""
    ticks = ax.get_xticks() if axis == "x" else ax.get_yticks()
    tlabels = [t.get_text().strip() for t in (ax.get_xticklabels() if axis == "x" else ax.get_yticklabels())]
    if not ticks.size or len(tlabels) != len(ticks):
        return None
    non_empty = [s for s in tlabels if s]
    if not non_empty:
        return None
    # Check whether labels are purely numeric (if so, let dynamic nice-ticks handle zoom)
    num_re = re.compile(r"^[+\-−]?\d+(?:\.\d+)?(?:[eE][+\-−]?\d+)?%?$")
    if all(num_re.match(s.replace(",", "")) for s in non_empty):
        return None
    # Also skip pure 10^k matplotlib log tick strings
    if all("10" in s and "$" in s for s in non_empty):
        return None
    pairs = [(float(p), _mathtext_to_unicode(lbl)) for p, lbl in zip(ticks, tlabels) if lbl and math.isfinite(float(p))]
    if not pairs:
        return None
    return {
        "pos": [round(p, 6) for p, _ in pairs],
        "labels": [lbl for _, lbl in pairs],
    }


def _resolve_artist_meta(artist, ax, data_arg):
    """Find metadata attached via attach_point_data() or passed via save_figure(data=...)."""
    if hasattr(artist, "_lab_interactive_meta"):
        return getattr(artist, "_lab_interactive_meta")
    if hasattr(artist, "_lab_interactive_container_meta"):
        return getattr(artist, "_lab_interactive_container_meta")
    if data_arg is None:
        return None
    if isinstance(data_arg, dict):
        if artist in data_arg:
            return data_arg[artist]
        if ax in data_arg:
            return data_arg[ax]
        lbl = getattr(artist, "get_label", lambda: "")()
        if lbl and lbl in data_arg:
            return data_arg[lbl]
        # Only treat dict as direct column mapping if values are sequences (not Axes/Artists)
        if data_arg and all(isinstance(k, str) for k in data_arg.keys()):
            first_v = next(iter(data_arg.values()))
            if isinstance(first_v, (list, tuple, np.ndarray)) or hasattr(first_v, "tolist"):
                return data_arg
        return None
    # DataFrame passed directly: applies if row count matches artist point count
    return data_arg


def _match_text_annotations_to_scatter(
    texts: list[dict[str, Any]],
    xs: np.ndarray,
    ys: np.ndarray,
    xlim: tuple[float, float],
    ylim: tuple[float, float],
) -> list[str] | None:
    """Auto-link data-space ax.text/annotate labels to nearest scatter points."""
    data_texts = [t for t in texts if t.get("coord") == "data" and t.get("text")]
    if not data_texts or xs.size == 0:
        return None
    dx_span = abs(xlim[1] - xlim[0]) or 1.0
    dy_span = abs(ylim[1] - ylim[0]) or 1.0
    labels = [""] * int(xs.size)
    matched = 0
    for t in data_texts:
        tx = t.get("target_x", t["x"])
        ty = t.get("target_y", t["y"])
        if not (math.isfinite(tx) and math.isfinite(ty)):
            continue
        nx = (xs - tx) / dx_span
        ny = (ys - ty) / dy_span
        d2 = nx * nx + ny * ny
        idx = int(np.argmin(d2))
        # Within 4.5% of panel diagonal
        if float(d2[idx]) <= 0.045 * 0.045:
            if not labels[idx]:
                labels[idx] = t["text"]
                matched += 1
    return labels if matched > 0 else None


# ---------------------------------------------------------------------------
# Matplotlib Figure -> Portable Scene JSON
# ---------------------------------------------------------------------------

def _normalize_linked_figures(linked_figures) -> list[dict[str, str]]:
    """Normalize linked_figures into [{stem, title, path, relation}]."""
    out: list[dict[str, str]] = []
    if not linked_figures:
        return out
    for item in linked_figures:
        if isinstance(item, str):
            stem = os.path.splitext(os.path.basename(item))[0]
            out.append({
                "stem": stem,
                "title": stem.replace("_", " "),
                "path": item,
                "relation": "linked",
            })
        elif isinstance(item, dict):
            path = str(item.get("path") or item.get("href") or "")
            stem = str(item.get("stem") or os.path.splitext(os.path.basename(path))[0] or "figure")
            out.append({
                "stem": stem,
                "title": str(item.get("title") or stem.replace("_", " ")),
                "path": path or f"{stem}.html",
                "relation": str(item.get("relation") or "linked"),
            })
    return out


def _detect_git_short_sha(script_path: str | None) -> str:
    """Return short git SHA (with -dirty marker if modified) when available."""
    import subprocess
    cwd = os.path.dirname(os.path.abspath(script_path)) if script_path and os.path.exists(script_path) else os.getcwd()
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=cwd, capture_output=True, text=True, timeout=3)
        if r.returncode != 0:
            return ""
        sha = r.stdout.strip()
        d = subprocess.run(["git", "status", "--porcelain"], cwd=cwd, capture_output=True, text=True, timeout=3)
        return f"{sha}-dirty" if d.stdout.strip() else sha
    except Exception:
        return ""


def _collect_entity_preview(panels: list[dict[str, Any]], cap: int = 500) -> list[str]:
    """Collect up to `cap` searchable entity tokens across panels for fast Atlas indexing."""
    seen: dict[str, None] = {}
    def _add(tok: str):
        t = str(tok or "").strip()
        if t and len(t) <= 80 and t not in seen and len(seen) < cap:
            seen[t] = None

    for p in panels:
        for tick_group in (p.get("xticks"), p.get("yticks")):
            if tick_group:
                for lbl in tick_group.get("labels", []):
                    _add(lbl)
        for txt in p.get("texts", []):
            _add(txt.get("text", ""))
        for l in p.get("layers", []):
            if l.get("type") == "bar":
                for b in l.get("bars", []):
                    for v in (b.get("meta") or {}).values():
                        if isinstance(v, str):
                            _add(v)
            meta = l.get("meta") or {}
            if isinstance(meta, dict):
                for spec in meta.values():
                    if isinstance(spec, dict) and spec.get("kind") == "cat":
                        for d in spec.get("dict", []):
                            _add(d)
    return list(seen.keys())


def _detect_genomic_columns(panels: list[dict[str, Any]]) -> bool:
    """Return True if any panel layer carries genomic coordinate columns or locus strings."""
    chr_cols = {"chr", "chrom", "chromosome", "seqnames", "seqname"}
    start_cols = {"start", "pos", "txstart", "begin"}
    locus_cols = {"locus", "window", "region", "coord", "coordinates", "locus_id"}
    for p in panels:
        for l in p.get("layers", []):
            meta = l.get("meta") or {}
            low = {k.lower(): k for k in meta}
            if (chr_cols & low.keys()) and (start_cols & low.keys()):
                return True
            if locus_cols & low.keys():
                return True
    return False


def extract_figure_scene(
    fig,
    *,
    stem: str = "figure",
    data=None,
    title: str | None = None,
    subtitle: str | None = None,
    notes: str | None = None,
    metadata: dict[str, Any] | None = None,
    link_key: str | list[str] | None = None,
    upstream: list[str] | None = None,
    script: str | None = None,
    linked_figures: list[Any] | None = None,
    downstream: list[str] | None = None,
    igv: dict[str, Any] | bool | None = None,
    html_path: str | None = None,
    compress: str | bool = "auto",
    compress_threshold: int = DEFAULT_COMPRESS_THRESHOLD,
) -> dict[str, Any]:
    """Extract a structured, compact, interactive scene dict from a Matplotlib Figure."""
    from matplotlib.collections import PathCollection, PolyCollection, QuadMesh
    from matplotlib.image import AxesImage
    from matplotlib.patches import Rectangle
    from matplotlib.text import Annotation

    # Force a layout draw so tick labels, positions, and transformed colors are populated
    try:
        fig.canvas.draw()
    except Exception:
        pass

    fig_w, fig_h = [float(v) for v in fig.get_size_inches()]
    suptitle = ""
    if getattr(fig, "_suptitle", None) is not None:
        suptitle = _mathtext_to_unicode(fig._suptitle.get_text().strip())

    # Identify shared axis groups
    sharex_groups: dict[int, int] = {}
    sharey_groups: dict[int, int] = {}
    next_gx = 1
    next_gy = 1
    data_axes = [ax for ax in fig.axes if ax.get_visible() and not _is_colorbar_axes(ax)]
    cbar_axes = [ax for ax in fig.axes if ax.get_visible() and _is_colorbar_axes(ax)]

    for ax in data_axes:
        if id(ax) not in sharex_groups:
            try:
                sibs = list(ax.get_shared_x_axes().get_siblings(ax))
            except Exception:
                sibs = [ax]
            if len([s for s in sibs if s in data_axes]) > 1:
                for s in sibs:
                    sharex_groups[id(s)] = next_gx
                next_gx += 1
        if id(ax) not in sharey_groups:
            try:
                sibs = list(ax.get_shared_y_axes().get_siblings(ax))
            except Exception:
                sibs = [ax]
            if len([s for s in sibs if s in data_axes]) > 1:
                for s in sibs:
                    sharey_groups[id(s)] = next_gy
                next_gy += 1

    panels: list[dict[str, Any]] = []
    total_points = 0
    total_dropped_nonfinite = 0
    panel_letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"

    for p_idx, ax in enumerate(data_axes):
        pos = ax.get_position()
        xlim = tuple(float(v) for v in ax.get_xlim())
        ylim = tuple(float(v) for v in ax.get_ylim())
        xscale = ax.get_xscale()
        yscale = ax.get_yscale()
        panel_title = _mathtext_to_unicode(ax.get_title().strip())
        if not panel_title:
            for loc in ("left", "right"):
                t_loc = _mathtext_to_unicode(ax.get_title(loc=loc).strip())
                if t_loc:
                    panel_title = t_loc
                    break
        xlabel = _mathtext_to_unicode(ax.get_xlabel().strip())
        ylabel = _mathtext_to_unicode(ax.get_ylabel().strip())

        # Extract texts & annotations first so scatter auto-linking can use them
        texts_out: list[dict[str, Any]] = []
        for txt in ax.texts:
            if not txt.get_visible():
                continue
            raw_s = txt.get_text().strip()
            if not raw_s:
                continue
            tx, ty = txt.get_position()
            try:
                tx, ty = float(tx), float(ty)
            except Exception:
                continue
            if not (math.isfinite(tx) and math.isfinite(ty)):
                continue
            tr = txt.get_transform()
            coord = "axes" if tr == ax.transAxes else "data"
            col_hex, col_a = _color_to_hex(txt.get_color(), "#1e293b")
            item = {
                "text": _mathtext_to_unicode(raw_s),
                "x": tx,
                "y": ty,
                "coord": coord,
                "size": float(txt.get_fontsize()),
                "color": col_hex,
                "alpha": round(col_a, 3),
                "italic": str(txt.get_fontstyle()).lower() in ("italic", "oblique"),
                "bold": str(txt.get_fontweight()).lower() in ("bold", "semibold", "heavy", "black", "700", "800"),
                "ha": txt.get_ha(),
                "va": txt.get_va(),
            }
            try:
                if abs(float(txt.get_rotation()) % 360.0 - 90.0) < 1.0:
                    item["angle"] = 90
            except Exception:
                pass
            if isinstance(txt, Annotation):
                try:
                    ax_x, ax_y = txt.xy
                    if math.isfinite(float(ax_x)) and math.isfinite(float(ax_y)):
                        item["target_x"] = float(ax_x)
                        item["target_y"] = float(ax_y)
                except Exception:
                    pass
            texts_out.append(item)

        layers: list[dict[str, Any]] = []
        reflines: list[dict[str, Any]] = []
        series_idx = 0

        # 1. Heatmaps / AxesImage
        for im in ax.images:
            if not im.get_visible():
                continue
            arr = np.ma.filled(im.get_array(), np.nan)
            if arr.ndim == 2:
                rows, cols = int(arr.shape[0]), int(arr.shape[1])
                ext = [float(v) for v in im.get_extent()]
                vmin, vmax = im.get_clim()
                vmin = float(vmin) if vmin is not None and math.isfinite(vmin) else float(np.nanmin(arr))
                vmax = float(vmax) if vmax is not None and math.isfinite(vmax) else float(np.nanmax(arr))
                if vmin == vmax:
                    vmax = vmin + 1.0
                cmap = im.get_cmap()
                lut = [_rgba_to_hex(cmap(t))[0] for t in np.linspace(0.0, 1.0, 256)]
                use_comp = (compress is True) or (compress == "auto" and rows * cols >= compress_threshold)
                val_pack = _pack_float32(arr.astype(np.float32).ravel(), compress=use_comp)
                layers.append({
                    "type": "heatmap",
                    "id": f"p{p_idx}_s{series_idx}",
                    "label": im.get_label() if not im.get_label().startswith("_") else "Heatmap",
                    "rows": rows,
                    "cols": cols,
                    "extent": ext,
                    "origin": getattr(im, "origin", "upper"),
                    "vmin": vmin,
                    "vmax": vmax,
                    "lut": lut,
                    "values": val_pack,
                    "alpha": float(im.get_alpha() if im.get_alpha() is not None else 1.0),
                })
                series_idx += 1
                total_points += rows * cols

        # 2. QuadMesh (pcolormesh)
        for coll in ax.collections:
            if not coll.get_visible() or not isinstance(coll, QuadMesh):
                continue
            arr = coll.get_array()
            if arr is None:
                continue
            arr_2d = np.ma.filled(arr, np.nan)
            coords = getattr(coll, "_coordinates", None)
            if coords is None:
                continue
            if arr_2d.ndim == 1 and coords.ndim == 3:
                r_m, c_m = coords.shape[0] - 1, coords.shape[1] - 1
                if r_m * c_m == arr_2d.size:
                    arr_2d = arr_2d.reshape(r_m, c_m)
            if arr_2d.ndim != 2:
                continue
            rows, cols = int(arr_2d.shape[0]), int(arr_2d.shape[1])
            xs_c = coords[:, :, 0]
            ys_c = coords[:, :, 1]
            ext = [float(np.nanmin(xs_c)), float(np.nanmax(xs_c)), float(np.nanmin(ys_c)), float(np.nanmax(ys_c))]
            vmin, vmax = coll.get_clim()
            vmin = float(vmin) if vmin is not None and math.isfinite(vmin) else float(np.nanmin(arr_2d))
            vmax = float(vmax) if vmax is not None and math.isfinite(vmax) else float(np.nanmax(arr_2d))
            if vmin == vmax:
                vmax = vmin + 1.0
            cmap = coll.get_cmap()
            lut = [_rgba_to_hex(cmap(t))[0] for t in np.linspace(0.0, 1.0, 256)]
            use_comp = (compress is True) or (compress == "auto" and rows * cols >= compress_threshold)
            layers.append({
                "type": "heatmap",
                "id": f"p{p_idx}_s{series_idx}",
                "label": coll.get_label() if not coll.get_label().startswith("_") else "Heatmap",
                "rows": rows,
                "cols": cols,
                "extent": ext,
                "origin": "lower",
                "vmin": vmin,
                "vmax": vmax,
                "lut": lut,
                "values": _pack_float32(arr_2d.astype(np.float32).ravel(), compress=use_comp),
                "alpha": float(coll.get_alpha() if coll.get_alpha() is not None else 1.0),
            })
            series_idx += 1
            total_points += rows * cols

        # 3. Polygons (PolyCollection: fill_between, violins, KDE ribbons)
        for coll in ax.collections:
            if not coll.get_visible() or not isinstance(coll, PolyCollection):
                continue
            paths = coll.get_paths()
            if not paths:
                continue
            fcs = coll.get_facecolors()
            ecs = coll.get_edgecolors()
            fc_hex, fc_a = _rgba_to_hex(fcs[0]) if len(fcs) else ("#0072b2", 0.25)
            ec_hex, ec_a = _rgba_to_hex(ecs[0]) if len(ecs) else (fc_hex, 0.0)
            if coll.get_alpha() is not None:
                fc_a = float(coll.get_alpha())
            polys = []
            for pth in paths:
                verts = np.asarray(pth.vertices, dtype=float)
                if verts.ndim != 2 or verts.shape[0] < 3:
                    continue
                mask = np.isfinite(verts[:, 0]) & np.isfinite(verts[:, 1])
                verts = verts[mask]
                if verts.shape[0] < 3:
                    continue
                # Downsample ultra-dense polygon outlines gently (>1500 verts per poly)
                if verts.shape[0] > 1500:
                    step = max(1, verts.shape[0] // 1500)
                    verts = verts[::step]
                polys.append([
                    [round(float(v), 5) for v in verts[:, 0]],
                    [round(float(v), 5) for v in verts[:, 1]],
                ])
            if polys:
                lbl = coll.get_label()
                layers.append({
                    "type": "polygon",
                    "id": f"p{p_idx}_s{series_idx}",
                    "label": lbl if lbl and not lbl.startswith("_") else f"Region {series_idx + 1}",
                    "has_label": bool(lbl and not lbl.startswith("_")),
                    "fill": fc_hex,
                    "fill_alpha": round(fc_a, 3),
                    "stroke": ec_hex,
                    "stroke_alpha": round(ec_a, 3),
                    "polygons": polys,
                })
                series_idx += 1

        # 4. Bars / Rectangle patches
        bar_rects = [p for p in ax.patches if isinstance(p, Rectangle) and p is not ax.patch and p.get_visible()]
        if bar_rects:
            # Group bars by label (preserving legend groups cleanly)
            groups: dict[str, list[Rectangle]] = {}
            for r in bar_rects:
                lbl = r.get_label()
                if not lbl or lbl.startswith("_"):
                    lbl = "__bars__"
                groups.setdefault(lbl, []).append(r)

            for g_lbl, rects in groups.items():
                meta_raw = None
                for r in rects:
                    meta_raw = _resolve_artist_meta(r, ax, data)
                    if meta_raw is not None:
                        break
                # Check if container attached metadata on first rect
                cols_m, pref_lbl, lkeys = _normalize_metadata(meta_raw, len(rects))
                lbl_col = _guess_label_col(cols_m, pref_lbl)
                items = []
                for idx_r, r in enumerate(rects):
                    bx, by = float(r.get_x()), float(r.get_y())
                    bw, bh = float(r.get_width()), float(r.get_height())
                    if not all(math.isfinite(v) for v in (bx, by, bw, bh)):
                        continue
                    fc_hex, fc_a = _rgba_to_hex(r.get_facecolor())
                    ec_hex, ec_a = _rgba_to_hex(r.get_edgecolor())
                    row_meta = {k: vals[idx_r] for k, vals in cols_m.items()} if cols_m else {}
                    items.append({
                        "x": bx, "y": by, "w": bw, "h": bh,
                        "fill": fc_hex, "alpha": round(fc_a, 3),
                        "stroke": ec_hex, "stroke_alpha": round(ec_a, 3),
                        "meta": row_meta,
                    })
                if items:
                    layers.append({
                        "type": "bar",
                        "id": f"p{p_idx}_s{series_idx}",
                        "label": g_lbl if g_lbl != "__bars__" else f"Bars {series_idx + 1}",
                        "has_label": g_lbl != "__bars__",
                        "color": items[0]["fill"],
                        "label_col": lbl_col,
                        "link_keys": lkeys,
                        "bars": items,
                    })
                    series_idx += 1
                    total_points += len(items)

        # 5. Lines & Reference Lines (Line2D)
        for line in ax.lines:
            if not line.get_visible():
                continue
            xdata = np.asarray(line.get_xdata(), dtype=float)
            ydata = np.asarray(line.get_ydata(), dtype=float)
            if xdata.size == 0 or ydata.size == 0:
                continue
            col_hex, col_a = _color_to_hex(line.get_color(), "#0072b2")
            if line.get_alpha() is not None:
                col_a = float(line.get_alpha())
            ls = _normalize_linestyle(line.get_linestyle())
            lw = float(line.get_linewidth() or 1.2)
            lbl = line.get_label()
            clean_lbl = lbl if lbl and not lbl.startswith("_") else ""

            # Detect axhline / axvline blended transforms
            tr = line.get_transform()
            if tr == ax.get_yaxis_transform() and ydata.size >= 1 and math.isfinite(float(ydata[0])):
                reflines.append({
                    "orient": "h",
                    "value": float(ydata[0]),
                    "color": col_hex,
                    "alpha": round(col_a, 3),
                    "ls": ls,
                    "lw": lw,
                    "label": clean_lbl,
                })
                continue
            if tr == ax.get_xaxis_transform() and xdata.size >= 1 and math.isfinite(float(xdata[0])):
                reflines.append({
                    "orient": "v",
                    "value": float(xdata[0]),
                    "color": col_hex,
                    "alpha": round(col_a, 3),
                    "ls": ls,
                    "lw": lw,
                    "label": clean_lbl,
                })
                continue

            valid = np.isfinite(xdata) & np.isfinite(ydata)
            if xscale == "log":
                valid &= (xdata > 0)
            if yscale == "log":
                valid &= (ydata > 0)
            dropped = int(xdata.size - np.count_nonzero(valid))
            total_dropped_nonfinite += dropped
            xv = xdata[valid]
            yv = ydata[valid]
            if xv.size == 0:
                continue
            use_comp = (compress is True) or (compress == "auto" and xv.size >= compress_threshold)
            meta_raw = _resolve_artist_meta(line, ax, data)
            cols_m, pref_lbl, lkeys = _normalize_metadata(meta_raw, int(xdata.size))
            lbl_col = _guess_label_col(cols_m, pref_lbl)
            marker = str(line.get_marker() or "None")
            if marker in ("None", "none", "", " "):
                marker = "none"
            layers.append({
                "type": "line",
                "id": f"p{p_idx}_s{series_idx}",
                "label": clean_lbl or f"Series {series_idx + 1}",
                "has_label": bool(clean_lbl),
                "color": col_hex,
                "alpha": round(col_a, 3),
                "lw": lw,
                "ls": ls,
                "marker": marker,
                "ms": float(line.get_markersize() or 4.0),
                "n": int(xv.size),
                "x": _pack_float32(xv, compress=use_comp),
                "y": _pack_float32(yv, compress=use_comp),
                "label_col": lbl_col,
                "link_keys": lkeys,
                "meta": _pack_columnar_meta(cols_m, valid, compress=use_comp),
            })
            series_idx += 1
            total_points += int(xv.size)

        # 6. Scatter / PathCollection
        for coll in ax.collections:
            if not coll.get_visible() or not isinstance(coll, PathCollection):
                continue
            offsets = coll.get_offsets()
            if offsets is None or len(offsets) == 0:
                continue
            xy = np.ma.filled(np.asarray(offsets, dtype=float), np.nan)
            if xy.ndim != 2 or xy.shape[1] < 2:
                continue
            xs_all = xy[:, 0]
            ys_all = xy[:, 1]
            n_raw = int(xs_all.size)
            valid = np.isfinite(xs_all) & np.isfinite(ys_all)
            if xscale == "log":
                valid &= (xs_all > 0)
            if yscale == "log":
                valid &= (ys_all > 0)
            total_dropped_nonfinite += int(n_raw - np.count_nonzero(valid))
            xv = xs_all[valid]
            yv = ys_all[valid]
            n_pts = int(xv.size)
            if n_pts == 0:
                continue

            # Resolve colors (handle colormapped arrays cleanly)
            arr_c = coll.get_array()
            if arr_c is not None and len(arr_c) == n_raw:
                fcs = coll.to_rgba(np.ma.filled(arr_c, np.nan))
            else:
                fcs = coll.get_facecolors()
            ecs = coll.get_edgecolors()
            hollow = False
            if len(fcs) == 0 and len(ecs) > 0:
                fcs = ecs
                hollow = True

            if len(fcs) == 0:
                color_spec: dict[str, Any] = {"mode": "single", "hex": "#0072b2", "alpha": 0.85}
            elif len(fcs) == 1:
                hx, al = _rgba_to_hex(fcs[0])
                if coll.get_alpha() is not None:
                    al = float(coll.get_alpha())
                color_spec = {"mode": "single", "hex": hx, "alpha": round(al, 3)}
            else:
                # Per-point colors: deduplicate into compact palette!
                fcs_v = fcs[valid] if len(fcs) == n_raw else np.resize(fcs, (n_pts, 4))
                # Quantize RGB to uint8 cleanly via vectorized numpy
                rgb = np.clip(np.round(fcs_v[:, :3] * 255.0), 0, 255).astype(np.uint8)
                codes = (rgb[:, 0].astype(np.uint32) << 16) | (rgb[:, 1].astype(np.uint32) << 8) | rgb[:, 2].astype(np.uint32)
                uniq_codes, inv = np.unique(codes, return_inverse=True)
                palette = [f"#{(c >> 16) & 255:02x}{(c >> 8) & 255:02x}{c & 255:02x}" for c in uniq_codes.tolist()]
                al = float(coll.get_alpha()) if coll.get_alpha() is not None else float(np.median(fcs_v[:, 3]))
                if len(palette) == 1:
                    color_spec = {"mode": "single", "hex": palette[0], "alpha": round(al, 3)}
                else:
                    use_comp_c = (compress is True) or (compress == "auto" and n_pts >= compress_threshold)
                    color_spec = {
                        "mode": "palette",
                        "palette": palette,
                        "idx": _pack_uint(inv, compress=use_comp_c),
                        "alpha": round(al, 3),
                    }

            # Sizes -> radii in CSS pixels
            sizes = np.asarray(coll.get_sizes(), dtype=float)
            if sizes.size == 0:
                r_spec: dict[str, Any] = {"mode": "single", "r": 3.0}
            elif sizes.size == 1 or float(np.ptp(sizes)) < 1e-6:
                r_px = max(1.6, min(14.0, math.sqrt(max(float(sizes[0]), 1.0)) * 0.65))
                r_spec = {"mode": "single", "r": round(r_px, 2)}
            else:
                sv = sizes[valid] if sizes.size == n_raw else np.resize(sizes, n_pts)
                rv = np.clip(np.sqrt(np.maximum(sv, 1.0)) * 0.65, 1.6, 16.0).astype(np.float32)
                use_comp_r = (compress is True) or (compress == "auto" and n_pts >= compress_threshold)
                r_spec = {"mode": "array", "r": _pack_float32(rv, compress=use_comp_r)}

            use_comp = (compress is True) or (compress == "auto" and n_pts >= compress_threshold)
            meta_raw = _resolve_artist_meta(coll, ax, data)
            cols_m, pref_lbl, lkeys = _normalize_metadata(meta_raw, n_raw)

            # Auto-attach nearest ax.text labels if no explicit label column exists
            if not cols_m:
                auto_lbls = _match_text_annotations_to_scatter(texts_out, xv, yv, xlim, ylim)
                if auto_lbls is not None:
                    cols_m = {"annotation": auto_lbls}
                    valid_for_meta = None
                else:
                    valid_for_meta = valid
            else:
                valid_for_meta = valid

            # Also include color-mapped numeric value if present and not already in cols_m
            if arr_c is not None and len(arr_c) == n_raw and "color_value" not in cols_m:
                c_vals = np.ma.filled(arr_c, np.nan).tolist()
                if valid_for_meta is None:
                    c_vals = [v for v, keep in zip(c_vals, valid) if keep]
                cols_m["color_value"] = c_vals

            lbl_col = _guess_label_col(cols_m, pref_lbl)
            lbl = coll.get_label()
            clean_lbl = lbl if lbl and not lbl.startswith("_") else f"Scatter {series_idx + 1}"
            swatch = color_spec["hex"] if color_spec["mode"] == "single" else color_spec["palette"][0]

            layers.append({
                "type": "scatter",
                "id": f"p{p_idx}_s{series_idx}",
                "label": clean_lbl,
                "has_label": bool(lbl and not lbl.startswith("_")),
                "swatch": swatch,
                "hollow": hollow,
                "n": n_pts,
                "x": _pack_float32(xv, compress=use_comp),
                "y": _pack_float32(yv, compress=use_comp),
                "color": color_spec,
                "radius": r_spec,
                "label_col": lbl_col,
                "link_keys": lkeys,
                "meta": _pack_columnar_meta(cols_m, valid_for_meta, compress=use_comp),
            })
            series_idx += 1
            total_points += n_pts

        # Grid lines presence
        has_xgrid = any(gl.get_visible() for gl in ax.get_xgridlines())
        has_ygrid = any(gl.get_visible() for gl in ax.get_ygridlines())

        letter = panel_letters[p_idx] if p_idx < len(panel_letters) else str(p_idx + 1)
        panels.append({
            "id": f"panel_{p_idx}",
            "letter": letter,
            "title": panel_title,
            "xlabel": xlabel,
            "ylabel": ylabel,
            "bbox": [round(float(pos.x0), 4), round(float(pos.y0), 4), round(float(pos.width), 4), round(float(pos.height), 4)],
            "xlim": [xlim[0], xlim[1]],
            "ylim": [ylim[0], ylim[1]],
            "xscale": xscale,
            "yscale": yscale,
            "xticks": _extract_tick_labels(ax, "x"),
            "yticks": _extract_tick_labels(ax, "y"),
            "sharex": sharex_groups.get(id(ax)),
            "sharey": sharey_groups.get(id(ax)),
            "xgrid": has_xgrid,
            "ygrid": has_ygrid,
            "layers": layers,
            "reflines": reflines,
            "texts": texts_out,
            "legend": _extract_legend_entries(ax.get_legend()),
        })

    colorbars = [cb for cb in (_extract_colorbar_spec(ax) for ax in cbar_axes) if cb is not None]

    global_link_keys = (
        [link_key] if isinstance(link_key, str)
        else ([str(k) for k in link_key if k] if isinstance(link_key, (list, tuple)) else [])
    )
    lineage: dict[str, Any] = {
        "upstream": [str(u) for u in (upstream or []) if u],
        "script": str(script) if script else "",
        "git_commit": _detect_git_short_sha(script) if script else "",
        "linked_figures": _normalize_linked_figures(linked_figures),
        "downstream": [str(d) for d in (downstream or []) if d],
    }

    scene: dict[str, Any] = {
        "schema": "lab-figure-interactive/v1",
        "stem": stem,
        "title": title or suptitle or stem.replace("_", " "),
        "subtitle": subtitle or "",
        "notes": notes or "",
        "created_utc": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "figsize_in": [round(fig_w, 3), round(fig_h, 3)],
        "total_points": int(total_points),
        "dropped_nonfinite": int(total_dropped_nonfinite),
        "lod_threshold": DEFAULT_LOD_THRESHOLD,
        "link_keys": global_link_keys,
        "lineage": lineage,
        "entities": _collect_entity_preview(panels),
        "metadata": metadata or {},
        "legend": [e for lg in getattr(fig, "legends", []) for e in _extract_legend_entries(lg)],
        "panels": panels,
        "colorbars": colorbars,
    }
    if _IGV_BRIDGE is not None:
        igv_payload = _IGV_BRIDGE.build_igv_payload(
            igv,
            html_path=html_path,
            has_genomic_columns=_detect_genomic_columns(panels),
        )
        if igv_payload is not None:
            scene["igv"] = igv_payload
    return scene


# ---------------------------------------------------------------------------
# Self-Contained HTML5 Canvas + Spatial Grid Viewer Template
# ---------------------------------------------------------------------------

_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="page-check" content="skip">
<title>__TITLE_ESC__ — Interactive Scientific Figure</title>
<style>
:root {
  --bg: #f5f7fa;
  --surface: #ffffff;
  --surface-2: #f1f5f9;
  --border: #d8e1ec;
  --text: #0f172a;
  --text-muted: #475569;
  --text-faint: #64748b;
  --accent: #0072b2;
  --accent-soft: rgba(0, 114, 178, 0.12);
  --highlight: #d55e00;
  --pin: #009e73;
  --canvas-bg: #ffffff;
  --axis-color: #334155;
  --grid-color: #e2e8f0;
  --crosshair: rgba(0, 114, 178, 0.55);
  --shadow: 0 2px 10px rgba(15, 23, 42, 0.06);
  --radius: 8px;
  --font: Arial, Helvetica, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}
html[data-theme="dark"] {
  /* Sage Horizon approved dark palette */
  --bg: #0c1320;
  --surface: #131e30;
  --surface-2: #19263c;
  --border: #25354f;
  --text: #e5ece2;
  --text-muted: #b5c3bc;
  --text-faint: #8496a8;
  --accent: #7c9fc4;
  --accent-soft: rgba(124, 159, 196, 0.18);
  --highlight: #ebae7e;
  --pin: #9dbb87;
  --canvas-bg: #0f1827;
  --axis-color: #b5c3bc;
  --grid-color: #1f2f46;
  --crosshair: rgba(235, 174, 126, 0.65);
  --shadow: 0 4px 16px rgba(0, 0, 0, 0.35);
}
@page {
  margin: 12mm;
  @bottom-center {
    content: counter(page) " of " counter(pages);
    font-family: Arial, sans-serif;
    font-size: 9pt;
    color: #475569;
  }
}
* { box-sizing: border-box; }
html, body {
  margin: 0;
  padding: 0;
  height: 100%;
  background: var(--bg);
  color: var(--text);
  font-family: var(--font);
  font-size: 13px;
  line-height: 1.45;
  overflow: hidden;
}
.app {
  display: flex;
  flex-direction: column;
  height: 100vh;
  width: 100vw;
}
.toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 14px;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  box-shadow: var(--shadow);
  z-index: 20;
  flex-wrap: wrap;
}
.title-block {
  display: flex;
  flex-direction: column;
  min-width: 160px;
  margin-right: 6px;
}
.title-main {
  font-size: 14px;
  font-weight: 700;
  color: var(--text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 480px;
}
.title-sub {
  font-size: 11px;
  color: var(--text-faint);
  display: flex;
  align-items: center;
  gap: 6px;
}
.pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  font-size: 11px;
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
}
.toolbar-spacer { flex: 1; min-width: 8px; }
.search-wrap {
  position: relative;
  display: flex;
  align-items: center;
}
.search-input {
  width: 210px;
  padding: 5px 28px 5px 10px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text);
  font-size: 12px;
  font-family: var(--font);
  outline: none;
  transition: border-color 0.15s;
}
.search-input:focus { border-color: var(--accent); background: var(--surface); }
.search-count {
  position: absolute;
  right: 7px;
  font-size: 10px;
  color: var(--text-faint);
  pointer-events: none;
}
.btn-group {
  display: inline-flex;
  border: 1px solid var(--border);
  border-radius: 6px;
  overflow: hidden;
  background: var(--surface-2);
}
.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 5px 9px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--surface);
  color: var(--text);
  font-size: 12px;
  font-family: var(--font);
  cursor: pointer;
  user-select: none;
  transition: background 0.12s, border-color 0.12s, color 0.12s;
  white-space: nowrap;
}
.btn:hover { background: var(--surface-2); border-color: var(--accent); }
.btn.active {
  background: var(--accent);
  color: #ffffff;
  border-color: var(--accent);
}
.btn-group .btn {
  border: none;
  border-radius: 0;
  border-right: 1px solid var(--border);
}
.btn-group .btn:last-child { border-right: none; }
.btn-icon {
  padding: 5px 7px;
  min-width: 30px;
}
.workspace {
  display: flex;
  flex: 1;
  min-height: 0;
  position: relative;
}
.stage-wrap {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  padding: 12px;
  gap: 8px;
  overflow: hidden;
}
.legend-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 6px 10px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  min-height: 34px;
}
.legend-bar.empty { display: none; }
.legend-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text);
  font-size: 11.5px;
  cursor: pointer;
  user-select: none;
  transition: opacity 0.12s, border-color 0.12s;
}
.legend-chip:hover { border-color: var(--accent); }
.legend-chip.hidden { opacity: 0.35; text-decoration: line-through; }
.legend-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  flex-shrink: 0;
}
.canvas-stage {
  position: relative;
  flex: 1;
  min-height: 0;
  background: var(--canvas-bg);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  overflow: hidden;
}
#plot-canvas {
  display: block;
  width: 100%;
  height: 100%;
  cursor: default;
  touch-action: none;
}
#plot-canvas.in-panel { cursor: grab; }
#plot-canvas.dragging { cursor: grabbing; }
#plot-canvas.box-zoom { cursor: crosshair; }
#plot-canvas.hovering { cursor: pointer; }
body.embedded .toolbar { padding: 5px 8px; gap: 5px; }
body.embedded .title-main { font-size: 12.5px; max-width: 240px; }
body.embedded .search-input { width: 140px; padding: 4px 24px 4px 8px; font-size: 11.5px; }
body.embedded .btn { padding: 4px 7px; font-size: 11.5px; }
body.embedded .statusbar { display: none; }
body.embedded .stage-wrap { padding: 6px; gap: 5px; }
.panel-overlays {
  position: absolute;
  inset: 0;
  pointer-events: none;
}
.panel-max-btn {
  position: absolute;
  pointer-events: auto;
  width: 24px;
  height: 24px;
  border-radius: 5px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-muted);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  cursor: pointer;
  opacity: 0.72;
  transition: opacity 0.12s, border-color 0.12s;
}
.panel-max-btn:hover { opacity: 1; border-color: var(--accent); color: var(--accent); }
.tooltip {
  position: fixed;
  pointer-events: none;
  z-index: 50;
  background: var(--surface);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 7px 10px;
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.18);
  font-size: 12px;
  max-width: 300px;
  display: none;
}
.tooltip-title {
  font-weight: 700;
  color: var(--text);
  margin-bottom: 3px;
  display: flex;
  align-items: center;
  gap: 6px;
}
.tooltip-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-size: 11.5px;
  color: var(--text-muted);
}
.tooltip-val {
  font-family: var(--mono);
  color: var(--text);
  font-weight: 500;
}
.inspector {
  width: 330px;
  max-width: 42vw;
  background: var(--surface);
  border-left: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  transition: width 0.18s ease, min-width 0.18s ease;
}
.inspector.collapsed {
  display: none !important;
  width: 0;
  min-width: 0;
  border-left: none;
  box-shadow: none;
}
.inspector-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 12px;
  border-bottom: 1px solid var(--border);
  font-weight: 700;
  font-size: 13px;
}
.inspector-body {
  flex: 1;
  overflow-y: auto;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.card {
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 10px;
}
.card-title {
  font-size: 11.5px;
  font-weight: 700;
  color: var(--text-muted);
  text-transform: uppercase;
  letter-spacing: 0.03em;
  margin-bottom: 7px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.kv-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
.kv-table tr { border-bottom: 1px solid var(--border); }
.kv-table tr:last-child { border-bottom: none; }
.kv-table th {
  text-align: left;
  padding: 4px 6px 4px 0;
  color: var(--text-muted);
  font-weight: 600;
  vertical-align: top;
  width: 40%;
}
.kv-table td {
  padding: 4px 0;
  font-family: var(--mono);
  font-size: 11.5px;
  color: var(--text);
  word-break: break-word;
}
.pin-table-wrap {
  max-height: 210px;
  overflow: auto;
  border: 1px solid var(--border);
  border-radius: 5px;
  background: var(--surface);
}
.pin-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 11px;
  font-family: var(--mono);
}
.pin-table th, .pin-table td {
  padding: 4px 6px;
  border-bottom: 1px solid var(--border);
  text-align: left;
  white-space: nowrap;
}
.pin-table th {
  position: sticky;
  top: 0;
  background: var(--surface-2);
  color: var(--text-muted);
  font-family: var(--font);
}
.pin-table tr:hover td { background: var(--accent-soft); cursor: pointer; }
.empty-hint {
  color: var(--text-faint);
  font-size: 12px;
  text-align: left;
}
.action-row {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: 8px;
}
.statusbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 5px 14px;
  background: var(--surface);
  border-top: 1px solid var(--border);
  font-size: 11px;
  color: var(--text-faint);
  flex-wrap: wrap;
}
.kbd {
  display: inline-block;
  padding: 0 4px;
  border: 1px solid var(--border);
  border-radius: 3px;
  background: var(--surface-2);
  font-family: var(--mono);
  font-size: 10px;
  color: var(--text-muted);
}
.toast {
  position: fixed;
  bottom: 36px;
  left: 50%;
  transform: translateX(-50%);
  background: var(--text);
  color: var(--surface);
  padding: 6px 14px;
  border-radius: 999px;
  font-size: 12px;
  z-index: 60;
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.2s;
}
.toast.show { opacity: 0.95; }
@media (max-width: 960px) {
  .inspector {
    position: absolute; right: 0; top: 0; bottom: 0; z-index: 30;
    width: 300px; max-width: 82vw; box-shadow: -6px 0 24px rgba(15, 23, 42, 0.22);
  }
  .inspector.collapsed { display: none !important; width: 0; box-shadow: none; }
}
__IGV_CSS__
</style>
</head>
<body>
<div class="app">
  <header class="toolbar">
    <div class="title-block">
      <div class="title-main" id="fig-title">__TITLE_ESC__</div>
      <div class="title-sub">
        <span class="pill" id="stat-points">0 pts</span>
        <span class="pill" id="stat-zoom">1.0×</span>
        <span class="pill" id="stat-render">Canvas</span>
      </div>
    </div>

    <div class="search-wrap">
      <input id="search-box" class="search-input" type="search" placeholder="Search label or metadata (/)" aria-label="Search points">
      <span class="search-count" id="search-count"></span>
    </div>
    <button class="btn" id="btn-focus-matches" title="Zoom to search matches" style="display:none">Focus</button>

    <div class="toolbar-spacer"></div>

    <div class="btn-group" role="group" aria-label="Interaction mode">
      <button class="btn active" id="btn-mode-pan" title="Drag to pan, scroll to zoom">Pan</button>
      <button class="btn" id="btn-mode-box" title="Drag rectangle to zoom in (B)">Box Zoom</button>
      <button class="btn" id="btn-mode-brush" title="Drag rectangle to select & cross-highlight across panels (F)">Brush</button>
    </div>

    <div class="btn-group" role="group" aria-label="Zoom controls">
      <button class="btn btn-icon" id="btn-zoom-in" title="Zoom in (+)">+</button>
      <button class="btn btn-icon" id="btn-zoom-out" title="Zoom out (−)">−</button>
      <button class="btn" id="btn-reset" title="Reset zoom, filters, and search (R)">Reset View</button>
    </div>

    <button class="btn" id="btn-export-png" title="Download high-resolution PNG snapshot">PNG 2×</button>
    <button class="btn" id="btn-export-csv" title="Download visible (or pinned) points as CSV">CSV</button>
    <button class="btn btn-icon" id="btn-theme" title="Toggle Light / Sage Horizon Dark theme" aria-label="Toggle theme">◐</button>
    <button class="btn btn-icon" id="btn-sidebar" title="Hide inspector" aria-controls="inspector" aria-expanded="true">
      <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <rect x="1.5" y="2.2" width="13" height="11.6" rx="2"/>
        <line x1="10.2" y1="2.2" x2="10.2" y2="13.8"/>
      </svg>
    </button>
  </header>

  <main class="workspace">
    <section class="stage-wrap">
      <div class="legend-bar empty" id="legend-bar"></div>
      <div class="canvas-stage" id="canvas-stage">
        <canvas id="plot-canvas"></canvas>
        <div class="panel-overlays" id="panel-overlays"></div>
      </div>
__IGV_HTML__
    </section>

    <aside class="inspector" id="inspector" aria-label="Point inspector">
      <div class="inspector-head">
        <span>Data Inspector</span>
        <span class="pill" id="inspector-panel-tag">Panel A</span>
      </div>
      <div class="inspector-body">
        <div class="card">
          <div class="card-title">
            <span>Selected Datum</span>
            <span id="sel-coords-badge"></span>
          </div>
          <div id="sel-content" class="empty-hint">
            Click any dot, bar, line vertex, or heatmap cell to inspect all values and metadata. Hold <b>Shift + Click</b> to pin multiple points for comparison.
          </div>
        </div>

        <div class="card" id="linked-card" style="display:none">
          <div class="card-title">
            <span id="linked-title">Linked Across Panels</span>
            <button class="btn" id="btn-clear-link" style="padding:2px 6px;font-size:11px">Clear</button>
          </div>
          <div id="linked-body" style="font-size:12px;color:var(--text-muted)"></div>
          <div class="action-row" id="linked-actions"></div>
        </div>

        <div class="card" id="brush-card" style="display:none">
          <div class="card-title">
            <span>Brushed Selection (<span id="brush-count">0</span>)</span>
            <button class="btn" id="btn-clear-brush" style="padding:2px 6px;font-size:11px">Clear</button>
          </div>
          <div id="brush-body" style="font-size:12px;color:var(--text-muted)"></div>
          <div class="action-row">
            <button class="btn" id="btn-csv-brush" style="font-size:11px">Download Brushed CSV</button>
            <button class="btn" id="btn-bed-brush" style="font-size:11px;display:none">Export Brushed BED</button>
          </div>
        </div>

        <div class="card" id="pins-card" style="display:none">
          <div class="card-title">
            <span>Pinned Points (<span id="pin-count">0</span>)</span>
            <button class="btn" id="btn-clear-pins" style="padding:2px 6px;font-size:11px">Clear</button>
          </div>
          <div class="pin-table-wrap">
            <table class="pin-table" id="pin-table"></table>
          </div>
          <div class="action-row">
            <button class="btn" id="btn-copy-pins" style="font-size:11px">Copy TSV</button>
            <button class="btn" id="btn-csv-pins" style="font-size:11px">Download Pinned CSV</button>
            <button class="btn primary" id="btn-igv-cmp-pins" style="font-size:11px;display:none">Compare 2 in IGV</button>
            <button class="btn" id="btn-bed-pins" style="font-size:11px;display:none">Export BED</button>
          </div>
        </div>

        <div class="card" id="lineage-card" style="display:none">
          <div class="card-title"><span>Dependencies &amp; Linked Figures</span></div>
          <div id="lineage-body" style="display:flex;flex-direction:column;gap:7px;font-size:12px"></div>
        </div>

        <div class="card">
          <div class="card-title"><span>Figure Provenance</span></div>
          <table class="kv-table" id="prov-table"></table>
        </div>

        <details class="card">
          <summary style="cursor:pointer;font-weight:700;font-size:11.5px;color:var(--text-muted);text-transform:uppercase;letter-spacing:0.03em">Controls &amp; Shortcuts</summary>
          <div style="margin-top:8px;font-size:11.5px;color:var(--text-muted);display:flex;flex-direction:column;gap:4px">
            <div><span class="kbd">Wheel</span> Zoom at cursor (<span class="kbd">Shift</span> X-only, <span class="kbd">Alt</span> Y-only)</div>
            <div><span class="kbd">Drag</span> Pan, Box Zoom (<span class="kbd">B</span>), or Cross-Panel Brush (<span class="kbd">F</span>)</div>
            <div><span class="kbd">Click</span> Inspect &amp; cross-highlight linked panels/figures</div>
            <div><span class="kbd">Shift+Click</span> Pin point to comparison table</div>
            <div><span class="kbd">Double-Click</span> Reset clicked panel zoom</div>
            <div><span class="kbd">R</span> Reset all · <span class="kbd">/</span> Search · <span class="kbd">Esc</span> Clear</div>
          </div>
        </details>
      </div>
    </aside>
  </main>

  <footer class="statusbar">
    <span id="status-left">Wheel to zoom · Drag to pan · Click any dot to inspect · Double-click to reset</span>
    <span id="status-right">lab-figure-format interactive HTML (offline canvas)</span>
  </footer>
</div>

<div class="tooltip" id="tooltip"></div>
<div class="toast" id="toast"></div>

<script id="figure-scene" type="application/json">__SCENE_JSON__</script>
<script>
(function() {
  "use strict";

  const SCENE = JSON.parse(document.getElementById("figure-scene").textContent);

  // ---- Binary decoding (TypedArray + native raw-deflate) ------------------
  function b64ToBytes(b64) {
    const bin = atob(b64);
    const len = bin.length;
    const bytes = new Uint8Array(len);
    for (let i = 0; i < len; i++) bytes[i] = bin.charCodeAt(i);
    return bytes;
  }

  async function inflateRaw(bytes) {
    if (typeof DecompressionStream === "undefined") {
      throw new Error("Browser lacks DecompressionStream('deflate-raw') for compressed figure payload.");
    }
    const ds = new DecompressionStream("deflate-raw");
    const writer = ds.writable.getWriter();
    writer.write(bytes);
    writer.close();
    const chunks = [];
    const reader = ds.readable.getReader();
    let total = 0;
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      chunks.push(value);
      total += value.byteLength;
    }
    const out = new Uint8Array(total);
    let offset = 0;
    for (const c of chunks) { out.set(c, offset); offset += c.byteLength; }
    return out;
  }

  async function unpackBuffer(spec) {
    if (!spec || !spec.b64) return null;
    let bytes = b64ToBytes(spec.b64);
    if (spec.enc === "deflate-raw") {
      bytes = await inflateRaw(bytes);
    }
    const buf = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
    if (spec.dtype === "f32") return new Float32Array(buf);
    if (spec.dtype === "i32") return new Int32Array(buf);
    if (spec.dtype === "u8") return new Uint8Array(buf);
    if (spec.dtype === "u16") return new Uint16Array(buf);
    if (spec.dtype === "u32") return new Uint32Array(buf);
    return bytes;
  }

  async function unpackMeta(metaSpec) {
    const out = {};
    if (!metaSpec) return out;
    const decoder = new TextDecoder("utf-8");
    for (const [col, spec] of Object.entries(metaSpec)) {
      if (spec.kind === "num" || spec.kind === "int") {
        out[col] = { kind: spec.kind, data: await unpackBuffer(spec) };
      } else if (spec.kind === "cat") {
        out[col] = { kind: "cat", dict: spec.dict, idx: await unpackBuffer(spec) };
      } else if (spec.kind === "str") {
        const bytes = await unpackBuffer(spec);
        out[col] = { kind: "str", data: decoder.decode(bytes).split("\n") };
      }
    }
    return out;
  }

  function getMetaVal(metaObj, col, i) {
    const c = metaObj[col];
    if (!c) return "";
    if (c.kind === "num" || c.kind === "int") {
      const v = c.data[i];
      if (!Number.isFinite(v)) return "";
      return c.kind === "int" ? Math.round(v) : v;
    }
    if (c.kind === "cat") return c.dict[c.idx[i]] ?? "";
    if (c.kind === "str") return c.data[i] ?? "";
    return "";
  }

  function fmtNum(v) {
    if (v === null || v === undefined || v === "") return "";
    if (typeof v === "string") return v;
    if (!Number.isFinite(v)) return "NaN";
    const av = Math.abs(v);
    if (av === 0) return "0";
    if (Number.isInteger(v) && av < 1e11) return av >= 1e5 ? v.toLocaleString() : String(v);
    if (av >= 1e5 || (av > 0 && av < 1e-3)) return v.toExponential(3);
    if (Number.isInteger(v)) return String(v);
    return Number(v.toPrecision(5)).toString();
  }

  // ---- Scale transforms (linear / log / symlog) ---------------------------
  function toScale(v, scale) {
    if (scale === "log") return v > 0 ? Math.log10(v) : NaN;
    if (scale === "symlog") return Math.sign(v) * Math.log10(1 + Math.abs(v));
    return v;
  }
  function fromScale(s, scale) {
    if (scale === "log") return Math.pow(10, s);
    if (scale === "symlog") return Math.sign(s) * (Math.pow(10, Math.abs(s)) - 1);
    return s;
  }

  function supStr(n) {
    const map = { "-": "−", "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹" };
    return String(n).split("").map(c => map[c] || c).join("");
  }

  function niceTicks(d0, d1, count, scale) {
    if (scale === "log") {
      const s0 = Math.min(toScale(d0, "log"), toScale(d1, "log"));
      const s1 = Math.max(toScale(d0, "log"), toScale(d1, "log"));
      if (!Number.isFinite(s0) || !Number.isFinite(s1)) return [];
      const pMin = Math.floor(s0);
      const pMax = Math.ceil(s1);
      const span = Math.max(1, pMax - pMin);
      const step = span <= 6 ? 1 : Math.max(1, Math.ceil(span / Math.max(2, count)));
      const out = [];
      for (let p = pMin; p <= pMax; p += step) {
        const val = Math.pow(10, p);
        if (val >= Math.min(d0, d1) * 0.999 && val <= Math.max(d0, d1) * 1.001) {
          out.push({ val, label: p === 0 ? "1" : (p === 1 ? "10" : "10" + supStr(p)) });
        }
      }
      if (out.length >= 2) return out;
    }
    const lo = Math.min(d0, d1), hi = Math.max(d0, d1);
    const span = hi - lo;
    if (!(span > 0) || !Number.isFinite(span)) return [{ val: lo, label: fmtNum(lo) }];
    const rawStep = span / Math.max(2, count);
    const mag = Math.pow(10, Math.floor(Math.log10(rawStep)));
    const norm = rawStep / mag;
    let nice = 1;
    if (norm < 1.5) nice = 1;
    else if (norm < 3) nice = 2;
    else if (norm < 7) nice = 5;
    else nice = 10;
    const step = nice * mag;
    const start = Math.ceil(lo / step) * step;
    const ticks = [];
    for (let v = start; v <= hi + step * 1e-6; v += step) {
      const clean = Math.abs(v) < step * 1e-9 ? 0 : v;
      ticks.push({ val: clean, label: fmtNum(clean) });
      if (ticks.length > 30) break;
    }
    return ticks;
  }

  // ---- O(1) Flat CSR Uniform Spatial Grid (Zero JS object bloat) ----------
  const GRID_N = 64;
  function buildSpatialGrid(panel) {
    // Index all scatter & line vertices in panel's initial transformed domain
    const x0 = toScale(panel.origXlim[0], panel.xscale);
    const x1 = toScale(panel.origXlim[1], panel.xscale);
    const y0 = toScale(panel.origYlim[0], panel.yscale);
    const y1 = toScale(panel.origYlim[1], panel.yscale);
    const xmin = Math.min(x0, x1), xmax = Math.max(x0, x1);
    const ymin = Math.min(y0, y1), ymax = Math.max(y0, y1);
    const dx = (xmax - xmin) || 1;
    const dy = (ymax - ymin) || 1;

    const indexedLayers = [];
    let total = 0;
    for (let li = 0; li < panel.layers.length; li++) {
      const l = panel.layers[li];
      if (l.type === "scatter" || l.type === "line") {
        indexedLayers.push(li);
        total += l.n;
      }
    }
    if (total === 0) return null;

    const nCells = GRID_N * GRID_N;
    const counts = new Int32Array(nCells);
    for (const li of indexedLayers) {
      const l = panel.layers[li];
      const xs = l.sx, ys = l.sy;
      for (let i = 0; i < l.n; i++) {
        const cx = Math.max(0, Math.min(GRID_N - 1, Math.floor(((xs[i] - xmin) / dx) * GRID_N)));
        const cy = Math.max(0, Math.min(GRID_N - 1, Math.floor(((ys[i] - ymin) / dy) * GRID_N)));
        counts[cy * GRID_N + cx]++;
      }
    }
    const starts = new Int32Array(nCells + 1);
    for (let c = 0; c < nCells; c++) starts[c + 1] = starts[c] + counts[c];
    const cursor = starts.slice(0, nCells);
    const ptIdx = new Int32Array(total);
    const ptLayer = new Uint16Array(total);

    for (const li of indexedLayers) {
      const l = panel.layers[li];
      const xs = l.sx, ys = l.sy;
      for (let i = 0; i < l.n; i++) {
        const cx = Math.max(0, Math.min(GRID_N - 1, Math.floor(((xs[i] - xmin) / dx) * GRID_N)));
        const cy = Math.max(0, Math.min(GRID_N - 1, Math.floor(((ys[i] - ymin) / dy) * GRID_N)));
        const pos = cursor[cy * GRID_N + cx]++;
        ptIdx[pos] = i;
        ptLayer[pos] = li;
      }
    }
    return { xmin, xmax, ymin, ymax, dx, dy, starts, ptIdx, ptLayer };
  }

  // ---- Application State --------------------------------------------------
  const state = {
    panels: [],
    colorbars: SCENE.colorbars || [],
    activePanelIdx: 0,
    maximizedPanelIdx: null,
    scale: 1, stageW: 0, stageH: 0, drawingMemo: null,
    mode: "pan", // "pan" | "box" | "brush"
    theme: "light",
    hiddenSeries: new Set(),
    searchQuery: "",
    searchMatches: [], // [{panelIdx, layerIdx, pointIdx}]
    selected: null,    // {panelIdx, kind, layerIdx, pointIdx, row, col, val, x, y, color, label, fields}
    hovered: null,
    pins: [],
    linkIndex: new Map(), // normalized token -> [{panelIdx, kind, layerIdx, idx, axis}]
    linkedTokens: [],
    linkedSource: "",
    linkedMatches: [], // [{panelIdx, kind, layerIdx, idx, axis}]
    markPanel: null,   // panel index a host page asked to single out, or null
    brushedPoints: [], // [{panelIdx, layerIdx, pointIdx}]
    brushBoxData: null, // {panelIdx, x0, x1, y0, y1}
    interacting: false,
    settleTimer: null,
    drag: null,
    boxRect: null,
    canvasW: 800,
    canvasH: 500,
    dpr: 1,
  };

  // DOM refs
  const canvas = document.getElementById("plot-canvas");
  const ctx = canvas.getContext("2d");
  const stageEl = document.getElementById("canvas-stage");
  const overlaysEl = document.getElementById("panel-overlays");
  const legendBar = document.getElementById("legend-bar");
  const tooltipEl = document.getElementById("tooltip");
  const toastEl = document.getElementById("toast");
  const inspectorEl = document.getElementById("inspector");
  const selContentEl = document.getElementById("sel-content");
  const selCoordsBadge = document.getElementById("sel-coords-badge");
  const panelTagEl = document.getElementById("inspector-panel-tag");
  const searchBox = document.getElementById("search-box");
  const searchCountEl = document.getElementById("search-count");
  const focusMatchesBtn = document.getElementById("btn-focus-matches");
  const statPointsEl = document.getElementById("stat-points");
  const statZoomEl = document.getElementById("stat-zoom");
  const statRenderEl = document.getElementById("stat-render");

  const isEmbedded = (window.parent && window.parent !== window);
  if (isEmbedded) document.body.classList.add("embedded");
  const startCollapsed = isEmbedded || window.innerWidth < 980;
  if (startCollapsed) {
    inspectorEl.classList.add("collapsed");
  }
  const sidebarBtnInit = document.getElementById("btn-sidebar");
  if (sidebarBtnInit && startCollapsed) {
    sidebarBtnInit.setAttribute("aria-expanded", "false");
    sidebarBtnInit.title = "Show inspector";
  }
  let toastTimer = null;
  function showToast(msg) {
    toastEl.textContent = msg;
    toastEl.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("show"), 1800);
  }

  function themeColor(varName) {
    return getComputedStyle(document.documentElement).getPropertyValue(varName).trim();
  }

  // ---- Decode Scene Async -------------------------------------------------
  async function initScene() {
    for (const p of SCENE.panels) {
      const panel = {
        ...p,
        origXlim: [...p.xlim],
        origYlim: [...p.ylim],
        xlim: [...p.xlim],
        ylim: [...p.ylim],
        rect: { x: 0, y: 0, w: 100, h: 100 },
        layers: [],
        grid: null,
      };
      for (const l of p.layers) {
        if (l.type === "scatter" || l.type === "line") {
          const x = await unpackBuffer(l.x);
          const y = await unpackBuffer(l.y);
          const sx = new Float32Array(x.length);
          const sy = new Float32Array(y.length);
          for (let i = 0; i < x.length; i++) {
            sx[i] = toScale(x[i], panel.xscale);
            sy[i] = toScale(y[i], panel.yscale);
          }
          const layer = { ...l, x, y, sx, sy, meta: await unpackMeta(l.meta) };
          if (l.type === "scatter") {
            if (l.color.mode === "palette") {
              layer.colorIdx = await unpackBuffer(l.color.idx);
            }
            if (l.radius.mode === "array") {
              layer.radii = await unpackBuffer(l.radius.r);
            }
          }
          panel.layers.push(layer);
        } else if (l.type === "heatmap") {
          const values = await unpackBuffer(l.values);
          // Pre-render offscreen pixel bitmap for ultra-fast zoom/pan
          const off = document.createElement("canvas");
          off.width = l.cols;
          off.height = l.rows;
          const octx = off.getContext("2d");
          const img = octx.createImageData(l.cols, l.rows);
          const span = (l.vmax - l.vmin) || 1;
          const lutRgb = l.lut.map(h => [
            parseInt(h.slice(1, 3), 16),
            parseInt(h.slice(3, 5), 16),
            parseInt(h.slice(5, 7), 16),
          ]);
          const aByte = Math.round((l.alpha ?? 1) * 255);
          for (let r = 0; r < l.rows; r++) {
            for (let c = 0; c < l.cols; c++) {
              const v = values[r * l.cols + c];
              const pOff = (r * l.cols + c) * 4;
              if (!Number.isFinite(v)) {
                img.data[pOff + 3] = 0;
              } else {
                const t = Math.max(0, Math.min(1, (v - l.vmin) / span));
                const rgb = lutRgb[Math.min(lutRgb.length - 1, Math.round(t * (lutRgb.length - 1)))];
                img.data[pOff] = rgb[0];
                img.data[pOff + 1] = rgb[1];
                img.data[pOff + 2] = rgb[2];
                img.data[pOff + 3] = aByte;
              }
            }
          }
          octx.putImageData(img, 0, 0);
          panel.layers.push({ ...l, values, offscreen: off });
        } else {
          panel.layers.push(l);
        }
      }
      recoverCutTicks(panel);
      panel.grid = buildSpatialGrid(panel);
      state.panels.push(panel);
    }

    buildLinkIndex();
    buildLegend();
    buildProvenance();
    buildLineage();
    if (typeof wireIgvEvents === "function") wireIgvEvents();
    if (typeof initIgvBridge === "function") await initIgvBridge();
    resizeCanvas();
    statPointsEl.textContent = `${SCENE.total_points.toLocaleString()} pts`;
    statRenderEl.textContent = SCENE.total_points > SCENE.lod_threshold ? "LOD 60fps Canvas" : "Full Canvas";
    applyUrlHash();
    state.ready = true;
    requestRender();
  }

  // Older figures stored axis category names cut with "…". When the same panel's
  // own data holds exactly one full name starting with the stored part, use it.
  function recoverCutTicks(panel) {
    const pool = new Set();
    for (const l of panel.layers) {
      if (l.bars) for (const b of l.bars) for (const v of Object.values(b.meta || {})) if (typeof v === "string") pool.add(v);
      if (l.meta && (l.type === "scatter" || l.type === "line")) {
        for (const c of Object.values(l.meta)) {
          if (c.kind === "cat") c.dict.forEach(v => pool.add(String(v)));
          else if (c.kind === "str" && c.data.length <= 5000) c.data.forEach(v => pool.add(String(v)));
        }
      }
    }
    for (const axis of ["xticks", "yticks"]) {
      const spec = panel[axis];
      if (!spec || !Array.isArray(spec.labels)) continue;
      const labels = spec.labels.map(lb => {
        const text = String(lb ?? "");
        if (!/…$/.test(text)) return text;
        const stem = text.slice(0, -1);
        const full = [...pool].filter(v => v.length > stem.length && v.startsWith(stem));
        return full.length === 1 ? full[0] : text;
      });
      panel[axis] = { ...spec, labels };
    }
  }

  // ---- Cross-Panel & Cross-Figure Entity Link Index -----------------------
  function normTokens(raw) {
    const s = String(raw ?? "").trim().toLowerCase();
    if (!s || s.length < 2) return [];
    const out = [s];
    // Also extract clean prefix before space/parenthesis/underscore-loc suffix (e.g. "B2_Mm1a (chr7:...)" -> "b2_mm1a")
    const lead = s.split(/[\s(]/)[0];
    if (lead && lead.length >= 2 && lead !== s) out.push(lead);
    const noLoc = lead.replace(/_loc\d+$/, "");
    if (noLoc && noLoc.length >= 2 && !out.includes(noLoc)) out.push(noLoc);
    return out;
  }

  function addLinkEntry(tok, entry) {
    let arr = state.linkIndex.get(tok);
    if (!arr) { arr = []; state.linkIndex.set(tok, arr); }
    arr.push(entry);
  }

  function buildLinkIndex() {
    state.linkIndex.clear();
    const globalKeys = new Set((SCENE.link_keys || []).map(k => k.toLowerCase()));
    state.panels.forEach((p, pIdx) => {
      // Index heatmap row & column tick labels
      p.layers.forEach((l, li) => {
        if (l.type === "heatmap") {
          if (p.yticks) {
            p.yticks.labels.forEach((lbl, rIdx) => {
              for (const tok of normTokens(lbl)) addLinkEntry(tok, { panelIdx: pIdx, kind: "heatmap_row", layerIdx: li, idx: rIdx });
            });
          }
          if (p.xticks) {
            p.xticks.labels.forEach((lbl, cIdx) => {
              for (const tok of normTokens(lbl)) addLinkEntry(tok, { panelIdx: pIdx, kind: "heatmap_col", layerIdx: li, idx: cIdx });
            });
          }
        } else if (l.type === "bar") {
          l.bars.forEach((b, bi) => {
            const vals = [];
            if (p.xticks && p.xticks.labels[bi]) vals.push(p.xticks.labels[bi]);
            if (p.yticks && p.yticks.labels[bi]) vals.push(p.yticks.labels[bi]);
            for (const v of Object.values(b.meta || {})) {
              if (typeof v === "string") vals.push(v);
            }
            const seenT = new Set();
            for (const v of vals) {
              for (const tok of normTokens(v)) {
                if (!seenT.has(tok)) {
                  seenT.add(tok);
                  addLinkEntry(tok, { panelIdx: pIdx, kind: "bar", layerIdx: li, idx: bi });
                }
              }
            }
          });
        } else if ((l.type === "scatter" || l.type === "line") && l.meta) {
          const explicitKeys = new Set([...globalKeys, ...(l.link_keys || []).map(k => k.toLowerCase())]);
          for (const [col, spec] of Object.entries(l.meta)) {
            const isExplicit = explicitKeys.has(col.toLowerCase());
            const isLabel = l.label_col && col === l.label_col;
            if (spec.kind === "cat") {
              // Index every categorical dictionary value (O(N), compact)
              const d = spec.dict;
              const idxArr = spec.idx;
              for (let i = 0; i < l.n; i++) {
                const raw = d[idxArr[i]];
                for (const tok of normTokens(raw)) {
                  addLinkEntry(tok, { panelIdx: pIdx, kind: l.type, layerIdx: li, idx: i });
                }
              }
            } else if (spec.kind === "str" && (isExplicit || isLabel || l.n <= 25000)) {
              const sArr = spec.data;
              for (let i = 0; i < l.n; i++) {
                const raw = sArr[i];
                if (!raw) continue;
                for (const tok of normTokens(raw)) {
                  addLinkEntry(tok, { panelIdx: pIdx, kind: l.type, layerIdx: li, idx: i });
                }
              }
            }
          }
        }
      });
    });
  }

  function extractTokensFromDatum(hit) {
    if (!hit) return [];
    const p = state.panels[hit.panelIdx];
    const l = p?.layers[hit.layerIdx];
    const explicitKeys = new Set([...(SCENE.link_keys || []), ...(l?.link_keys || [])]);
    const toks = new Set();
    const skipStatus = new Set(["up", "down", "ns", "yes", "no", "na", "true", "false"]);

    const addVal = (v, allowGeneric = false) => {
      if (v === null || v === undefined || typeof v === "number") return;
      for (const t of normTokens(v)) {
        if (!allowGeneric && skipStatus.has(t)) continue;
        toks.add(t);
      }
    };

    if (explicitKeys.size > 0 && hit.fields) {
      for (const k of explicitKeys) {
        if (hit.fields[k] !== undefined) addVal(hit.fields[k], true);
      }
    }
    if (hit.kind === "heatmap") {
      addVal(hit.fields?.row);
      addVal(hit.fields?.column);
    } else {
      addVal(hit.label);
      for (const [k, v] of Object.entries(hit.fields || {})) {
        if (typeof v === "string") addVal(v);
      }
    }
    return Array.from(toks);
  }

  function applyLinkedTokens(tokens, sourceLabel = "", broadcast = true) {
    const clean = [];
    for (const raw of (tokens || [])) {
      for (const t of normTokens(raw)) if (!clean.includes(t)) clean.push(t);
    }
    state.linkedTokens = clean;
    state.markPanel = null;
    state.linkedSource = sourceLabel;
    const seen = new Set();
    const matches = [];
    for (const tok of clean) {
      const hits = state.linkIndex.get(tok);
      if (!hits) continue;
      for (const h of hits) {
        const key = `${h.panelIdx}:${h.kind}:${h.layerIdx}:${h.idx}`;
        if (!seen.has(key)) { seen.add(key); matches.push(h); }
      }
    }
    state.linkedMatches = matches;
    renderLinkedCard();
    buildLineage(); // refresh dynamic deep-links with current selected token
    if (broadcast && window.parent && window.parent !== window) {
      try {
        window.parent.postMessage({
          type: "lab-figure-select",
          stem: SCENE.stem,
          label: state.selected?.label || clean[0] || "",
          tokens: clean.slice(0, 12),
        }, "*");
      } catch (_) {}
    }
  }

  // Mark every item whose label contains one of `names` as a whole word,
  // ignoring case: "GENEA" marks "Cohort1 treated GENEA" but "IFNG" does not
  // mark "IFNGR1", and "B2" does not mark "B2_Mm1a". Unlike
  // applyLinkedTokens, a name does not also select by a label's first word.
  // An empty list clears the marks. Returns the number of items marked.
  // The ring that marks a named item must stand out from every series colour
  // of the figure, in both themes: take the candidate furthest from all of them.
  const RING_CANDIDATES = {
    light: ["#c026d3", "#111111", "#6d28d9", "#0e7490", "#be123c", "#15803d"],
    dark: ["#f0abfc", "#ffffff", "#67e8f9", "#fde047", "#bef264", "#fda4af"],
  };
  const ringCache = {};
  function ringStyle() {
    const theme = state.theme === "dark" ? "dark" : "light";
    if (ringCache[theme]) return ringCache[theme];
    const rgb = (h) => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
    const used = [];
    for (const p of state.panels) for (const h of panelDataColours(p, true)) used.push(rgb(h));
    let best = null;
    for (const c of RING_CANDIDATES[theme]) {
      const v = rgb(c);
      let d = Infinity;
      for (const u of used) d = Math.min(d, Math.hypot(v[0] - u[0], v[1] - u[1], v[2] - u[2]));
      if (!best || d > best.d) best = { color: c, d };
    }
    // a thin casing in the page's own background tone keeps the ring readable on any fill
    ringCache[theme] = { color: best.color, casing: theme === "dark" ? "#0b1220" : "#ffffff", distance: Math.round(best.d) };
    return ringCache[theme];
  }
  function strokeMark(draw, strong, lw, dense = false) {
    const ring = ringStyle();
    if (strong && dense) {   // hundreds of rings in one panel: no casing, slightly see-through
      ctx.globalAlpha = 0.55; ctx.strokeStyle = ring.color; ctx.lineWidth = lw; draw();
    } else if (strong) {
      ctx.globalAlpha = 0.95; ctx.strokeStyle = ring.casing; ctx.lineWidth = lw + 2.4; draw();
      ctx.globalAlpha = 1.0; ctx.strokeStyle = ring.color; ctx.lineWidth = lw; draw();
    } else {
      ctx.globalAlpha = 0.5; ctx.strokeStyle = ring.color; ctx.lineWidth = Math.max(1, lw * 0.5); draw();
    }
  }
  function resolvePanel(which) {
    if (which === null || which === undefined || which === "") return null;
    if (typeof which === "number") return state.panels[which] ? which : null;
    const want = String(which).trim().toLowerCase().replace(/^panel\s+/, "");
    const i = state.panels.findIndex(p => String(p.letter || "").toLowerCase() === want);
    return i >= 0 ? i : null;
  }
  function hasWord(text, w) {
    const isWordChar = (c) => c !== undefined && /[\p{L}\p{N}_]/u.test(c);
    const t = String(text || "").toLowerCase();
    for (let from = 0; ;) {
      const i = t.indexOf(w, from);
      if (i < 0) return false;
      if (!isWordChar(t[i - 1]) && !isWordChar(t[i + w.length])) return true;
      from = i + 1;
    }
  }
  // How the chosen panel is marked: "items" (rings on its own items), "title"
  // (the name stands only in its title or axis labels, so the panel is framed),
  // or "none" (the name is nowhere in that panel).
  function chosenPanelMark() {
    const i = state.markPanel;
    if (i === null) return "";
    if (state.linkedMatches.some(m => m.panelIdx === i)) return "items";
    const p = state.panels[i];
    return state.linkedTokens.some(w => [p.title, p.xlabel, p.ylabel].some(t => hasWord(t, w))) ? "title" : "none";
  }
  // The chosen panel gets a frame in the ring colour, so it is the one that stands out.
  function drawMarkFrame() {
    const how = chosenPanelMark();
    if (how !== "items" && how !== "title") return;
    const r = state.panels[state.markPanel].rect;
    if (!r) return;
    ctx.save();
    strokeMark(() => ctx.strokeRect(r.x - 4, r.y - 4, r.w + 8, r.h + 8), true, 2.2);
    ctx.restore();
  }
  // What is ringed now: asked panel, panels that hold a ringed item, ring colour.
  function markSummary() {
    const per = new Map();
    for (const m of state.linkedMatches) per.set(m.panelIdx, (per.get(m.panelIdx) || 0) + 1);
    const idxs = [...per.keys()].sort((a, b) => a - b);
    const chosen = state.markPanel;
    return {
      matches: state.linkedMatches.length,
      panels: idxs.map(i => String(state.panels[i].letter)),
      counts: Object.fromEntries(idxs.map(i => [String(state.panels[i].letter), per.get(i)])),
      panel: chosen === null ? "" : String(state.panels[chosen].letter),
      inPanel: chosen === null ? null : (per.get(chosen) || 0),
      panelMarked: chosenPanelMark(),
      ring: ringStyle().color,
    };
  }

  function markByName(names, sourceLabel = "", panel = null) {
    const wanted = (Array.isArray(names) ? names : [names])
      .map(v => String(v ?? "").trim().toLowerCase())
      .filter(v => v.length >= 2);
    const isWordChar = (c) => c !== undefined && /[\p{L}\p{N}_]/u.test(c);
    const seen = new Set();
    const matches = [];
    for (const [key, hits] of state.linkIndex.entries()) {
      let found = false;
      for (const w of wanted) {
        let from = 0;
        while (!found) {
          const i = key.indexOf(w, from);
          if (i < 0) break;
          if (!isWordChar(key[i - 1]) && !isWordChar(key[i + w.length])) found = true;
          from = i + 1;
        }
        if (found) break;
      }
      if (!found) continue;
      for (const h of hits) {
        const id = `${h.panelIdx}:${h.kind}:${h.layerIdx}:${h.idx}`;
        if (!seen.has(id)) { seen.add(id); matches.push(h); }
      }
    }
    state.linkedTokens = wanted;
    state.linkedSource = wanted.length ? sourceLabel : "";
    state.linkedMatches = matches;
    // the panel the reader chose is the one marked clearly; others get a fainter mark
    state.markPanel = wanted.length ? resolvePanel(panel) : null;
    renderLinkedCard();
    buildLineage();
    return matches.length;
  }

  function renderLinkedCard() {
    const card = document.getElementById("linked-card");
    const body = document.getElementById("linked-body");
    const titleEl = document.getElementById("linked-title");
    const actionsEl = document.getElementById("linked-actions");
    if (state.linkedMatches.length === 0) {
      card.style.display = "none";
      return;
    }
    const perPanel = new Map();
    for (const m of state.linkedMatches) {
      perPanel.set(m.panelIdx, (perPanel.get(m.panelIdx) || 0) + 1);
    }
    // Only show card if it links across >1 panel, or synced from an external figure, or >1 match
    if (perPanel.size <= 1 && !state.linkedSource && state.linkedMatches.length <= 1) {
      card.style.display = "none";
      return;
    }
    card.style.display = "block";
    titleEl.textContent = state.linkedSource ? `Synced from ${state.linkedSource}` : "Linked Across Panels";
    const lines = [];
    for (const [pIdx, cnt] of perPanel.entries()) {
      const p = state.panels[pIdx];
      lines.push(`<div><b>Panel ${escapeHtml(p.letter)}</b> (${escapeHtml(p.title || "Panel")}): <span style="font-family:var(--mono)">${cnt.toLocaleString()}</span> match${cnt === 1 ? "" : "es"}</div>`);
    }
    const tokPreview = state.linkedTokens.slice(0, 4).map(t => `<span class="pill">${escapeHtml(t)}</span>`).join(" ");
    body.innerHTML = `<div style="margin-bottom:6px;display:flex;flex-wrap:wrap;gap:4px">${tokPreview}</div>${lines.join("")}`;
    actionsEl.innerHTML = `<button class="btn" id="btn-focus-linked" style="font-size:11px">Focus Linked</button>`;
    document.getElementById("btn-focus-linked").addEventListener("click", focusLinkedMatches);
  }

  function focusLinkedMatches() {
    const byPanel = new Map();
    for (const m of state.linkedMatches) {
      if (m.kind === "scatter" || m.kind === "line") {
        if (!byPanel.has(m.panelIdx)) byPanel.set(m.panelIdx, []);
        byPanel.get(m.panelIdx).push(m);
      }
    }
    for (const [pIdx, arr] of byPanel.entries()) {
      const p = state.panels[pIdx];
      let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
      for (const m of arr) {
        const l = p.layers[m.layerIdx];
        minX = Math.min(minX, l.sx[m.idx]); maxX = Math.max(maxX, l.sx[m.idx]);
        minY = Math.min(minY, l.sy[m.idx]); maxY = Math.max(maxY, l.sy[m.idx]);
      }
      const origDx = Math.abs(toScale(p.origXlim[1], p.xscale) - toScale(p.origXlim[0], p.xscale)) || 1;
      const origDy = Math.abs(toScale(p.origYlim[1], p.yscale) - toScale(p.origYlim[0], p.yscale)) || 1;
      const padX = Math.max((maxX - minX) * 0.2, origDx * 0.06);
      const padY = Math.max((maxY - minY) * 0.2, origDy * 0.06);
      applyXlim(p, [fromScale(minX - padX, p.xscale), fromScale(maxX + padX, p.xscale)]);
      applyYlim(p, [fromScale(minY - padY, p.yscale), fromScale(maxY + padY, p.yscale)]);
    }
    requestRender();
  }

  function buildLineage() {
    const card = document.getElementById("lineage-card");
    const body = document.getElementById("lineage-body");
    const lin = SCENE.lineage || {};
    const hasAny = (lin.upstream?.length || lin.script || lin.linked_figures?.length || lin.downstream?.length);
    if (!hasAny) { card.style.display = "none"; return; }
    card.style.display = "block";
    const parts = [];
    const activeTok = state.selected?.label || state.linkedTokens[0] || "";
    const hashSuffix = activeTok ? `#select=${encodeURIComponent(activeTok)}&focus=1` : "";

    const shortPath = p => {
      const s = String(p || "");
      const parts = s.split(/[\\/]/);
      return parts.length > 2 ? parts.slice(-2).join("/") : s;
    };
    if (lin.upstream?.length) {
      parts.push(`<div><div style="font-size:11px;font-weight:700;color:var(--text-faint);margin-bottom:3px">Upstream inputs</div>${lin.upstream.map(u => `<div style="font-family:var(--mono);font-size:11px;word-break:break-all" title="${escapeHtml(u)}">← ${escapeHtml(shortPath(u))}</div>`).join("")}</div>`);
    }
    if (lin.script) {
      const sha = lin.git_commit ? ` <span class="pill">${escapeHtml(lin.git_commit)}</span>` : "";
      parts.push(`<div><div style="font-size:11px;font-weight:700;color:var(--text-faint);margin-bottom:3px">Producer</div><div style="font-family:var(--mono);font-size:11px;word-break:break-all" title="${escapeHtml(lin.script)}">${escapeHtml(shortPath(lin.script))}${sha}</div></div>`);
    }
    if (lin.linked_figures?.length) {
      const linksHtml = lin.linked_figures.map(lf => {
        const href = `${lf.path}${hashSuffix}`;
        return `<a href="${escapeHtml(href)}" target="_blank" rel="noopener" style="display:flex;align-items:center;justify-content:space-between;padding:4px 7px;border:1px solid var(--border);border-radius:5px;background:var(--surface);color:var(--accent);text-decoration:none;font-size:11.5px;margin-top:4px"><span>↗ ${escapeHtml(lf.title)}</span><span class="pill">${escapeHtml(lf.relation)}</span></a>`;
      }).join("");
      parts.push(`<div><div style="font-size:11px;font-weight:700;color:var(--text-faint)">Linked figures${activeTok ? ` (carries "${escapeHtml(activeTok)}")` : ""}</div>${linksHtml}</div>`);
    }
    if (lin.downstream?.length) {
      parts.push(`<div><div style="font-size:11px;font-weight:700;color:var(--text-faint);margin-bottom:3px">Downstream plates</div>${lin.downstream.map(d => `<div style="font-family:var(--mono);font-size:11px;word-break:break-all">→ ${escapeHtml(d)}</div>`).join("")}</div>`);
    }
    body.innerHTML = parts.join("");
  }

  // ---- Deep-Link URL Hash (#search=...&select=...&focus=1&panel=B&theme=dark)
  function applyUrlHash() {
    const raw = (window.location.hash || "").replace(/^#/, "");
    if (!raw) return;
    const params = new URLSearchParams(raw);
    const theme = params.get("theme");
    if (theme === "dark" || theme === "light") {
      state.theme = theme;
      document.documentElement.setAttribute("data-theme", theme);
    }
    const panelParam = params.get("panel");
    if (panelParam) {
      const idx = state.panels.findIndex(p => p.letter.toLowerCase() === panelParam.toLowerCase());
      if (idx >= 0) {
        state.activePanelIdx = idx;
        state.maximizedPanelIdx = idx;
        relayout();
      }
    }
    const selParam = params.get("select");
    const searchParam = params.get("search");
    const wantFocus = params.get("focus") === "1" || params.get("focus") === "true";
    if (selParam) {
      applyLinkedTokens([selParam], "deep-link", false);
      searchBox.value = selParam;
      runSearch(selParam);
      if (wantFocus) { focusLinkedMatches(); focusSearchMatches(); }
    } else if (searchParam) {
      searchBox.value = searchParam;
      runSearch(searchParam);
      if (wantFocus) focusSearchMatches();
    }
  }
  window.addEventListener("hashchange", () => { applyUrlHash(); requestRender(); });

  // ---- Cross-Figure Live Sync via postMessage -----------------------------
  window.addEventListener("message", (ev) => {
    const msg = ev.data;
    if (!msg || typeof msg !== "object") return;
    if (msg.type === "lab-figure-sync") {
      if (msg.sourceStem === SCENE.stem) return;
      if (Array.isArray(msg.tokens) && msg.tokens.length > 0) {
        applyLinkedTokens(msg.tokens, msg.sourceStem || "linked figure", false);
      } else {
        state.linkedTokens = [];
        state.markPanel = null;
        state.linkedMatches = [];
        state.linkedSource = "";
        renderLinkedCard();
      }
      requestRender();
    } else if (msg.type === "lab-figure-mark") {
      // A host page (for example a manuscript whose text names a gene) asks
      // this figure to mark every item whose label contains that name.
      // "panel" (a letter) names the panel the reader chose. The answer says
      // what was ringed: total, panels holding a ring, and the count in the chosen panel.
      markByName(msg.names !== undefined ? msg.names : msg.name, msg.source || "host page", msg.panel);
      requestRender();
      try {
        if (ev.source) ev.source.postMessage({ type: "lab-figure-marked", stem: SCENE.stem, ...markSummary() }, "*");
      } catch (_) {}
    } else if (msg.type === "lab-figure-theme" && (msg.theme === "light" || msg.theme === "dark")) {
      state.theme = msg.theme;
      document.documentElement.setAttribute("data-theme", msg.theme);
      requestRender();
    }
  });

  // ---- Legend & Provenance UI --------------------------------------------
  function buildLegend() {
    legendBar.innerHTML = "";
    // The legend is drawn on the figure itself (and is clickable there), so the
    // separate row of chips is only kept for scenes that switch the fixes off.
    if (FIX) { legendBar.classList.add("empty"); return; }
    const seen = new Map();
    for (const p of state.panels) {
      for (const l of p.layers) {
        if (!l.label || l.type === "heatmap" || l.has_label === false) continue;
        const key = l.label;
        if (!seen.has(key)) {
          const swatch = l.swatch || l.color?.hex || l.color || l.fill || "#0072b2";
          seen.set(key, swatch);
        }
      }
    }
    if (seen.size <= 1) {
      legendBar.classList.add("empty");
      return;
    }
    legendBar.classList.remove("empty");
    for (const [label, color] of seen.entries()) {
      const chip = document.createElement("button");
      chip.className = "legend-chip";
      chip.type = "button";
      chip.innerHTML = `<span class="legend-dot" style="background:${color}"></span><span>${escapeHtml(label)}</span>`;
      chip.title = "Click to toggle series visibility";
      chip.addEventListener("click", () => {
        if (state.hiddenSeries.has(label)) {
          state.hiddenSeries.delete(label);
          chip.classList.remove("hidden");
        } else {
          state.hiddenSeries.add(label);
          chip.classList.add("hidden");
        }
        requestRender();
      });
      legendBar.appendChild(chip);
    }
  }

  function buildProvenance() {
    const tbl = document.getElementById("prov-table");
    const rows = [
      ["Figure stem", SCENE.stem],
      ["Panels", String(SCENE.panels.length)],
      ["Data elements", SCENE.total_points.toLocaleString()],
      ["Authored size", `${SCENE.figsize_in[0]} × ${SCENE.figsize_in[1]} in`],
      ["Generated", SCENE.created_utc],
    ];
    if (SCENE.dropped_nonfinite > 0) {
      rows.push(["Non-finite skipped", SCENE.dropped_nonfinite.toLocaleString()]);
    }
    if (SCENE.notes) rows.push(["Notes", SCENE.notes]);
    for (const [k, v] of Object.entries(SCENE.metadata || {})) {
      rows.push([k, String(v)]);
    }
    tbl.innerHTML = rows.map(([k, v]) => `<tr><th>${escapeHtml(k)}</th><td>${escapeHtml(v)}</td></tr>`).join("");
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[ch]));
  }

  // ---- Layout & Coordinate Mapping (Aspect-Preserving, Zero Squish) -------
  function computePanelRects() {
    const W = state.canvasW, H = state.canvasH;
    // Dynamically widen left gutter when leftmost panel(s) carry discrete text y-tick labels
    let maxLeftLblChars = 0;
    const targetPanels = state.maximizedPanelIdx !== null
      ? [state.panels[state.maximizedPanelIdx]]
      : state.panels;
    let minBboxX = 1;
    for (const p of targetPanels) minBboxX = Math.min(minBboxX, p.bbox[0]);
    for (const p of targetPanels) {
      if (state.maximizedPanelIdx === null && p.bbox[0] > minBboxX + 0.03) continue;
      if (p.yticks && Array.isArray(p.yticks.labels)) {
        for (const lb of p.yticks.labels) {
          if (lb) maxLeftLblChars = Math.max(maxLeftLblChars, String(lb).length);
        }
      }
    }
    const padL = maxLeftLblChars > 6
      ? Math.max(66, Math.min(210, Math.round(maxLeftLblChars * 6.4 + 28)))
      : 62;
    const padR = 26, padT = 34, padB = 46;
    overlaysEl.innerHTML = "";

    if (state.maximizedPanelIdx !== null) {
      const p = state.panels[state.maximizedPanelIdx];
      p.rect = { x: padL, y: padT, w: Math.max(80, W - padL - padR), h: Math.max(80, H - padT - padB) };
      fitLayout();
      addPanelOverlayButton(p, state.maximizedPanelIdx, true);
      return;
    }

    // Preserve authored figure aspect ratio cleanly so panels never squish on tall/narrow/wide screens
    const authW = Math.max(1.5, Number(SCENE.figsize_in?.[0] || 7.2));
    const authH = Math.max(1.5, Number(SCENE.figsize_in?.[1] || 4.8));
    const authAspect = authW / authH;
    const availW = Math.max(160, W - 24);
    const availH = Math.max(140, H - 20);
    // Keep panels faithful to authored proportions (within ±12% before letterboxing) so wide figures never squish tall
    const stageAspect = availW / availH;
    const targetAspect = Math.max(authAspect * 0.90, Math.min(authAspect * 1.15, stageAspect));
    let boxW = availW, boxH = availW / targetAspect;
    if (boxH > availH) { boxH = availH; boxW = availH * targetAspect; }
    const ox = Math.round((W - boxW) / 2);
    const oy = Math.round((H - boxH) / 2);

    if (state.panels.length === 1) {
      const p = state.panels[0];
      const extraR = state.colorbars.length ? 76 : padR;
      const pw = Math.max(80, Math.round(boxW - padL - extraR));
      const ph = Math.max(80, Math.round(boxH - padT - padB));
      p.rect = { x: ox + padL, y: oy + padT, w: pw, h: ph };
      fitLayout();
      if (state.colorbars.length) {
        state.colorbars[0].rect = { x: p.rect.x + p.rect.w + 14, y: p.rect.y, w: 14, h: p.rect.h };
      }
      return;
    }

    // Compute bounding hull of all panels + colorbars inside the aspect-fitted box
    let minX = 1, maxX = 0, minY = 1, maxY = 0;
    for (const p of state.panels) {
      minX = Math.min(minX, p.bbox[0]);
      maxX = Math.max(maxX, p.bbox[0] + p.bbox[2]);
      minY = Math.min(minY, p.bbox[1]);
      maxY = Math.max(maxY, p.bbox[1] + p.bbox[3]);
    }
    for (const cb of state.colorbars) {
      minX = Math.min(minX, cb.bbox[0]);
      maxX = Math.max(maxX, cb.bbox[0] + cb.bbox[2]);
      minY = Math.min(minY, cb.bbox[1]);
      maxY = Math.max(maxY, cb.bbox[1] + cb.bbox[3]);
    }
    const spanX = Math.max(0.1, maxX - minX);
    const spanY = Math.max(0.1, maxY - minY);
    const innerX = ox + padL;
    const innerY = oy + padT;
    const innerW = Math.max(120, boxW - padL - (state.colorbars.length ? 68 : 22));
    const innerH = Math.max(120, boxH - padT - padB);

    state.panels.forEach((p, idx) => {
      const nx = (p.bbox[0] - minX) / spanX;
      const ny = 1 - ((p.bbox[1] + p.bbox[3] - minY) / spanY);
      const nw = p.bbox[2] / spanX;
      const nh = p.bbox[3] / spanY;
      p.rect = {
        x: Math.round(innerX + nx * innerW),
        y: Math.round(innerY + ny * innerH),
        w: Math.max(52, Math.round(nw * innerW)),
        h: Math.max(52, Math.round(nh * innerH)),
      };
      p.baseRect = { ...p.rect };
    });
    fitLayout();
    state.panels.forEach((p, idx) => addPanelOverlayButton(p, idx, false));
    state.colorbars.forEach(cb => {
      const nx = (cb.bbox[0] - minX) / spanX;
      const ny = 1 - ((cb.bbox[1] + cb.bbox[3] - minY) / spanY);
      const nw = cb.bbox[2] / spanX;
      const nh = cb.bbox[3] / spanY;
      cb.rect = {
        x: Math.round(innerX + nx * innerW),
        y: Math.round(innerY + ny * innerH),
        w: Math.max(12, Math.round(nw * innerW)),
        h: Math.max(12, Math.round(nh * innerH)),
      };
      // a colour bar follows the panel it was drawn beside when that panel gave up room
      for (const p of state.panels) {
        const b = p.baseRect;
        if (cb.orientation === "vertical" && b && Math.abs(b.y - cb.rect.y) <= 6 && Math.abs(b.h - cb.rect.h) <= 12) {
          cb.rect.y = p.rect.y; cb.rect.h = p.rect.h;
          break;
        }
      }
    });
  }

  function addPanelOverlayButton(panel, idx, isMax) {
    const btn = document.createElement("button");
    btn.className = "panel-max-btn";
    btn.type = "button";
    btn.textContent = isMax ? "⤡" : "⤢";
    btn.title = isMax ? "Restore multi-panel view (Esc)" : `Expand Panel ${panel.letter}`;
    btn.style.left = `${(panel.rect.x + panel.rect.w) * state.scale - 26}px`;
    btn.style.top = `${Math.max(2, panel.rect.y * state.scale - 24)}px`;
    if (state.scale < 1) { btn.style.transformOrigin = "100% 100%"; btn.style.transform = `scale(${Math.max(0.7, state.scale)})`; }
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      state.maximizedPanelIdx = isMax ? null : idx;
      state.activePanelIdx = idx;
      relayout();
      requestRender();
    });
    overlaysEl.appendChild(btn);
  }

  function dataToScreenX(panel, sxVal) {
    const s0 = toScale(panel.xlim[0], panel.xscale);
    const s1 = toScale(panel.xlim[1], panel.xscale);
    return panel.rect.x + ((sxVal - s0) / ((s1 - s0) || 1)) * panel.rect.w;
  }
  function dataToScreenY(panel, syVal) {
    const s0 = toScale(panel.ylim[0], panel.yscale);
    const s1 = toScale(panel.ylim[1], panel.yscale);
    return panel.rect.y + panel.rect.h - ((syVal - s0) / ((s1 - s0) || 1)) * panel.rect.h;
  }
  function screenToScaleX(panel, px) {
    const s0 = toScale(panel.xlim[0], panel.xscale);
    const s1 = toScale(panel.xlim[1], panel.xscale);
    return s0 + ((px - panel.rect.x) / (panel.rect.w || 1)) * (s1 - s0);
  }
  function screenToScaleY(panel, py) {
    const s0 = toScale(panel.ylim[0], panel.yscale);
    const s1 = toScale(panel.ylim[1], panel.yscale);
    return s0 + ((panel.rect.y + panel.rect.h - py) / (panel.rect.h || 1)) * (s1 - s0);
  }

  // ---- Fit fixes: make labels fit before anything is cut -------------------
  // Order of preference everywhere: wrap, then smaller type, then turn, and
  // only as a last resort cut with "…" (which the fit check always reports).
  // A scene with "fit": "off" keeps one-line labels and no drawn legend.
  const FIX = SCENE.fit !== "off";
  const DESIGN_W = 860;            // px: the width figures are composed for
  const MIN_TEXT_PX = 6.5;         // px on screen (about 5 pt, the smallest size journals accept in a figure)
  // A value printed inside a bar needs its digits (not its font size) at least this tall
  // on screen; when the drawing is shown smaller than that allows (for the usual 10 px
  // label, below about 90%), the value goes just beyond the end of its bar.
  const MIN_BAR_DIGIT_PX = 6.5;
  const DIGIT_EM = 0.716;
  const MOVE_SMALL_IN_BAR = true;
  const SCALE_FLOOR = MIN_TEXT_PX / 10;   // the viewer's own smallest text is 10 px
  const SANS = "Arial, Helvetica, sans-serif";
  const _tw = new Map();
  function textW(text, font) {
    const k = font + "\n" + text;
    let w = _tw.get(k);
    if (w === undefined) {
      const prev = ctx.font;
      ctx.font = font;
      w = ctx.measureText(text).width;
      ctx.font = prev;
      if (_tw.size > 20000) _tw.clear();
      _tw.set(k, w);
    }
    return w;
  }
  function wrapText(text, font, maxW, maxLines) {
    const words = String(text).split(/\s+/).filter(Boolean);
    const lines = [];
    let cur = "";
    for (const w of words) {
      const trial = cur ? cur + " " + w : w;
      if (!cur || textW(trial, font) <= maxW) cur = trial;
      else { lines.push(cur); cur = w; }
    }
    if (cur) lines.push(cur);
    return { lines, ok: lines.length <= maxLines && lines.every(l => textW(l, font) <= maxW) };
  }
  function cutText(text, font, maxW) {
    let t = String(text);
    if (textW(t, font) <= maxW) return t;
    while (t.length > 1 && textW(t + "…", font) > maxW) t = t.slice(0, -1);
    return t.trimEnd() + "…";
  }
  function fitText(text, weight, sizes, maxW, maxLines) {
    const full = String(text);
    if (!FIX) {
      const font = `${weight}${sizes[0]}px ${SANS}`;
      return { lines: [full], font, px: sizes[0], truncated: false, full };
    }
    for (const px of sizes) {
      const font = `${weight}${px}px ${SANS}`;
      const w = wrapText(full, font, maxW, maxLines);
      if (w.ok) return { lines: w.lines, font, px, truncated: false, full };
    }
    const px = sizes[sizes.length - 1], font = `${weight}${px}px ${SANS}`;
    const all = wrapText(full, font, maxW, 1e9).lines;
    const lines = all.slice(0, maxLines);
    if (all.length > maxLines) lines[maxLines - 1] = all.slice(maxLines - 1).join(" ") + " …";
    return { lines: lines.map(l => cutText(l, font, maxW)), font, px, truncated: true, full };
  }

  function ticksOf(p, r, axis) {
    const isX = axis === "x";
    const scale = isX ? p.xscale : p.yscale, lim = isX ? p.xlim : p.ylim, spec = isX ? p.xticks : p.yticks;
    const s0 = toScale(lim[0], scale), s1 = toScale(lim[1], scale);
    const lo = Math.min(s0, s1), hi = Math.max(s0, s1);
    const raw = spec
      ? spec.pos.map((val, i) => ({ val, label: spec.labels[i] })).filter(t => {
          const sv = toScale(t.val, scale); return sv >= lo - 1e-6 && sv <= hi + 1e-6;
        })
      : niceTicks(lim[0], lim[1], Math.max(3, Math.floor(isX ? r.w / 85 : r.h / 55)), scale);
    const k = (isX ? r.w : r.h) / ((s1 - s0) || 1);
    return raw.map(t => ({
      val: t.val, label: String(t.label ?? ""), srcCut: Boolean(spec) && /…$/.test(String(t.label ?? "")),
      px: isX ? r.x + (toScale(t.val, scale) - s0) * k : r.y + r.h - (toScale(t.val, scale) - s0) * k,
    }));
  }
  function titlePlan(p, r) {
    const multi = state.panels.length > 1;
    const full = multi ? `${p.letter}. ${p.title || ""}`.trim() : (p.title || "");
    if (!full) return null;
    const maxW = multi ? Math.max(36, r.w - 30) : Math.max(60, r.w);
    if (!FIX) {
      const font = `700 12.5px ${SANS}`;
      let t = full;
      if (textW(t, font) > maxW) {
        while (t.length > 3 && textW(t + "…", font) > maxW) t = t.slice(0, -1);
        t += "…";
      }
      return { lines: [t], font, px: 12.5, truncated: t !== full, full };
    }
    // Wrap to the full panel width; only the bottom line stays clear of the
    // expand button at the panel's top-right corner.
    const wide = Math.max(maxW, r.w), maxLines = r.w < 130 ? 4 : 3;
    for (const px of [12.5, 11.5, 10.5]) {
      const font = `700 ${px}px ${SANS}`;
      const lines = wrapText(full, font, wide, 9).lines;
      const tail = wrapText(lines.pop(), font, maxW, 9).lines;
      const all = lines.concat(tail);
      if (all.length <= maxLines && all.every((l, k) => textW(l, font) <= (k === all.length - 1 ? maxW : wide))) {
        return { lines: all, font, px, truncated: false, full };
      }
    }
    return fitText(full, "700 ", [10.5], maxW, maxLines);
  }
  // x tick labels that would print over each other: wrap them, else slant them,
  // else stand them upright, else show every k-th one.
  function xTickPlan(p, r, ticks) {
    let font = `11px ${SANS}`;
    const lh = 13;
    const inView = ticks.map(t => t.px >= r.x - 2 && t.px <= r.x + r.w + 2);
    const plan = { mode: "plain", rank: 0, font, h: lh, show: inView.slice(), shown: 0, total: 0 };
    const idx = ticks.map((_, i) => i).filter(i => inView[i]);
    plan.total = plan.shown = idx.length;
    if (!FIX || !idx.length) return plan;
    const ext = idx.map(i => { const w = textW(ticks[i].label, font); return [ticks[i].px - w / 2, ticks[i].px + w / 2]; });
    if (!p.xticks) {
      let last = -Infinity;
      idx.forEach((i, k) => { if (ext[k][0] - last < 6) { plan.show[i] = false; } else last = ext[k][1]; });
      return plan;
    }
    let clash = ext[0][0] < r.x - 12 || ext[ext.length - 1][1] > r.x + r.w + 12;
    for (let k = 1; k < ext.length && !clash; k++) clash = ext[k][0] - ext[k - 1][1] < 4;
    // panels in one row use the same style, the strongest any of them needs
    const want = Math.max(clash ? 1 : 0, p.xtRank || 0);
    if (want === 0) return plan;
    let gap = Infinity;
    for (let k = 1; k < idx.length; k++) gap = Math.min(gap, ticks[idx[k]].px - ticks[idx[k - 1]].px);
    if (want === 1) {
      const edge = 2 * (Math.min(ticks[idx[0]].px - r.x, r.x + r.w - ticks[idx[idx.length - 1]].px) + 12);
      const slot = Math.max(18, Math.min(Number.isFinite(gap) ? gap - 4 : r.w, edge));
      for (const px of [11, 10]) {
        const f = `${px}px ${SANS}`;
        const wrapped = idx.map(i => wrapText(ticks[i].label, f, slot, 3));
        if (!wrapped.every(w => w.ok)) continue;
        plan.mode = "wrap"; plan.rank = 1; plan.font = f;
        plan.lines = {};
        idx.forEach((i, k) => { plan.lines[i] = wrapped[k].lines; });
        plan.h = Math.max(...wrapped.map(w => w.lines.length)) * lh;
        return plan;
      }
    }
    plan.mode = "rot";
    plan.rank = 2;
    plan.angle = -Math.PI / 4;
    let step = 1;
    if (want === 3 || gap * Math.SQRT1_2 < 12) {
      plan.angle = -Math.PI / 2;
      plan.rank = 3;
      if (gap < 12) step = Math.ceil(12 / Math.max(gap, 0.5));
    }
    const maxLen = 175;
    plan.labels = {};
    let longest = 0;
    idx.forEach((i, k) => {
      if (k % step !== 0) { plan.show[i] = false; return; }
      plan.labels[i] = cutText(ticks[i].label, font, maxLen);
      longest = Math.max(longest, textW(plan.labels[i], font));
    });
    plan.shown = Math.ceil(idx.length / step);
    plan.h = (plan.angle === -Math.PI / 2 ? longest : longest * Math.SQRT1_2 + 9) + 2;
    return plan;
  }
  function yTickPlan(p, r, ticks) {
    const font = `11px ${SANS}`;
    const inView = ticks.map(t => t.px >= r.y - 2 && t.px <= r.y + r.h + 2);
    const plan = { font, show: inView.slice(), maxW: 0, shown: 0, total: 0 };
    const idx = ticks.map((_, i) => i).filter(i => inView[i]).sort((a, b) => ticks[a].px - ticks[b].px);
    plan.total = idx.length;
    if (FIX && idx.length > 1) {
      if (p.yticks) {
        let gap = Infinity;
        for (let k = 1; k < idx.length; k++) gap = Math.min(gap, ticks[idx[k]].px - ticks[idx[k - 1]].px);
        const step = gap < 12 ? Math.ceil(12 / Math.max(gap, 0.5)) : 1;
        idx.forEach((i, k) => { if (k % step !== 0) plan.show[i] = false; });
      } else {
        let last = -Infinity;
        idx.forEach(i => { if (ticks[i].px - last < 12) plan.show[i] = false; else last = ticks[i].px; });
      }
    }
    for (const i of idx) if (plan.show[i]) { plan.shown++; plan.maxW = Math.max(plan.maxW, textW(ticks[i].label, font)); }
    return plan;
  }
  const xLabelPlan = (p, r) => fitText(p.xlabel, "600 ", [12, 11, 10], Math.max(p.xlabOver < 12 ? 40 : 60, r.w + 2 * (p.xlabOver === undefined ? 12 : p.xlabOver)), 3);
  const yLabelPlan = (p, r) => fitText(p.ylabel, "600 ", [12, 11, 10], Math.max(60, r.h + 20), 2);

  // ---- Legend drawn on the figure itself, so every export carries it --------
  function lettersLabel(idxs) {
    const sorted = idxs.slice().sort((a, b) => a - b);
    const L = sorted.map(i => state.panels[i].letter);
    const run = sorted.every((v, k) => k === 0 || v === sorted[k - 1] + 1);
    if (L.length >= 3 && run) return `${L[0]}–${L[L.length - 1]}`;
    return L.join(", ");
  }
  // Panels whose colours mean the same thing share one legend. Two panels that
  // use one colour for two things, or one name with two colours, get two legends.
  function legendGroups(vis) {
    const norm = (v) => String(v || "").trim().toLowerCase();
    const groups = [];
    for (const [i, p] of vis) {
      // a name the panel already shows as its title or on its own axis needs no legend entry
      const onAxis = new Set([p.xticks, p.yticks].flatMap(t => (t && t.labels) || []).map(norm));
      const all = panelLegendEntries(p).filter(e => norm(e.label) !== norm(p.title) && !onAxis.has(norm(e.label)));
      const hidden = all.filter(e => e.toggle && state.hiddenSeries.has(e.label)).map(e => e.label);
      const ents = state.exporting ? all.filter(e => !hidden.includes(e.label)) : all;
      if (!all.length) continue;
      // Panels share one legend only when they share at least one name-and-colour
      // pair and disagree on none; two unrelated colour systems get two legends.
      const fits = (g) => all.every(e =>
        (!g.byLabel.has(e.label) || g.byLabel.get(e.label) === e.color)
        && (!g.byColour.has(e.color) || g.byColour.get(e.color) === e.label))
        && all.some(e => g.byLabel.get(e.label) === e.color);
      let g = groups.find(fits);
      if (!g) { g = { panels: [], entries: [], hidden: [], byLabel: new Map(), byColour: new Map() }; groups.push(g); }
      g.panels.push(i);
      for (const e of all) { g.byLabel.set(e.label, e.color); g.byColour.set(e.color, e.label); }
      for (const e of ents) if (!g.entries.some(x => x.label === e.label)) g.entries.push(e);
      for (const h of hidden) if (!g.hidden.includes(h)) g.hidden.push(h);
    }
    return groups.filter(g => g.entries.length + g.hidden.length >= 2 || g.entries.some(e => e.key)
      || g.panels.some(i => panelDataColours(state.panels[i], true).size >= 2));
  }
  function legendStrip(g, prefix) {
    const font = `11.5px ${SANS}`, bold = `700 11.5px ${SANS}`, maxW = Math.max(120, state.canvasW - 16);
    const items = [];
    if (prefix) items.push({ type: "prefix", text: `${prefix}:`, w: textW(`${prefix}:`, bold) + 9 });
    for (const e of g.entries) {
      const text = cutText(e.label, font, maxW - 34);
      // a colour-bar key reads: low value, the bar, high value, then the name of the scale
      const sw = e.kind === "ramp" ? 0
        : (e.kind === "glyph" ? Math.ceil(textW(e.glyph, bold)) + 5 : (e.kind === "dash" ? 21 : 15));
      // a colour-bar key reads: name of the scale, low value, the bar, high value
      const tail = e.kind === "ramp" ? Math.ceil(8 + textW(e.vmin, font) + 5 + 72 + 5 + textW(e.vmax, font)) : 0;
      items.push({ type: "entry", entry: e, text, sw, w: sw + textW(text, font) + tail + 14, cut: text !== e.label });
    }
    if (state.exporting && g.hidden.length) {
      const text = cutText(`Not drawn (hidden by the reader): ${g.hidden.join(", ")}`, `italic ${font}`, maxW - 8);
      items.push({ type: "note", text, w: textW(text, `italic ${font}`) + 8, own: true });
    }
    const lines = [];
    let cur = { items: [], w: 0 };
    for (const it of items) {
      if (cur.items.length && (cur.w + it.w > maxW || it.own)) { lines.push(cur); cur = { items: [], w: 0 }; }
      cur.items.push(it);
      cur.w += it.w;
    }
    if (cur.items.length) lines.push(cur);
    return { lines, h: lines.length * 16 + 4, font, bold, cx: 0, y: 0 };
  }

  // Give every panel the room its own labels need, taking it from the plot
  // area and never from a neighbour: rows keep one shared bottom edge.
  function fitLayout() {
    const vis = visiblePanels();
    const W = state.canvasW, H = state.canvasH;
    state.legendPlan = [];
    for (const [, p] of vis) { p.leftRoom = p.rect.x - 4; p.xtRank = 0; }
    if (!FIX) return;
    const hOver = (a, b) => a.x < b.x + b.w && a.x + a.w > b.x;
    // 1. room on the left for y tick labels and the y-axis label
    for (const [, p] of vis) {
      const r = p.rect;
      let edge = 4;
      for (const [, q] of vis) {
        const sq = q.rect;
        if (q !== p && sq.x + sq.w <= r.x + 1 && sq.y < r.y + r.h && sq.y + sq.h > r.y) edge = Math.max(edge, sq.x + sq.w + 10);
      }
      const yt = yTickPlan(p, r, ticksOf(p, r, "y"));
      const yl = p.ylabel ? yLabelPlan(p, r) : null;
      const need = 7 + yt.maxW + (yl ? 7 + yl.lines.length * 14 : 0);
      if (need > r.x - edge) {
        const d = Math.min(Math.ceil(need - (r.x - edge)), Math.round(r.w * 0.45));
        r.x += d; r.w -= d;
      }
      p.leftRoom = r.x - edge;
    }
    // An x-axis label may be wider than its panel by 12 px on each side, but
    // only as far as half the gap to the panel beside it (two neighbours'
    // labels otherwise ran into each other).
    for (const [, p] of vis) {
      const r = p.rect;
      let gap = Infinity;
      for (const [, q] of vis) {
        const sq = q.rect;
        if (q === p || !q.xlabel || Math.abs((sq.y + sq.h) - (r.y + r.h)) > 40) continue;
        const g = sq.x >= r.x + r.w ? sq.x - (r.x + r.w) : (r.x >= sq.x + sq.w ? r.x - (sq.x + sq.w) : Infinity);
        gap = Math.min(gap, g);
      }
      p.xlabOver = Math.max(0, Math.min(12, Math.floor(gap / 2 - 4)));
    }
    // 2. what each panel needs above (title) and below (ticks, axis label)
    const rows = [];
    for (const [, p] of vis) {
      const b = p.rect.y + p.rect.h;
      let row = rows.find(R => Math.abs(R.bottom - b) <= 3);
      if (!row) { row = { bottom: b, panels: [], strips: [] }; rows.push(row); }
      row.panels.push(p);
    }
    for (const R of rows) {
      const cat = R.panels.filter(p => p.xticks);
      const rank = Math.max(0, ...cat.map(p => xTickPlan(p, p.rect, ticksOf(p, p.rect, "x")).rank));
      for (const p of cat) p.xtRank = rank;
    }
    const topNeed = new Map(), botNeed = new Map();
    for (const [, p] of vis) {
      const r = p.rect;
      const tp = titlePlan(p, r);
      topNeed.set(p, tp ? 9 + tp.lines.length * Math.round(tp.px * 1.2) : 0);
      const xt = xTickPlan(p, r, ticksOf(p, r, "x"));
      const xl = p.xlabel ? xLabelPlan(p, r) : null;
      botNeed.set(p, 6 + xt.h + (xl ? 4 + xl.lines.length * Math.round(xl.px * 1.2) : 0) + 3);
    }
    for (const [, p] of vis) {
      const r = p.rect;
      const hasAbove = vis.some(([, q]) => q !== p && q.rect.y + q.rect.h <= r.y + 1 && hOver(q.rect, r));
      const d = Math.ceil(topNeed.get(p) + 2 - r.y);
      if (!hasAbove && d > 0) { const dd = Math.min(d, Math.round(r.h * 0.3)); r.y += dd; r.h -= dd; }
    }
    // 3. legends: one strip per colour system, under the lowest row it explains
    const groups = legendGroups(vis);
    for (const g of groups) {
      const gp = g.panels.map(i => state.panels[i]);
      let row = null;
      for (const R of rows) if (R.panels.some(p => gp.includes(p)) && (!row || R.bottom > row.bottom)) row = R;
      const inRow = row.panels.filter(p => gp.includes(p));
      // say which panels a legend is for unless it is the one legend for all of them
      g.strip = legendStrip(g, (groups.length > 1 || g.panels.length < vis.length) ? lettersLabel(g.panels) : "");
      g.strip.cx = (Math.min(...inRow.map(p => p.rect.x)) + Math.max(...inRow.map(p => p.rect.x + p.rect.w))) / 2;
      row.strips.push(g);
    }
    rows.sort((a, b) => a.bottom - b.bottom);
    for (const R of rows) {
      const x0 = R.strips.length ? 0 : Math.min(...R.panels.map(p => p.rect.x));
      const x1 = R.strips.length ? W : Math.max(...R.panels.map(p => p.rect.x + p.rect.w));
      const dec = Math.max(...R.panels.map(p => botNeed.get(p)));
      const need = dec + R.strips.reduce((a, g) => a + g.strip.h + 2, 0);
      let limit = H - 3;
      for (const [, q] of vis) {
        const sq = q.rect;
        if (!R.panels.includes(q) && sq.y >= R.bottom - 3 && sq.x < x1 && sq.x + sq.w > x0) limit = Math.min(limit, sq.y - topNeed.get(q));
      }
      let extra = Math.ceil(R.bottom + need - limit);
      // When this row would lose more than a quarter of its height, the row
      // below gives up half of the room (in a narrow frame the upper row was
      // otherwise squeezed until its own labels collided).
      const minH = Math.min(...R.panels.map(p => p.rect.h));
      if (extra > 0.25 * minH) {
        const below = vis.map(([, q]) => q).filter(q => !R.panels.includes(q)
          && q.rect.y >= R.bottom - 3 && q.rect.x < x1 && q.rect.x + q.rect.w > x0);
        if (below.length) {
          const share = Math.min(Math.ceil(extra / 2), ...below.map(q => Math.round(q.rect.h * 0.3)));
          for (const q of below) { q.rect.y += share; q.rect.h -= share; }
          extra -= share;
        }
      }
      if (extra > 0) for (const p of R.panels) p.rect.h -= Math.min(extra, Math.round(p.rect.h * 0.5));
      let y = Math.max(...R.panels.map(p => p.rect.y + p.rect.h)) + dec;
      for (const g of R.strips) { g.strip.y = y + 2; y += g.strip.h + 2; }
    }
    state.legendPlan = groups;
  }

  function drawLegends(textColor) {
    const W = state.canvasW;
    fit.legend = { colours: {}, summary: [] };
    state.legendHits = [];
    for (const g of state.legendPlan || []) {
      const st = g.strip;
      let y = st.y, bx0 = Infinity, bx1 = -Infinity;
      for (const line of st.lines) {
        let x = Math.max(8, Math.min(st.cx - line.w / 2, W - 8 - line.w));
        bx0 = Math.min(bx0, x); bx1 = Math.max(bx1, x + line.w);
        for (const it of line.items) {
          ctx.save();
          ctx.textAlign = "left";
          ctx.textBaseline = "middle";
          ctx.fillStyle = textColor;
          if (it.type === "prefix") {
            ctx.font = st.bold;
            ctx.fillText(it.text, x, y + 8);
            recText("legend", g.panels[0], it.text, x, y + 8);
          } else if (it.type === "note") {
            ctx.font = `italic ${st.font}`;
            ctx.globalAlpha = 0.8;
            ctx.fillText(it.text, x, y + 8);
            recText("legend", g.panels[0], it.text, x, y + 8);
          } else {
            const e = it.entry;
            const off = e.toggle && state.hiddenSeries.has(e.label);
            ctx.globalAlpha = off ? 0.35 : 1;
            ctx.fillStyle = e.color;
            ctx.strokeStyle = e.color;
            if (e.kind === "ramp") {
              ctx.fillStyle = textColor;
              ctx.font = st.font;
              const vx = x + textW(it.text, st.font) + 8;
              ctx.fillText(e.vmin, vx, y + 8);
              recText("legend", g.panels[0], e.vmin, vx, y + 8);
              const bx = vx + textW(e.vmin, st.font) + 5;
              const grad = ctx.createLinearGradient(bx, 0, bx + 72, 0);
              e.ramp.forEach((hex, k) => grad.addColorStop(k / (e.ramp.length - 1), hex));
              ctx.fillStyle = grad;
              ctx.fillRect(bx, y + 3, 72, 10);
              ctx.strokeStyle = textColor; ctx.lineWidth = 0.6;
              ctx.strokeRect(bx + 0.5, y + 3.5, 71, 9);
              ctx.fillStyle = textColor;
              ctx.fillText(e.vmax, bx + 77, y + 8);
              recText("legend", g.panels[0], e.vmax, bx + 77, y + 8);
            } else if (e.kind === "glyph") {
              ctx.fillStyle = textColor;
              ctx.font = st.bold;
              ctx.fillText(e.glyph, x, y + 8);
              recText("legend", g.panels[0], e.glyph, x, y + 8);
            } else if (e.kind === "line") {
              ctx.lineWidth = 2.2;
              ctx.beginPath(); ctx.moveTo(x, y + 8); ctx.lineTo(x + 11, y + 8); ctx.stroke();
            } else if (e.kind === "dash") {
              ctx.lineWidth = 1.6;
              ctx.setLineDash([4, 3]);
              ctx.beginPath(); ctx.moveTo(x, y + 8); ctx.lineTo(x + 17, y + 8); ctx.stroke();
              ctx.setLineDash([]);
            } else if (e.kind === "ring") {
              ctx.lineWidth = 1.6;
              ctx.beginPath(); ctx.arc(x + 5.5, y + 8, 4.5, 0, Math.PI * 2); ctx.stroke();
            } else if (e.kind === "point") {
              ctx.beginPath(); ctx.arc(x + 5.5, y + 8, e.r ? Math.max(2, Math.min(5.5, e.r)) : 4.5, 0, Math.PI * 2); ctx.fill();
            } else {
              ctx.fillRect(x, y + 3, 10, 10);
            }
            ctx.fillStyle = textColor;
            ctx.font = st.font;
            ctx.fillText(it.text, x + it.sw, y + 8);
            const tr = recText("legend", g.panels[0], it.text, x + it.sw, y + 8, it.cut ? { truncated: true, full: e.label } : null);
            if (off) {
              ctx.strokeStyle = textColor; ctx.lineWidth = 1;
              ctx.beginPath(); ctx.moveTo(x + it.sw, y + 8.5); ctx.lineTo(tr.x1, y + 8.5); ctx.stroke();
            }
            if (e.toggle) state.legendHits.push({ x0: x - 2, y0: y, x1: x + it.w - 8, y1: y + 16, label: e.label });
          }
          ctx.restore();
          x += it.w;
        }
        y += 16;
      }
      const cols = g.entries.filter(e => !(e.toggle && state.hiddenSeries.has(e.label))).map(e => e.color);
      for (const i of g.panels) fit.legend.colours[i] = cols;
      fit.legend.summary.push({
        panels: lettersLabel(g.panels), entries: g.entries.map(e => e.label), hidden: g.hidden.slice(),
        x: Math.round(bx0), y: Math.round(st.y), w: Math.round(bx1 - bx0), h: st.h,
      });
    }
  }

  // Labels inside a plot: measure all of them first, then move a label only if
  // it sits on another label, on a mark that is not its own, or is cut off.
  function annBox(a, dx, dy) {
    const x = a.px + dx, y = a.py + dy;
    if (a.rot) {
      // upright text reads bottom to top: its length runs up the screen from the anchor
      const u0 = a.align === "right" ? -a.w : (a.align === "center" ? -a.w / 2 : 0);
      return { x0: x - a.asc, x1: x + a.desc, y0: y - u0 - a.w, y1: y - u0 };
    }
    const l = a.align === "right" ? x - a.w : (a.align === "center" ? x - a.w / 2 : x);
    return { x0: l, x1: l + a.w, y0: y - a.asc, y1: y + a.desc };
  }
  // A moved label must stay beside the mark it names: it may end up at most this much
  // further from that mark than where the script put it (1.5 lines, at least 12 px).
  function farReach(bx) { return Math.max(12, 1.5 * Math.min(bx.x1 - bx.x0, bx.y1 - bx.y0)); }
  function placeAnnotations(ann, pIdx, r) {
    const marks = fit.marks.filter(mk => mk.panel === pIdx);
    if (!ann.length || ann.length > 300 || ann.length * (marks.length + ann.length) > 250000) return 0;
    const TOL = 1.5, placed = [];
    // A label is not moved further onto a bar than it already was: dark text
    // on a filled bar is harder to read than the overlap it was moved to avoid.
    const bars = fit.bars[pIdx] || [];
    const onBars = (bx) => {
      let area = 0;
      for (const b of bars) {
        const w = Math.min(bx.x1, b.x1) - Math.max(bx.x0, b.x0), h = Math.min(bx.y1, b.y1) - Math.max(bx.y0, b.y0);
        if (w > 0 && h > 0) area += w * h;
      }
      return area;
    };
    let moved = 0;
    const clashes = (a, bx, strict, marksOk) => {
      const obs = [];
      if (bx.x0 < r.x - TOL || bx.x1 > r.x + r.w + TOL || bx.y0 < r.y - TOL || bx.y1 > r.y + r.h + TOL) obs.push(null);
      for (const mk of marks) {
        if (marksOk) break;
        if (!strict && mk === a.own) continue;
        if (markDepth(mk, bx) > TOL) obs.push(markBox(mk));
      }
      for (const b of placed) {
        if (Math.min(bx.x1, b.x1) - Math.max(bx.x0, b.x0) > TOL && Math.min(bx.y1, b.y1) - Math.max(bx.y0, b.y0) > TOL) obs.push(b);
      }
      return obs;
    };
    // the bar a label is printed on (most of the label on it), unless that is a heat-map cell
    const barUnder = (bx) => {
      const area = Math.max(1, (bx.x1 - bx.x0) * (bx.y1 - bx.y0));
      let cov = 0, best = null, most = 0;
      for (const b of bars) {
        const w = Math.min(bx.x1, b.x1) - Math.max(bx.x0, b.x0), h = Math.min(bx.y1, b.y1) - Math.max(bx.y0, b.y0);
        if (w > 0 && h > 0) { cov += w * h; if (w * h > most) { most = w * h; best = b; } }
      }
      return cov >= 0.35 * area && best && !best.cell ? best : null;
    };
    for (const a of ann) {
      a.dx = 0; a.dy = 0; a.offBar = false;
      const b0 = annBox(a, 0, 0);
      a.own = ownerMark(b0, marks);
      // A value inside its bar whose digits would be too small to read at the size the
      // drawing is shown goes just beyond the end of its bar (above a standing bar, past
      // the end of a lying one), if that spot is clear; otherwise it stays and is reported.
      const bar = MOVE_SMALL_IN_BAR && state.scale < 1 && a.digit * state.scale < MIN_BAR_DIGIT_PX ? barUnder(b0) : null;
      if (bar) {
        // the end of the bar nearer the label first, then the other end
        const ends = [];
        if (bar.y1 - bar.y0 >= bar.x1 - bar.x0) {
          const dxc = a.rot ? 0 : (bar.x0 + bar.x1) / 2 - (b0.x0 + b0.x1) / 2;
          const top = [dxc, bar.y0 - 3 - b0.y1], bottom = [dxc, bar.y1 + 3 - b0.y0];
          ends.push(...(Math.abs(b0.y0 - bar.y0) <= Math.abs(bar.y1 - b0.y1) ? [top, bottom] : [bottom, top]));
        } else {
          const dyc = (bar.y0 + bar.y1) / 2 - (b0.y0 + b0.y1) / 2;
          const right = [bar.x1 + 3 - b0.x0, dyc], left = [bar.x0 - 3 - b0.x1, dyc];
          ends.push(...(Math.abs(bar.x1 - b0.x1) <= Math.abs(b0.x0 - bar.x0) ? [right, left] : [left, right]));
        }
        // clear of the panel edge, of other labels and of every point or line (a replicate
        // dot at the bar end is data: a value is not printed over it)
        const end = ends.find(([dx, dy]) => { const cb = annBox(a, dx, dy); return !clashes(a, cb, true).length && onBars(cb) <= 4; });
        if (end) {
          a.dx = end[0]; a.dy = end[1]; a.offBar = true;
          a.cover0 = Math.min(1, onBars(b0) / Math.max(1, (b0.x1 - b0.x0) * (b0.y1 - b0.y0)));
          placed.push(annBox(a, a.dx, a.dy));
          continue;
        }
      }
      const obs = clashes(a, b0, false);
      if (obs.length) {
        const cands = [];
        const ex = b0.x1 > r.x + r.w ? r.x + r.w - 2 - b0.x1 : (b0.x0 < r.x ? r.x + 2 - b0.x0 : 0);
        const ey = b0.y1 > r.y + r.h ? r.y + r.h - 2 - b0.y1 : (b0.y0 < r.y ? r.y + 2 - b0.y0 : 0);
        if (ex || ey) cands.push([ex, ey]);
        const real = obs.filter(Boolean);
        if (real.length) {
          cands.push([Math.max(...real.map(o => o.x1)) + 4 - b0.x0, 0], [Math.min(...real.map(o => o.x0)) - 4 - b0.x1, 0]);
          cands.push([0, Math.min(...real.map(o => o.y0)) - 3 - b0.y1], [0, Math.max(...real.map(o => o.y1)) + 3 - b0.y0]);
        }
        // the other side of the marks in the label's own row
        const rowMarks = marks.filter(mk => mk.kind !== "refline").map(markBox).filter(m => m.y0 < b0.y1 && m.y1 > b0.y0);
        if (rowMarks.length) {
          cands.push([Math.min(...rowMarks.map(m => m.x0)) - 6 - b0.x1, 0], [Math.max(...rowMarks.map(m => m.x1)) + 6 - b0.x0, 0]);
        }
        // right beside the label's own mark, on each side and at each corner
        const ownB = a.own ? markBox(a.own) : null;
        if (ownB) {
          const w = b0.x1 - b0.x0, h = b0.y1 - b0.y0, cx = (ownB.x0 + ownB.x1) / 2, cy = (ownB.y0 + ownB.y1) / 2;
          for (const [tx, ty] of [[ownB.x1 + 3, cy - h / 2], [ownB.x0 - 3 - w, cy - h / 2], [cx - w / 2, ownB.y0 - 3 - h], [cx - w / 2, ownB.y1 + 3],
                                  [ownB.x1 + 2, ownB.y0 - 2 - h], [ownB.x0 - 2 - w, ownB.y0 - 2 - h], [ownB.x1 + 2, ownB.y1 + 2], [ownB.x0 - 2 - w, ownB.y1 + 2]]) {
            cands.push([tx - b0.x0, ty - b0.y0]);
          }
        }
        const g0 = ownB ? boxGap(b0, ownB) : 0, reach = farReach(b0);
        const bh = b0.y1 - b0.y0 + 3;
        for (const [dx, dy] of cands.slice()) cands.push([dx, dy - bh], [dx, dy + bh], [dx, dy - 2 * bh], [dx, dy + 2 * bh]);
        cands.push([0, -bh], [0, bh], [0, -2 * bh], [0, 2 * bh]);
        // ...unless it would otherwise be cut off at the panel edge: cut text is worse.
        const bar0 = (ex || ey) ? Infinity : onBars(b0) + 4;
        // a label centred on a reference line names that line and may step beside it
        const onRefline = marks.some(mk => mk.kind === "refline" && markDepth(mk, b0) > TOL);
        // Last resort, only for a label that is cut off or printed over another label:
        // the nearest spot beside its own mark that is clear of text and of the panel
        // edge, even if a point or line of another item runs under it.
        const mustMove = obs.some(o => o === null || placed.includes(o));
        let best = null;
        for (const mode of ["strict", "loose", "marks"]) {
          if (mode === "marks" && !(mustMove && ownB)) break;
          const strict = mode === "strict";
          for (const [dx, dy] of cands) {
            const cb = annBox(a, dx, dy);
            // a label centred on its mark (a value over a bar) may not slide sideways
            // by more than half its width: it would read as the next bar's value
            if (a.align === "center" && Math.abs(dx) > a.w / 2 && !(ex || ey) && !onRefline) continue;
            // an upright label stands over its own bar or point: it may move up or down, not sideways
            if (a.rot && Math.abs(dx) > 1 && !ex) continue;
            // never so far from its own mark that the reader cannot tell what it names
            // (only the plain move back inside the panel edge is exempt)
            if (ownB && !(dx === ex && dy === ey && (ex || ey)) && boxGap(cb, ownB) > g0 + reach) continue;
            if (clashes(a, cb, strict, mode === "marks").length || onBars(cb) > bar0) continue;
            const d = Math.abs(dx) + Math.abs(dy) * 1.5;
            if (!best || d < best.d) best = { dx, dy, d };
          }
          if (best) break;
        }
        if (best) { a.dx = best.dx; a.dy = best.dy; a.orig = b0; moved++; }
      }
      placed.push(annBox(a, a.dx, a.dy));
    }
    return moved;
  }

  // ---- Fit check, layer A: measure what was drawn ---------------------------
  // Every piece of text and every small mark is recorded while it is drawn, so
  // fitReport() can say which labels overlap, leave the figure, were cut short
  // or sit on a mark they do not belong to. Nothing here changes the drawing.
  const fit = { texts: [], marks: [], notes: [], legend: null, markCount: {}, bars: {}, lowContrast: [], smallInBar: [], smallInCell: [] };
  const FIT_MAX_MARKS_PER_PANEL = 3000;
  function fitReset() { fit.texts = []; fit.marks = []; fit.notes = []; fit.legend = null; fit.markCount = {}; fit.bars = {}; fit.lowContrast = []; fit.smallInBar = []; fit.smallInCell = []; }

  // Record text exactly as fillText draws it with the current font, alignment and baseline.
  function recText(role, pIdx, text, x, y, extra) {
    const m = ctx.measureText(text);
    const w = m.width;
    const asc = Number.isFinite(m.actualBoundingBoxAscent) ? m.actualBoundingBoxAscent : 9;
    const desc = Number.isFinite(m.actualBoundingBoxDescent) ? m.actualBoundingBoxDescent : 3;
    const al = ctx.textAlign;
    const lx0 = al === "right" ? -w : (al === "center" ? -w / 2 : 0);
    const ang = (extra && extra.angle) || 0;
    const c = Math.cos(ang), sn = Math.sin(ang);
    const quad = [[lx0, -asc], [lx0 + w, -asc], [lx0 + w, desc], [lx0, desc]]
      .map(([u, v]) => [x + u * c - v * sn, y + u * sn + v * c]);
    const xs = quad.map(q => q[0]), ys = quad.map(q => q[1]);
    const fm = /([\d.]+)px/.exec(ctx.font);
    const rec = Object.assign({
      role, panel: pIdx, text: String(text), quad, fpx: fm ? Number(fm[1]) : 0,
      x0: Math.min(...xs), y0: Math.min(...ys), x1: Math.max(...xs), y1: Math.max(...ys),
    }, extra || {});
    fit.texts.push(rec);
    return rec;
  }
  function recMark(kind, pIdx, x0, y0, x1, y1, pad, layerIdx) {
    const n = (fit.markCount[pIdx] || 0) + 1;
    fit.markCount[pIdx] = n;
    if (n > FIT_MAX_MARKS_PER_PANEL) return;
    fit.marks.push({ kind, panel: pIdx, x0, y0, x1, y1, pad: pad || 0, layer: layerIdx });
  }

  function hexNorm(c) {
    let h = String(c || "").trim().toLowerCase();
    if (/^#[0-9a-f]{3}$/.test(h)) h = "#" + h[1] + h[1] + h[2] + h[2] + h[3] + h[3];
    return /^#[0-9a-f]{6}/.test(h) ? h.slice(0, 7) : h;
  }
  // Colour contrast as WCAG defines it (1 = none, 21 = black on white). Under 3 a
  // label on a bar is hard to read; the fit check reports it as "low-contrast".
  const LOW_CONTRAST = 3;
  const NAMED_RGB = { white: "#ffffff", black: "#000000" };
  function rgb01(c) {
    const h = hexNorm(NAMED_RGB[String(c || "").trim().toLowerCase()] || c);
    return /^#[0-9a-f]{6}$/.test(h) ? [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16) / 255) : null;
  }
  function relLum(v) {
    const q = v.map(u => (u <= 0.03928 ? u / 12.92 : Math.pow((u + 0.055) / 1.055, 2.4)));
    return 0.2126 * q[0] + 0.7152 * q[1] + 0.0722 * q[2];
  }
  function contrastRatio(a, b) { const la = relLum(a), lb = relLum(b); return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05); }
  function isNeutral(hex) {
    if (!/^#[0-9a-f]{6}$/.test(hex)) return false;
    const r = parseInt(hex.slice(1, 3), 16), g = parseInt(hex.slice(3, 5), 16), b = parseInt(hex.slice(5, 7), 16);
    return Math.max(r, g, b) - Math.min(r, g, b) < 40;
  }

  // Legend entries a panel can honestly claim: named series, and palette-coloured
  // points whose colour follows one category column of their own data, one to one.
  // Auto-names ("Points 3", "Heatmap") are never used as legend text.
  function paletteCategory(l) {
    if (l.type !== "scatter" || !l.color || l.color.mode !== "palette" || !l.colorIdx) return null;
    const pal = l.color.palette || [];
    if (pal.length > 32 || !l.meta) return null;
    const names = Object.keys(l.meta).filter(k => l.meta[k] && l.meta[k].kind === "cat");
    const prefer = /^(series|group|class|category|type|colou?r|fill|cluster|condition|cohort|label)$/i;
    names.sort((a, b) => (prefer.test(b) ? 1 : 0) - (prefer.test(a) ? 1 : 0));
    for (const col of names) {
      const cat = l.meta[col];
      const c2k = new Map(), k2c = new Map();
      let ok = true;
      for (let i = 0; i < l.n && ok; i++) {
        const ci = l.colorIdx[i], ki = cat.idx[i];
        if (c2k.has(ci) ? c2k.get(ci) !== ki : (c2k.set(ci, ki), false)) ok = false;
        if (k2c.has(ki) ? k2c.get(ki) !== ci : (k2c.set(ki, ci), false)) ok = false;
      }
      if (!ok || c2k.size < 2 || c2k.size >= l.n) continue;
      return [...c2k.entries()].sort((a, b) => a[0] - b[0])
        .map(([ci, ki]) => ({ label: String(cat.dict[ki]), color: hexNorm(pal[ci]), kind: "point", toggle: false }));
    }
    return null;
  }
  function panelLegendEntries(p) {
    const out = [], seen = new Set();
    const add = (e) => { if (e.label && !seen.has(e.label)) { seen.add(e.label); out.push(e); } };
    // a legend the author drew in the static figure comes first, word for word
    const layerNames = new Set(p.layers.filter(l => l.label && l.has_label !== false).map(l => String(l.label)));
    const given = [].concat(Array.isArray(p.legend) ? p.legend : [], Array.isArray(SCENE.legend) ? SCENE.legend : []).filter(Boolean);
    // keys the figure script added (a ring, a fitted line, "*") come after the named series
    const late = given.filter(e => e && e.key && e.kind !== "ramp");
    for (const e of given.filter(e => !late.includes(e)).concat(null, late)) {
      if (e === null) { addLayers(); continue; }
      if (!e || !e.label) continue;
      // a key the figure script wrote: a ring, a dashed line, a sized point, or a text mark such as "*"
      if (e.kind === "ramp" && Array.isArray(e.ramp) && e.ramp.length > 1) add({ label: String(e.label), color: `ramp:${e.label}`, kind: "ramp", ramp: e.ramp.map(hexNorm), vmin: String(e.vmin ?? ""), vmax: String(e.vmax ?? ""), toggle: false, key: true });
      else if (e.kind === "glyph" && e.glyph) add({ label: String(e.label), color: `glyph:${e.glyph}`, kind: "glyph", glyph: String(e.glyph), toggle: false, key: true });
      else if (e.color) add({ label: String(e.label), color: hexNorm(e.color), kind: e.kind || "box", r: Number(e.r) || 0, toggle: layerNames.has(String(e.label)), key: Boolean(e.key) });
    }
    function addLayers() {
     for (const l of p.layers) {
      if (l.type === "heatmap") continue;
      if (l.label && l.has_label !== false) {
        const raw = l.swatch || (l.color && l.color.hex) || (typeof l.color === "string" ? l.color : "") || l.fill
          || (l.bars && l.bars[0] && l.bars[0].fill) || "#0072b2";
        add({ label: String(l.label), color: hexNorm(raw), kind: l.type === "line" ? ((l.ls && l.ls !== "solid") ? "dash" : "line") : (l.type === "scatter" ? "point" : "box"), toggle: true });
      }
      const cats = paletteCategory(l);
      if (cats) cats.forEach(add);
     }
    }
    return out;
  }
  // Colours a panel uses for its data. Greys from unnamed layers (error bars,
  // outlines) are left out, and so are bars whose colour only repeats their own
  // axis position, because the axis already names them.
  function panelDataColours(p, all) {
    const set = new Set();
    const named = (l) => Boolean(l.label && l.has_label !== false);
    const oneColour = (l) => l.type === "line" || l.type === "polygon"
      || (l.type === "scatter" && l.color.mode === "single")
      || (l.type === "bar" && new Set(l.bars.map(b => hexNorm(b.fill))).size === 1);
    let barsOnly = true;
    const put = (c, l) => {
      const h = hexNorm(c);
      if (!h || (isNeutral(h) && !named(l) && oneColour(l))) return;
      set.add(h);
      if (l.type !== "bar") barsOnly = false;
    };
    const barPos = new Map(), barCol = new Map();
    const hasBar = (Array.isArray(p.legend) ? p.legend : []).some(e => e && e.kind === "ramp" && Array.isArray(e.ramp));
    for (const l of p.layers) {
      if (!all && l.label && state.hiddenSeries.has(l.label)) continue;
      // colours read off a colour bar drawn beside this panel are named by that bar
      if (l.color_scale === "continuous" && hasBar) continue;
      if (l.type === "line") put(l.color, l);
      else if (l.type === "scatter") {
        if (l.color.mode === "single") put(l.color.hex, l);
        else if ((l.color.palette || []).length <= 32 && l.colorIdx) {
          const used = new Set(); for (let i = 0; i < l.n; i++) used.add(l.colorIdx[i]);
          used.forEach(ci => put(l.color.palette[ci], l));
        }
      } else if (l.type === "bar") {
        for (const b of l.bars) {
          put(b.fill, l);
          const h = hexNorm(b.fill), pos = `${Math.round(b.x * 1e4)}|${Math.round(b.w * 1e4)}|${p.xticks ? "" : Math.round(b.y * 1e4)}`;
          if (!barPos.has(pos)) barPos.set(pos, new Set()); barPos.get(pos).add(h);
          if (!barCol.has(h)) barCol.set(h, new Set()); barCol.get(h).add(pos);
        }
      } else if (l.type === "polygon") put(l.fill, l);
    }
    const direct = barsOnly && barPos.size > 1
      && [...barPos.values()].every(v => v.size === 1) && [...barCol.values()].every(v => v.size === 1);
    return direct ? new Set() : set;
  }

  function satDepth(a, b) {
    let depth = Infinity;
    for (const q of [a, b]) {
      for (let i = 0; i < 2; i++) {
        const ex = q[i + 1][0] - q[i][0], ey = q[i + 1][1] - q[i][1];
        const len = Math.hypot(ex, ey) || 1;
        const nx = -ey / len, ny = ex / len;
        let a0 = Infinity, a1 = -Infinity, b0 = Infinity, b1 = -Infinity;
        for (const pt of a) { const d = pt[0] * nx + pt[1] * ny; a0 = Math.min(a0, d); a1 = Math.max(a1, d); }
        for (const pt of b) { const d = pt[0] * nx + pt[1] * ny; b0 = Math.min(b0, d); b1 = Math.max(b1, d); }
        const o = Math.min(a1, b1) - Math.max(a0, b0);
        if (o <= 0) return 0;
        depth = Math.min(depth, o);
      }
    }
    return depth;
  }
  // How deep a mark (a segment, or a point when both ends are equal) reaches into a box.
  function markDepth(mk, bx) {
    const x0 = bx.x0 - mk.pad, y0 = bx.y0 - mk.pad, x1 = bx.x1 + mk.pad, y1 = bx.y1 + mk.pad;
    let t0 = 0, t1 = 1;
    const dx = mk.x1 - mk.x0, dy = mk.y1 - mk.y0;
    const clip = (pp, qq) => {
      if (pp === 0) return qq >= 0;
      const r = qq / pp;
      if (pp < 0) { if (r > t1) return false; if (r > t0) t0 = r; }
      else { if (r < t0) return false; if (r < t1) t1 = r; }
      return true;
    };
    if (!(clip(-dx, mk.x0 - x0) && clip(dx, x1 - mk.x0) && clip(-dy, mk.y0 - y0) && clip(dy, y1 - mk.y0))) return 0;
    const tm = (t0 + t1) / 2, mx = mk.x0 + dx * tm, my = mk.y0 + dy * tm;
    return Math.max(0, Math.min(mx - x0, x1 - mx, my - y0, y1 - my));
  }
  function boxGap(a, b) {
    const gx = Math.max(0, Math.max(a.x0, b.x0) - Math.min(a.x1, b.x1));
    const gy = Math.max(0, Math.max(a.y0, b.y0) - Math.min(a.y1, b.y1));
    return Math.hypot(gx, gy);
  }
  function markBox(mk) {
    return { x0: Math.min(mk.x0, mk.x1) - mk.pad, x1: Math.max(mk.x0, mk.x1) + mk.pad,
             y0: Math.min(mk.y0, mk.y1) - mk.pad, y1: Math.max(mk.y0, mk.y1) + mk.pad };
  }
  // The mark a label belongs to: the nearest one that is not a reference line.
  function ownerMark(t, marks) {
    let best = null, bestD = Infinity;
    const bx = t.orig || t;
    for (const mk of marks) {
      if (mk.kind === "refline") continue;
      const d = boxGap(bx, markBox(mk));
      if (d < bestD) { bestD = d; best = mk; }
    }
    return best;
  }

  const FIT_ROLE = {
    xtick: "x-axis tick label", ytick: "y-axis tick label", xlabel: "x-axis label", ylabel: "y-axis label",
    title: "panel title", annotation: "label inside the plot", legend: "legend text", colorbar: "colour-bar text",
  };
  function fitReport() {
    renderAll();
    const W = state.canvasW, H = state.canvasH, TOL = 1.5;
    const letter = (i) => (i === null || i === undefined || i < 0) ? "figure" : `Panel ${state.panels[i].letter}`;
    const findings = [];
    const texts = fit.texts;
    // Text drawn inside a plot is clipped to it: only the part inside can touch anything else.
    const vis = texts.map(t => {
      if (!t.clip) return t;
      const r = state.panels[t.panel].rect;
      return { x0: Math.max(t.x0, r.x), y0: Math.max(t.y0, r.y), x1: Math.min(t.x1, r.x + r.w), y1: Math.min(t.y1, r.y + r.h) };
    });

    // 1. two pieces of text overlap
    const groups = new Map();
    for (let i = 0; i < texts.length; i++) {
      const a = vis[i];
      if (a.x1 - a.x0 <= 0 || a.y1 - a.y0 <= 0) continue;
      for (let j = i + 1; j < texts.length; j++) {
        const b = vis[j];
        const ow = Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0);
        const oh = Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0);
        if (ow <= TOL || oh <= TOL) continue;
        if (texts[i].block && texts[i].block === texts[j].block) continue;
        const d = Math.min(satDepth(texts[i].quad, texts[j].quad), ow, oh);
        if (d <= TOL) continue;
        const key = [texts[i].role, texts[i].panel, texts[j].role, texts[j].panel].join("|");
        const g = groups.get(key) || { pairs: 0, worst: 0, a: null, b: null, at: null };
        g.pairs++;
        if (d > g.worst) {
          g.worst = d; g.a = texts[i]; g.b = texts[j];
          g.at = { x: Math.round((Math.max(a.x0, b.x0) + Math.min(a.x1, b.x1)) / 2), y: Math.round((Math.max(a.y0, b.y0) + Math.min(a.y1, b.y1)) / 2) };
        }
        groups.set(key, g);
      }
    }
    for (const g of groups.values()) {
      const same = g.a.role === g.b.role && g.a.panel === g.b.panel;
      const what = same
        ? `${g.a.role === "annotation" ? "labels inside the plot" : FIT_ROLE[g.a.role] + "s"} overlap each other`
        : `${FIT_ROLE[g.a.role]} overlaps ${g.a.panel === g.b.panel ? "the" : letter(g.b.panel) + "'s"} ${FIT_ROLE[g.b.role]}`;
      findings.push({
        kind: "text-overlap", panel: letter(g.a.panel), px: Math.round(g.worst), pairs: g.pairs, where: g.at,
        message: `${letter(g.a.panel)}: ${what} ("${g.a.text}" and "${g.b.text}", by ${Math.round(g.worst)} px${g.pairs > 1 ? `; ${g.pairs} pairs` : ""}).`,
      });
    }

    // 2. text leaves the figure, is cut off at its panel edge, or runs into another panel
    const edge = new Map();
    const addEdge = (key, t, px, msg, kind) => {
      const g = edge.get(key) || { n: 0, worst: 0, t: null, msg, kind };
      g.n++; if (px > g.worst) { g.worst = px; g.t = t; }
      edge.set(key, g);
    };
    texts.forEach((t, i) => {
      if (t.clip) {
        const r = state.panels[t.panel].rect;
        const out = Math.max(r.x - t.x0, t.x1 - (r.x + r.w), r.y - t.y0, t.y1 - (r.y + r.h));
        if (out > TOL) addEdge(`clip|${t.panel}`, t, out, "is cut off at the edge of its panel", "panel-edge");
        return;
      }
      const out = Math.max(-t.x0, t.x1 - W, -t.y0, t.y1 - H);
      if (out > TOL) addEdge(`fig|${t.role}|${t.panel}`, t, out, "runs past the edge of the figure", "figure-edge");
      for (const [qi, q] of visiblePanels()) {
        if (qi === t.panel && t.role !== "legend") continue;
        const r = q.rect;
        const ow = Math.min(t.x1, r.x + r.w) - Math.max(t.x0, r.x), oh = Math.min(t.y1, r.y + r.h) - Math.max(t.y0, r.y);
        if (ow > TOL && oh > TOL) addEdge(`into|${t.role}|${t.panel}|${qi}`, t, Math.min(ow, oh), `runs into the plot area of ${letter(qi)}`, "panel-edge");
      }
    });
    for (const g of edge.values()) {
      findings.push({
        kind: g.kind, panel: letter(g.t.panel), px: Math.round(g.worst), pairs: g.n,
        where: { x: Math.round((g.t.x0 + g.t.x1) / 2), y: Math.round((g.t.y0 + g.t.y1) / 2) },
        message: `${letter(g.t.panel)}: ${FIT_ROLE[g.t.role]} ${g.msg} ("${g.t.text}", by ${Math.round(g.worst)} px${g.n > 1 ? `; ${g.n} labels` : ""}).`,
      });
    }

    // 3. text that was cut short with an ellipsis
    const cutSeen = new Set();
    for (const t of texts) {
      if (!t.truncated) continue;
      const ck = `${t.role}|${t.panel}|${t.full === null ? t.text : t.full}`;
      if (cutSeen.has(ck)) continue;
      cutSeen.add(ck);
      findings.push({
        kind: "cut-short", panel: letter(t.panel), px: 0, pairs: 1, where: { x: Math.round(t.x0), y: Math.round(t.y0) },
        message: t.full === null
          ? `${letter(t.panel)}: ${FIT_ROLE[t.role]} was already cut short with "…" when the figure was made ("${t.text}"); the full text is not stored, so re-run the figure script with the current code.`
          : `${letter(t.panel)}: ${FIT_ROLE[t.role]} is cut short with "…" (shows "${t.text}", full text "${t.full}").`,
      });
    }

    // Labels side by side with less than 3 px between them (values in neighbouring
    // heat-map cells that read as one string). Counted, not judged: relayout()
    // uses the count to prefer a drawing width where they stand apart.
    let tight = 0;
    const annT = texts.filter(t => t.role === "annotation");
    if (annT.length <= 400) {
      for (let i = 0; i < annT.length; i++) for (let j = i + 1; j < annT.length; j++) {
        const a = annT[i], b = annT[j];
        if (a.panel !== b.panel) continue;
        const vo = Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0);
        if (vo < 0.5 * Math.min(a.y1 - a.y0, b.y1 - b.y0)) continue;
        const gap = Math.max(a.x0, b.x0) - Math.min(a.x1, b.x1);
        if (gap < 3 && gap > -4) tight++;
      }
    }
    // The drawing is shown smaller in a narrow frame; relayout() never lets the
    // viewer's own 10 px text fall under MIN_TEXT_PX on screen. Reported, not judged.
    const sized = texts.filter(t => t.fpx > 0 && String(t.text).trim());
    const minPx = sized.length ? Math.min(...sized.map(t => t.fpx)) * state.scale : 0;

    // 4. a label inside the plot sits on a mark it does not belong to
    const over = new Map();
    for (const t of texts) {
      if (t.role !== "annotation") continue;
      const marks = fit.marks.filter(mk => mk.panel === t.panel);
      const own = ownerMark(t, marks);
      for (const mk of marks) {
        if (mk === own) continue;
        const d = markDepth(mk, t);
        if (d <= TOL) continue;
        const key = `${t.panel}|${mk.kind}`;
        const g = over.get(key) || { n: new Set(), worst: 0, t: null, kind: mk.kind };
        g.n.add(t); if (d > g.worst) { g.worst = d; g.t = t; }
        over.set(key, g);
      }
    }
    // 4b. a label moved so far that it no longer sits beside the mark it names
    const farSeen = new Set();
    for (const t of texts) {
      if (t.role !== "annotation" || !t.orig) continue;
      const blk = t.block || null;
      if (farSeen.has(blk || t)) continue;
      farSeen.add(blk || t);
      const own = ownerMark(t, fit.marks.filter(mk => mk.panel === t.panel));   // nearest to where the script put it
      if (!own) continue;
      const ob = markBox(own), now = blk ? annBox(blk, blk.dx, blk.dy) : t;
      const g0 = boxGap(t.orig, ob), g1 = boxGap(now, ob);
      if (g1 <= g0 + farReach(t.orig)) continue;
      findings.push({
        kind: "label-far", panel: letter(t.panel), px: Math.round(g1 - g0), pairs: 1,
        where: { x: Math.round((now.x0 + now.x1) / 2), y: Math.round((now.y0 + now.y1) / 2) },
        message: `${letter(t.panel)}: label inside the plot was moved ${Math.round(g1 - g0)} px further from the mark it names ("${blk ? blk.lines.join(" ") : t.text}"); a reader may not tie the two together.`,
      });
    }
    const MARK_WORD = { refline: "a reference line", line: "a line of another item", point: "a point of another item" };
    for (const g of over.values()) {
      findings.push({
        kind: "label-over-mark", panel: letter(g.t.panel), px: Math.round(g.worst), pairs: g.n.size,
        where: { x: Math.round((g.t.x0 + g.t.x1) / 2), y: Math.round((g.t.y0 + g.t.y1) / 2) },
        message: `${letter(g.t.panel)}: label inside the plot crosses ${MARK_WORD[g.kind]} ("${g.t.text}", by ${Math.round(g.worst)} px${g.n.size > 1 ? `; ${g.n.size} labels` : ""}).`,
      });
    }

    // 5. several colours and no legend for them in the picture
    const drawn = fit.legend ? fit.legend.colours : {};
    for (const [pi, p] of visiblePanels()) {
      const cols = panelDataColours(p);
      if (cols.size < 2) continue;
      const have = new Set(drawn[pi] || []);
      const missing = [...cols].filter(c => !have.has(c));
      if (!missing.length) continue;
      const named = panelLegendEntries(p).length;
      findings.push({
        kind: "no-legend", panel: letter(pi), px: 0, pairs: missing.length, where: { x: Math.round(p.rect.x), y: Math.round(p.rect.y) },
        message: `${letter(pi)}: ${cols.size} colours are used and ${missing.length === cols.size ? "the picture has no legend for them" : `${missing.length} of them (${missing.join(", ")}) ${missing.length > 1 ? "are" : "is"} not in the legend`}`
          + (named || have.size ? "." : (cols.size > 12
            ? "; this looks like a colour scale, which needs a colour bar, and the figure data carries none."
            : "; the figure data names no series for them, so the figure script must name them.")),
      });
    }
    // 6. a label printed on a bar or cell in a colour that hardly stands out from it
    //    (contrast under 3, measured on the colour actually drawn, in either theme)
    const lowBy = new Map();
    for (const c of fit.lowContrast) {
      const g = lowBy.get(c.panel) || { n: 0, worst: null };
      g.n++; if (!g.worst || c.contrast < g.worst.contrast) g.worst = c;
      lowBy.set(c.panel, g);
    }
    for (const [pi, g] of lowBy) {
      const w = g.worst, cr = Math.round(w.contrast * 10) / 10;
      findings.push({
        kind: "low-contrast", panel: letter(pi), px: 0, pairs: g.n, where: { x: w.x, y: w.y }, contrast: cr,
        message: `${letter(pi)}: label printed on a bar can hardly be read: its colour ${w.ink} on the bar ${w.bar} has contrast ${cr.toFixed(1)} (under ${LOW_CONTRAST}) ("${w.text}"${g.n > 1 ? `; ${g.n} labels` : ""}).`,
      });
    }
    // 7. a value left inside its bar whose digits are too small to read at this size
    const smallBy = new Map();
    for (const c of fit.smallInBar) {
      const g = smallBy.get(c.panel) || { n: 0, worst: null };
      g.n++; if (!g.worst || c.px < g.worst.px) g.worst = c;
      smallBy.set(c.panel, g);
    }
    for (const [pi, g] of smallBy) {
      const w = g.worst;
      findings.push({
        kind: "small-in-bar", panel: letter(pi), px: Math.round(w.px * 10) / 10, pairs: g.n, where: { x: w.x, y: w.y },
        message: `${letter(pi)}: value printed inside a bar is too small to read at this size: its digits are ${w.px.toFixed(1)} px tall on screen (under ${MIN_BAR_DIGIT_PX}) and there was no clear spot beyond the bar end ("${w.text}"${g.n > 1 ? `; ${g.n} values` : ""}).`,
      });
    }
    // 8. a value printed in a heat-map cell whose digits are too small to read at this size
    //    (reported only: a value in a cell is never moved out of it)
    const cellBy = new Map();
    for (const c of fit.smallInCell) {
      const g = cellBy.get(c.panel) || { n: 0, worst: null };
      g.n++; if (!g.worst || c.px < g.worst.px) g.worst = c;
      cellBy.set(c.panel, g);
    }
    for (const [pi, g] of cellBy) {
      const w = g.worst;
      findings.push({
        kind: "small-in-cell", panel: letter(pi), px: Math.round(w.px * 10) / 10, pairs: g.n, where: { x: w.x, y: w.y },
        message: `${letter(pi)}: value printed in a heat-map cell is too small to read at this size: its digits are ${w.px.toFixed(1)} px tall on screen (under ${MIN_BAR_DIGIT_PX}); it stays in its cell ("${w.text}"${g.n > 1 ? `; ${g.n} values` : ""}).`,
      });
    }
    for (const [pi, n] of Object.entries(fit.markCount)) {
      if (n > FIT_MAX_MARKS_PER_PANEL) fit.notes.push(`${letter(Number(pi))}: ${n} marks; only the first ${FIT_MAX_MARKS_PER_PANEL} were compared with labels.`);
    }
    // Labels printed on bars are counted, not judged: authors often put them
    // there on purpose. The count tells a reviewer where to look.
    const onBarsByPanel = {};
    let labelsOnBars = 0, barCover = 0;
    for (const t of texts) {
      if (t.role !== "annotation") continue;
      const area = Math.max(1, (t.x1 - t.x0) * (t.y1 - t.y0));
      let cov = 0;
      for (const b of (fit.bars[t.panel] || [])) {
        const w = Math.min(t.x1, b.x1) - Math.max(t.x0, b.x0), h = Math.min(t.y1, b.y1) - Math.max(t.y0, b.y0);
        if (w > 0 && h > 0) cov += w * h;
      }
      // a value moved off its bar because it was too small counts as where the script put it,
      // so a smaller drawing is never preferred for having moved values off their bars
      barCover += t.offBar ? (t.cover0 || 0) : Math.min(1, cov / area);
      if (cov > 0.25 * area) { onBarsByPanel[t.panel] = (onBarsByPanel[t.panel] || 0) + 1; labelsOnBars++; }
    }
    const notes = fit.notes.slice();
    for (const [pi, n] of Object.entries(onBarsByPanel)) {
      notes.push(`${letter(Number(pi))}: ${n} label${n > 1 ? "s are" : " is"} printed on a bar or cell (not judged here; check by eye that ${n > 1 ? "they" : "it"} can be read).`);
    }
    const byKind = {};
    for (const f of findings) byKind[f.kind] = (byKind[f.kind] || 0) + 1;
    return {
      schema: "lab-figure-fit/v1", stem: SCENE.stem, width: W, height: H, theme: state.theme, embedded: isEmbedded,
      scale: Math.round(state.scale * 1000) / 1000, min_text_px: Math.round(minPx * 10) / 10,
      panels: visiblePanels().map(([i, p]) => ({ letter: p.letter, rect: p.rect })),
      texts: texts.length, marks: fit.marks.length, legend: fit.legend ? fit.legend.summary : [],
      findings, counts: byKind, notes, labels_on_bars: labelsOnBars, label_bar_cover: Math.round(barCover * 100) / 100, tight_labels: tight, fixes: FIX,
      label_boxes: texts.filter(t => t.role === "annotation").slice(0, 500)
        .map(t => ({ panel: letter(t.panel), text: t.text, x0: Math.round(t.x0), y0: Math.round(t.y0), x1: Math.round(t.x1), y1: Math.round(t.y1) })),
    };
  }

  // ---- Rendering Engine (HiDPI + Adaptive LOD) ---------------------------
  let rafId = null;
  function requestRender() {
    if (rafId !== null) return;
    rafId = requestAnimationFrame(() => {
      rafId = null;
      renderAll();
    });
  }

  function visiblePanels() {
    if (state.maximizedPanelIdx !== null) return [[state.maximizedPanelIdx, state.panels[state.maximizedPanelIdx]]];
    return state.panels.map((p, i) => [i, p]);
  }

  function renderAll() {
    const W = state.canvasW, H = state.canvasH;
    fitReset();
    ctx.save();
    const k = state.dpr * (state.exporting ? 1 : state.scale);
    ctx.setTransform(k, 0, 0, k, 0, 0);
    ctx.fillStyle = themeColor("--canvas-bg");
    ctx.fillRect(0, 0, W, H);

    const axisColor = themeColor("--axis-color");
    const gridColor = themeColor("--grid-color");
    const textColor = themeColor("--text");
    const accentColor = themeColor("--accent");
    const highlightColor = themeColor("--highlight");
    const pinColor = themeColor("--pin");
    const crosshairColor = themeColor("--crosshair");

    for (const [pIdx, p] of visiblePanels()) {
      const r = p.rect;
      const sx0 = toScale(p.xlim[0], p.xscale), sx1 = toScale(p.xlim[1], p.xscale);
      const sy0 = toScale(p.ylim[0], p.yscale), sy1 = toScale(p.ylim[1], p.yscale);
      const invDx = r.w / ((sx1 - sx0) || 1);
      const invDy = r.h / ((sy1 - sy0) || 1);
      const xMinS = Math.min(sx0, sx1), xMaxS = Math.max(sx0, sx1);
      const yMinS = Math.min(sy0, sy1), yMaxS = Math.max(sy0, sy1);

      // Compute ticks
      const xTicks = p.xticks
        ? p.xticks.pos.map((val, i) => ({ val, label: p.xticks.labels[i] })).filter(t => {
            const s = toScale(t.val, p.xscale); return s >= xMinS - 1e-6 && s <= xMaxS + 1e-6;
          })
        : niceTicks(p.xlim[0], p.xlim[1], Math.max(3, Math.floor(r.w / 85)), p.xscale);
      const yTicks = p.yticks
        ? p.yticks.pos.map((val, i) => ({ val, label: p.yticks.labels[i] })).filter(t => {
            const s = toScale(t.val, p.yscale); return s >= yMinS - 1e-6 && s <= yMaxS + 1e-6;
          })
        : niceTicks(p.ylim[0], p.ylim[1], Math.max(3, Math.floor(r.h / 55)), p.yscale);

      // Subtle gridlines
      ctx.strokeStyle = gridColor;
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (const t of xTicks) {
        const px = Math.round(r.x + (toScale(t.val, p.xscale) - sx0) * invDx) + 0.5;
        ctx.moveTo(px, r.y); ctx.lineTo(px, r.y + r.h);
      }
      for (const t of yTicks) {
        const py = Math.round(r.y + r.h - (toScale(t.val, p.yscale) - sy0) * invDy) + 0.5;
        ctx.moveTo(r.x, py); ctx.lineTo(r.x + r.w, py);
      }
      ctx.stroke();

      // Clip data region
      ctx.save();
      ctx.beginPath();
      ctx.rect(r.x, r.y, r.w, r.h);
      ctx.clip();

      // Reference lines (axhline / axvline)
      for (const rl of p.reflines) {
        ctx.save();
        ctx.strokeStyle = rl.color;
        ctx.globalAlpha = rl.alpha;
        ctx.lineWidth = rl.lw;
        if (rl.ls === "dashed") ctx.setLineDash([5, 4]);
        else if (rl.ls === "dotted") ctx.setLineDash([2, 3]);
        else if (rl.ls === "dashdot") ctx.setLineDash([6, 3, 2, 3]);
        ctx.beginPath();
        if (rl.orient === "h") {
          const py = r.y + r.h - (toScale(rl.value, p.yscale) - sy0) * invDy;
          ctx.moveTo(r.x, py); ctx.lineTo(r.x + r.w, py);
          if (py >= r.y && py <= r.y + r.h) recMark("refline", pIdx, r.x, py, r.x + r.w, py, rl.lw / 2);
        } else {
          const px = r.x + (toScale(rl.value, p.xscale) - sx0) * invDx;
          ctx.moveTo(px, r.y); ctx.lineTo(px, r.y + r.h);
          if (px >= r.x && px <= r.x + r.w) recMark("refline", pIdx, px, r.y, px, r.y + r.h, rl.lw / 2);
        }
        ctx.stroke();
        ctx.restore();
      }

      // Draw each layer
      for (let li = 0; li < p.layers.length; li++) {
        const l = p.layers[li];
        if (l.label && state.hiddenSeries.has(l.label)) continue;

        if (l.type === "heatmap") {
          const e = l.extent; // [xmin, xmax, ymin, ymax]
          const xA = r.x + (toScale(e[0], p.xscale) - sx0) * invDx;
          const xB = r.x + (toScale(e[1], p.xscale) - sx0) * invDx;
          const yA = r.y + r.h - (toScale(e[2], p.yscale) - sy0) * invDy;
          const yB = r.y + r.h - (toScale(e[3], p.yscale) - sy0) * invDy;
          const dx0 = Math.min(xA, xB), dw = Math.abs(xB - xA);
          const dy0 = Math.min(yA, yB), dh = Math.abs(yB - yA);
          ctx.save();
          ctx.imageSmoothingEnabled = false;
          if (l.origin === "lower") {
            ctx.translate(dx0, dy0 + dh);
            ctx.scale(1, -1);
            ctx.drawImage(l.offscreen, 0, 0, dw, dh);
          } else {
            ctx.drawImage(l.offscreen, dx0, dy0, dw, dh);
          }
          ctx.restore();
        } else if (l.type === "polygon") {
          ctx.save();
          for (const poly of l.polygons) {
            const pxArr = poly[0], pyArr = poly[1];
            ctx.beginPath();
            for (let k = 0; k < pxArr.length; k++) {
              const px = r.x + (toScale(pxArr[k], p.xscale) - sx0) * invDx;
              const py = r.y + r.h - (toScale(pyArr[k], p.yscale) - sy0) * invDy;
              if (k === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
            }
            ctx.closePath();
            if (l.fill_alpha > 0) {
              ctx.fillStyle = l.fill;
              ctx.globalAlpha = l.fill_alpha;
              ctx.fill();
            }
            if (l.stroke_alpha > 0) {
              ctx.strokeStyle = l.stroke;
              ctx.globalAlpha = l.stroke_alpha;
              ctx.lineWidth = 1;
              ctx.stroke();
            }
          }
          ctx.restore();
        } else if (l.type === "bar") {
          for (let bi = 0; bi < l.bars.length; bi++) {
            const b = l.bars[bi];
            const px0 = r.x + (toScale(b.x, p.xscale) - sx0) * invDx;
            const px1 = r.x + (toScale(b.x + b.w, p.xscale) - sx0) * invDx;
            const py0 = r.y + r.h - (toScale(b.y, p.yscale) - sy0) * invDy;
            const py1 = r.y + r.h - (toScale(b.y + b.h, p.yscale) - sy0) * invDy;
            const rx = Math.min(px0, px1), ry = Math.min(py0, py1);
            const rw = Math.max(1, Math.abs(px1 - px0)), rh = Math.max(1, Math.abs(py1 - py0));
            const pb = fit.bars[pIdx] || (fit.bars[pIdx] = []);
            // a heat-map cell is drawn as a bar too; a value in a cell stays in its cell
            const cell = !!l.color_scale || !!(b.meta && b.meta.x_category != null && b.meta.y_category != null);
            if (pb.length < FIT_MAX_MARKS_PER_PANEL) pb.push({ x0: rx, x1: rx + rw, y0: ry, y1: ry + rh, fill: b.fill, alpha: b.alpha, cell });
            ctx.save();
            ctx.fillStyle = b.fill;
            ctx.globalAlpha = b.alpha;
            ctx.fillRect(rx, ry, rw, rh);
            if (b.stroke_alpha > 0) {
              ctx.strokeStyle = b.stroke;
              ctx.globalAlpha = b.stroke_alpha;
              ctx.lineWidth = 1;
              ctx.strokeRect(rx, ry, rw, rh);
            }
            ctx.restore();
          }
        } else if (l.type === "line") {
          const sx = l.sx, sy = l.sy, n = l.n;
          ctx.save();
          ctx.strokeStyle = l.color;
          ctx.fillStyle = l.color;
          ctx.globalAlpha = l.alpha;
          ctx.lineWidth = l.lw;
          if (l.ls === "dashed") ctx.setLineDash([6, 4]);
          else if (l.ls === "dotted") ctx.setLineDash([2, 3]);
          else if (l.ls === "dashdot") ctx.setLineDash([6, 3, 2, 3]);
          if (l.ls !== "none" && n > 1) {
            ctx.beginPath();
            const stride = (state.interacting && n > SCENE.lod_threshold) ? Math.max(1, Math.floor(n / 15000)) : 1;
            for (let i = 0; i < n; i += stride) {
              const px = r.x + (sx[i] - sx0) * invDx;
              const py = r.y + r.h - (sy[i] - sy0) * invDy;
              if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
            }
            ctx.stroke();
            if (n <= 400) {
              for (let i = 1; i < n; i++) {
                recMark("line", pIdx, r.x + (sx[i - 1] - sx0) * invDx, r.y + r.h - (sy[i - 1] - sy0) * invDy,
                  r.x + (sx[i] - sx0) * invDx, r.y + r.h - (sy[i] - sy0) * invDy, l.lw / 2, li);
              }
            }
          }
          if (l.marker !== "none" && n <= 20000) {
            ctx.setLineDash([]);
            const rad = Math.max(2, Math.min(6, l.ms * 0.55));
            for (let i = 0; i < n; i++) {
              const px = r.x + (sx[i] - sx0) * invDx;
              const py = r.y + r.h - (sy[i] - sy0) * invDy;
              if (px < r.x - 6 || px > r.x + r.w + 6 || py < r.y - 6 || py > r.y + r.h + 6) continue;
              ctx.beginPath();
              ctx.arc(px, py, rad, 0, Math.PI * 2);
              ctx.fill();
            }
          }
          ctx.restore();
        } else if (l.type === "scatter") {
          const sx = l.sx, sy = l.sy, n = l.n;
          const stride = (state.interacting && n > SCENE.lod_threshold)
            ? Math.max(1, Math.floor(n / 20000))
            : 1;
          const singleR = l.radius.mode === "single" ? l.radius.r : null;
          const radii = l.radii;
          const origXSpan = Math.abs(toScale(p.origXlim[1], p.xscale) - toScale(p.origXlim[0], p.xscale)) || 1;
          const zoomLevel = origXSpan / (Math.abs(sx1 - sx0) || 1);
          const fastRect = n > 15000 && zoomLevel < 3.0 && (singleR === null || singleR <= 3.2) && !l.hollow;
          ctx.save();
          ctx.globalAlpha = l.color.alpha ?? 0.85;

          if (l.color.mode === "single") {
            ctx.fillStyle = l.color.hex;
            ctx.strokeStyle = l.color.hex;
            if (fastRect) {
              const d = (singleR || 2.2) * 1.75;
              const half = d * 0.5;
              for (let i = 0; i < n; i += stride) {
                const vx = sx[i], vy = sy[i];
                if (vx < xMinS || vx > xMaxS || vy < yMinS || vy > yMaxS) continue;
                const px = r.x + (vx - sx0) * invDx;
                const py = r.y + r.h - (vy - sy0) * invDy;
                ctx.fillRect(px - half, py - half, d, d);
              }
            } else {
              ctx.beginPath();
              for (let i = 0; i < n; i += stride) {
                const vx = sx[i], vy = sy[i];
                if (vx < xMinS || vx > xMaxS || vy < yMinS || vy > yMaxS) continue;
                const px = r.x + (vx - sx0) * invDx;
                const py = r.y + r.h - (vy - sy0) * invDy;
                const rad = singleR !== null ? singleR : radii[i];
                ctx.moveTo(px + rad, py);
                ctx.arc(px, py, rad, 0, Math.PI * 2);
              }
              if (l.hollow) { ctx.lineWidth = 1.2; ctx.stroke(); } else { ctx.fill(); }
            }
          } else {
            // Palette-batched rendering: minimizes fillStyle switches!
            const pal = l.color.palette;
            const cIdx = l.colorIdx;
            if (pal.length <= 32) {
              for (let ci = 0; ci < pal.length; ci++) {
                ctx.fillStyle = pal[ci];
                ctx.strokeStyle = pal[ci];
                if (fastRect) {
                  const d = (singleR || 2.2) * 1.75;
                  const half = d * 0.5;
                  for (let i = 0; i < n; i += stride) {
                    if (cIdx[i] !== ci) continue;
                    const vx = sx[i], vy = sy[i];
                    if (vx < xMinS || vx > xMaxS || vy < yMinS || vy > yMaxS) continue;
                    ctx.fillRect(r.x + (vx - sx0) * invDx - half, r.y + r.h - (vy - sy0) * invDy - half, d, d);
                  }
                } else {
                  ctx.beginPath();
                  for (let i = 0; i < n; i += stride) {
                    if (cIdx[i] !== ci) continue;
                    const vx = sx[i], vy = sy[i];
                    if (vx < xMinS || vx > xMaxS || vy < yMinS || vy > yMaxS) continue;
                    const px = r.x + (vx - sx0) * invDx;
                    const py = r.y + r.h - (vy - sy0) * invDy;
                    const rad = singleR !== null ? singleR : radii[i];
                    ctx.moveTo(px + rad, py);
                    ctx.arc(px, py, rad, 0, Math.PI * 2);
                  }
                  if (l.hollow) { ctx.lineWidth = 1.2; ctx.stroke(); } else { ctx.fill(); }
                }
              }
            } else {
              // Continuous colormap (many colors)
              let lastCi = -1;
              const d = (singleR || 2.4) * 1.85;
              const half = d * 0.5;
              for (let i = 0; i < n; i += stride) {
                const vx = sx[i], vy = sy[i];
                if (vx < xMinS || vx > xMaxS || vy < yMinS || vy > yMaxS) continue;
                const ci = cIdx[i];
                if (ci !== lastCi) { ctx.fillStyle = pal[ci]; lastCi = ci; }
                const px = r.x + (vx - sx0) * invDx;
                const py = r.y + r.h - (vy - sy0) * invDy;
                if (fastRect) {
                  ctx.fillRect(px - half, py - half, d, d);
                } else {
                  const rad = singleR !== null ? singleR : radii[i];
                  ctx.beginPath();
                  ctx.arc(px, py, rad, 0, Math.PI * 2);
                  ctx.fill();
                }
              }
            }
          }
          ctx.restore();
          if (n <= FIT_MAX_MARKS_PER_PANEL) {
            for (let i = 0; i < n; i++) {
              const vx = sx[i], vy = sy[i];
              if (vx < xMinS || vx > xMaxS || vy < yMinS || vy > yMaxS) continue;
              const px = r.x + (vx - sx0) * invDx, py = r.y + r.h - (vy - sy0) * invDy;
              recMark("point", pIdx, px, py, px, py, singleR !== null ? singleR : radii[i], li);
            }
          } else {
            fit.markCount[pIdx] = (fit.markCount[pIdx] || 0) + n;
          }
        }
      }

      // Draw panel text annotations: measure, move the ones that collide, then draw
      const ann = [];
      for (const t of p.texts) {
        let px, py;
        if (t.coord === "axes") {
          px = r.x + t.x * r.w;
          py = r.y + (1 - t.y) * r.h;
        } else {
          const svx = toScale(t.x, p.xscale), svy = toScale(t.y, p.yscale);
          if (svx < xMinS || svx > xMaxS || svy < yMinS || svy > yMaxS) continue;
          px = r.x + (svx - sx0) * invDx;
          py = r.y + r.h - (svy - sy0) * invDy;
        }
        const fontPx = Math.max(10, Math.min(16, Math.round(t.size * 1.45)));
        const a = {
          t, px, py, dx: 0, dy: 0, lh: Math.round(fontPx * 1.2),
          font: `${t.italic ? "italic " : ""}${t.bold ? "700 " : ""}${fontPx}px Arial, Helvetica, sans-serif`,
          align: t.ha === "right" ? "right" : (t.ha === "center" ? "center" : "left"),
          baseline: t.va === "top" ? "top" : (t.va === "bottom" ? "bottom" : "middle"),
        };
        // Line breaks written by the author are kept. A one-line label wider
        // than its panel is broken first where older figures stored " · " for a
        // line break, then between words.
        a.lines = String(t.text).split("\n");
        a.rot = Math.abs((Number(t.angle) || 0) - 90) < 1;
        // an upright label starts a little clear of the bar end or point it is anchored to
        if (a.rot) a.py += a.align === "left" ? -3 : (a.align === "right" ? 3 : 0);
        if (FIX && !a.rot && a.lines.length === 1 && textW(a.lines[0], a.font) > r.w - 8) {
          a.lines = a.lines[0].split(" · ").flatMap(part => wrapText(part, a.font, Math.max(40, r.w - 8), 1e9).lines);
        }
        ctx.save();
        ctx.font = a.font;
        ctx.textBaseline = a.lines.length > 1 ? "middle" : a.baseline;
        const m = ctx.measureText(a.lines[0]);
        // the height of a digit on the drawing: 0.716 of the font size in Arial and Helvetica
        // (taken from the font size, not measured: browsers round glyph bounds to whole pixels)
        a.digit = DIGIT_EM * fontPx;
        a.w = Math.max(...a.lines.map(ln => textW(ln, a.font)));
        if (a.lines.length > 1) {
          const hTot = a.lines.length * a.lh;
          a.asc = a.baseline === "top" ? 0 : (a.baseline === "bottom" ? hTot : hTot / 2);
          a.desc = hTot - a.asc;
        } else {
          a.asc = Number.isFinite(m.actualBoundingBoxAscent) ? m.actualBoundingBoxAscent : 9;
          a.desc = Number.isFinite(m.actualBoundingBoxDescent) ? m.actualBoundingBoxDescent : 3;
        }
        ctx.restore();
        ann.push(a);
      }
      if (FIX) {
        const nMoved = placeAnnotations(ann, pIdx, r);
        if (nMoved) fit.notes.push(`Panel ${p.letter}: ${nMoved} label${nMoved > 1 ? "s" : ""} inside the plot moved to clear other marks or labels.`);
        const nOff = ann.filter(a => a.offBar).length;
        if (nOff) fit.notes.push(`Panel ${p.letter}: ${nOff} value${nOff > 1 ? "s" : ""} too small to read inside ${nOff > 1 ? "their bars" : "its bar"} at this size ${nOff > 1 ? "were" : "was"} put just beyond the bar end.`);
      }
      for (const a of ann) {
        ctx.save();
        ctx.font = a.font;
        // In the dark theme labels take the theme's text colour, except a label printed
        // on a bar: its own colour was chosen to be read on that bar, which keeps its fill.
        let ink = a.t.color;
        const bx = annBox(a, a.dx, a.dy);
        let cov = 0, under = null, most = 0;
        for (const b of (fit.bars[pIdx] || [])) {
          const w = Math.min(bx.x1, b.x1) - Math.max(bx.x0, b.x0), h = Math.min(bx.y1, b.y1) - Math.max(bx.y0, b.y0);
          if (w > 0 && h > 0) { cov += w * h; if (w * h > most) { most = w * h; under = b; } }
        }
        const onBar = cov >= 0.35 * (bx.x1 - bx.x0) * (bx.y1 - bx.y0);   // a label taller than its thin bar is still on it
        // The bar as the reader sees it: see-through bars are blended with the background.
        const bg = rgb01(themeColor("--canvas-bg")), bar = onBar && under && under.fill ? rgb01(under.fill) : null;
        const al = bar && Number.isFinite(under.alpha) ? under.alpha : 1;
        const seen = bar && bg ? bar.map((u, i) => u * al + bg[i] * (1 - al)) : null;
        if (state.theme === "dark") {
          if (!onBar) ink = textColor;
          else if (seen && rgb01(ink) && contrastRatio(rgb01(ink), seen) < LOW_CONTRAST) {
            // The bar is see-through over the dark background, so it is darker than in
            // the light theme: when the label's own colour no longer stands out from
            // it (contrast under 3), white or near-black is used, whichever reads better.
            const white = [1, 1, 1], dark = rgb01("#0f172a");
            ink = contrastRatio(white, seen) >= contrastRatio(dark, seen) ? "#ffffff" : "#0f172a";
          }
        }
        // a value moved off its bar: its own colour was chosen for that bar
        if (a.offBar) ink = textColor;
        // a value left inside its bar with digits too small to read at this size
        if (onBar && under && !under.cell && a.digit * state.scale < MIN_BAR_DIGIT_PX) {
          fit.smallInBar.push({ panel: pIdx, text: a.lines.join(" "), px: a.digit * state.scale,
                                x: Math.round((bx.x0 + bx.x1) / 2), y: Math.round((bx.y0 + bx.y1) / 2) });
        }
        // a value printed in a heat-map cell stays in its cell at every size; one whose digits
        // are too small to read at this size is reported, never moved (text without digits is not a value)
        if (onBar && under && under.cell && a.digit * state.scale < MIN_BAR_DIGIT_PX && /\d/.test(a.lines.join(" "))) {
          fit.smallInCell.push({ panel: pIdx, text: a.lines.join(" "), px: a.digit * state.scale,
                                 x: Math.round((bx.x0 + bx.x1) / 2), y: Math.round((bx.y0 + bx.y1) / 2) });
        }
        // In either theme, a label on a bar whose colour, as drawn, hardly stands out
        // from that bar is reported (the light theme keeps the colour the script chose).
        if (seen && rgb01(ink)) {
          const c = contrastRatio(rgb01(ink), seen);
          if (c < LOW_CONTRAST) fit.lowContrast.push({ panel: pIdx, text: a.lines.join(" "), contrast: c, ink: hexNorm(ink), bar: hexNorm(under.fill),
                                                       x: Math.round((bx.x0 + bx.x1) / 2), y: Math.round((bx.y0 + bx.y1) / 2) });
        }
        ctx.fillStyle = ink;
        ctx.globalAlpha = a.t.alpha;
        ctx.textAlign = a.align;
        const x = a.px + a.dx, y = a.py + a.dy;
        if (a.rot) {
          ctx.translate(x, y);
          ctx.rotate(-Math.PI / 2);
          ctx.textBaseline = "middle";
          const one = a.lines.length === 1;
          if (one) ctx.textBaseline = a.baseline;
          a.lines.forEach((ln, k) => {
            const v = one ? 0 : -a.asc + (k + 0.5) * a.lh;
            ctx.fillText(ln, 0, v);
            const extra = { clip: true, angle: -Math.PI / 2 };
            if (a.orig) extra.orig = a.orig;
            if (a.offBar) { extra.offBar = true; extra.cover0 = a.cover0; }
            if (!one) extra.block = a;
            recText("annotation", pIdx, ln, x + v, y, extra);
          });
        } else if (a.lines.length === 1) {
          ctx.textBaseline = a.baseline;
          ctx.fillText(a.lines[0], x, y);
          recText("annotation", pIdx, a.lines[0], x, y, { clip: true, ...(a.orig ? { orig: a.orig } : {}), ...(a.offBar ? { offBar: true, cover0: a.cover0 } : {}) });
        } else {
          ctx.textBaseline = "middle";
          a.lines.forEach((ln, k) => {
            const ly = y - a.asc + (k + 0.5) * a.lh;
            ctx.fillText(ln, x, ly);
            recText("annotation", pIdx, ln, x, ly, { clip: true, block: a, ...(a.orig ? { orig: a.orig } : {}), ...(a.offBar ? { offBar: true, cover0: a.cover0 } : {}) });
          });
        }
        ctx.restore();
      }

      // Highlight linked cross-panel / cross-figure matches (adaptive opacity for dense clusters)
      if (state.linkedMatches.length > 0) {
        ctx.save();
        let panelPts = 0;
        for (const m of state.linkedMatches) {
          if (m.panelIdx === pIdx && (m.kind === "scatter" || m.kind === "line")) panelPts++;
        }
        const denseLink = panelPts > 400;
        // strong marks in the chosen panel (or everywhere when none was chosen), fainter elsewhere
        // (also everywhere when the name is nowhere in the chosen panel, so no mark is lost)
        const strong = state.markPanel === null || state.markPanel === pIdx || chosenPanelMark() === "none";
        let drawnRings = 0, drawnAny = false;
        const maxRings = denseLink ? 1500 : 4000;
        const step = denseLink && panelPts > maxRings ? Math.max(1, Math.floor(panelPts / maxRings)) : 1;
        let seenPt = 0;
        for (const m of state.linkedMatches) {
          if (m.panelIdx !== pIdx) continue;
          const l = p.layers[m.layerIdx];
          if (!l || (l.label && state.hiddenSeries.has(l.label))) continue;
          if (m.kind === "scatter" || m.kind === "line") {
            if ((seenPt++ % step) !== 0) continue;
            if (drawnRings >= maxRings) continue;
            const px = r.x + (l.sx[m.idx] - sx0) * invDx;
            const py = r.y + r.h - (l.sy[m.idx] - sy0) * invDy;
            if (px < r.x - 10 || px > r.x + r.w + 10 || py < r.y - 10 || py > r.y + r.h + 10) continue;
            strokeMark(() => { ctx.beginPath(); ctx.arc(px, py, denseLink ? 3.5 : 5.5, 0, Math.PI * 2); ctx.stroke(); },
              strong, denseLink ? 1.25 : 2.1, denseLink);
            drawnRings++; drawnAny = true;
          } else if (m.kind === "bar") {
            const b = l.bars[m.idx];
            if (!b) continue;
            const bx0 = r.x + (toScale(b.x, p.xscale) - sx0) * invDx;
            const bx1 = r.x + (toScale(b.x + b.w, p.xscale) - sx0) * invDx;
            const by0 = r.y + r.h - (toScale(b.y, p.yscale) - sy0) * invDy;
            const by1 = r.y + r.h - (toScale(b.y + b.h, p.yscale) - sy0) * invDy;
            strokeMark(() => ctx.strokeRect(Math.min(bx0, bx1), Math.min(by0, by1), Math.abs(bx1 - bx0), Math.abs(by1 - by0)), strong, 2.8);
            drawnAny = true;
          } else if (m.kind === "heatmap_row" || m.kind === "heatmap_col") {
            const e = l.extent;
            const xA = r.x + (toScale(e[0], p.xscale) - sx0) * invDx;
            const xB = r.x + (toScale(e[1], p.xscale) - sx0) * invDx;
            const yA = r.y + r.h - (toScale(e[2], p.yscale) - sy0) * invDy;
            const yB = r.y + r.h - (toScale(e[3], p.yscale) - sy0) * invDy;
            const dx0 = Math.min(xA, xB), dw = Math.abs(xB - xA);
            const dy0 = Math.min(yA, yB), dh = Math.abs(yB - yA);
            if (m.kind === "heatmap_row") {
              const rowH = dh / Math.max(1, l.rows);
              const ry = l.origin === "lower" ? (dy0 + dh - (m.idx + 1) * rowH) : (dy0 + m.idx * rowH);
              strokeMark(() => ctx.strokeRect(dx0 + 1, ry + 1, Math.max(2, dw - 2), Math.max(2, rowH - 2)), strong, 2.6);
            } else {
              const colW = dw / Math.max(1, l.cols);
              const cx = dx0 + m.idx * colW;
              strokeMark(() => ctx.strokeRect(cx + 1, dy0 + 1, Math.max(2, colW - 2), Math.max(2, dh - 2)), strong, 2.6);
            }
            drawnAny = true;
          }
        }
        ctx.restore();
      }

      // Draw persistent brushed selection rectangle
      if (state.brushBoxData && state.brushBoxData.panelIdx === pIdx) {
        const bd = state.brushBoxData;
        const bx0 = r.x + (toScale(bd.x0, p.xscale) - sx0) * invDx;
        const bx1 = r.x + (toScale(bd.x1, p.xscale) - sx0) * invDx;
        const by0 = r.y + r.h - (toScale(bd.y0, p.yscale) - sy0) * invDy;
        const by1 = r.y + r.h - (toScale(bd.y1, p.yscale) - sy0) * invDy;
        ctx.save();
        ctx.fillStyle = "rgba(0, 158, 115, 0.10)";
        ctx.strokeStyle = pinColor;
        ctx.lineWidth = 1.6;
        ctx.setLineDash([5, 3]);
        ctx.fillRect(Math.min(bx0, bx1), Math.min(by0, by1), Math.abs(bx1 - bx0), Math.abs(by1 - by0));
        ctx.strokeRect(Math.min(bx0, bx1), Math.min(by0, by1), Math.abs(bx1 - bx0), Math.abs(by1 - by0));
        ctx.restore();
      }

      // Highlight search matches
      if (state.searchMatches.length > 0) {
        ctx.save();
        ctx.strokeStyle = highlightColor;
        ctx.lineWidth = 2;
        for (const m of state.searchMatches) {
          if (m.panelIdx !== pIdx) continue;
          const l = p.layers[m.layerIdx];
          if (!l || l.label && state.hiddenSeries.has(l.label)) continue;
          const px = r.x + (l.sx[m.pointIdx] - sx0) * invDx;
          const py = r.y + r.h - (l.sy[m.pointIdx] - sy0) * invDy;
          if (px < r.x - 10 || px > r.x + r.w + 10 || py < r.y - 10 || py > r.y + r.h + 10) continue;
          ctx.beginPath();
          ctx.arc(px, py, 6.5, 0, Math.PI * 2);
          ctx.stroke();
        }
        ctx.restore();
      }

      // Highlight pinned points
      for (const pin of state.pins) {
        if (pin.panelIdx !== pIdx) continue;
        const px = r.x + (toScale(pin.x, p.xscale) - sx0) * invDx;
        const py = r.y + r.h - (toScale(pin.y, p.yscale) - sy0) * invDy;
        if (px < r.x - 10 || px > r.x + r.w + 10 || py < r.y - 10 || py > r.y + r.h + 10) continue;
        ctx.save();
        ctx.strokeStyle = pinColor;
        ctx.lineWidth = 2.2;
        ctx.beginPath();
        ctx.arc(px, py, 7, 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      }

      // Highlight hovered & selected datum with crosshair
      const drawFocus = (item, isSelected) => {
        if (!item || item.panelIdx !== pIdx) return;
        const px = r.x + (toScale(item.x, p.xscale) - sx0) * invDx;
        const py = r.y + r.h - (toScale(item.y, p.yscale) - sy0) * invDy;
        if (px < r.x - 10 || px > r.x + r.w + 10 || py < r.y - 10 || py > r.y + r.h + 10) return;
        ctx.save();
        if (isSelected) {
          ctx.strokeStyle = crosshairColor;
          ctx.lineWidth = 1;
          ctx.setLineDash([4, 3]);
          ctx.beginPath();
          ctx.moveTo(px, r.y); ctx.lineTo(px, r.y + r.h);
          ctx.moveTo(r.x, py); ctx.lineTo(r.x + r.w, py);
          ctx.stroke();
          ctx.setLineDash([]);
        }
        if (item.kind === "bar") {
          const b = p.layers[item.layerIdx].bars[item.pointIdx];
          const bx0 = r.x + (toScale(b.x, p.xscale) - sx0) * invDx;
          const bx1 = r.x + (toScale(b.x + b.w, p.xscale) - sx0) * invDx;
          const by0 = r.y + r.h - (toScale(b.y, p.yscale) - sy0) * invDy;
          const by1 = r.y + r.h - (toScale(b.y + b.h, p.yscale) - sy0) * invDy;
          ctx.strokeStyle = isSelected ? highlightColor : accentColor;
          ctx.lineWidth = 2.4;
          ctx.strokeRect(Math.min(bx0, bx1), Math.min(by0, by1), Math.abs(bx1 - bx0), Math.abs(by1 - by0));
        } else if (item.kind === "heatmap") {
          const l = p.layers[item.layerIdx];
          const e = l.extent;
          const xA = r.x + (toScale(e[0], p.xscale) - sx0) * invDx;
          const xB = r.x + (toScale(e[1], p.xscale) - sx0) * invDx;
          const yA = r.y + r.h - (toScale(e[2], p.yscale) - sy0) * invDy;
          const yB = r.y + r.h - (toScale(e[3], p.yscale) - sy0) * invDy;
          const dx0 = Math.min(xA, xB), dw = Math.abs(xB - xA);
          const dy0 = Math.min(yA, yB), dh = Math.abs(yB - yA);
          const cw = dw / Math.max(1, l.cols), ch = dh / Math.max(1, l.rows);
          const cx = dx0 + item.col * cw;
          const cy = l.origin === "lower" ? (dy0 + dh - (item.row + 1) * ch) : (dy0 + item.row * ch);
          ctx.strokeStyle = isSelected ? highlightColor : textColor;
          ctx.lineWidth = isSelected ? 2.6 : 2.0;
          ctx.strokeRect(cx + 1, cy + 1, Math.max(2, cw - 2), Math.max(2, ch - 2));
        } else {
          ctx.fillStyle = item.color || accentColor;
          ctx.strokeStyle = isSelected ? highlightColor : textColor;
          ctx.lineWidth = isSelected ? 2.6 : 1.8;
          ctx.beginPath();
          ctx.arc(px, py, isSelected ? 6.5 : 5, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
        }
        ctx.restore();
      };
      drawFocus(state.hovered, false);
      drawFocus(state.selected, true);

      // Active Box-Zoom overlay
      if (state.boxRect && state.boxRect.panelIdx === pIdx) {
        const b = state.boxRect;
        ctx.save();
        ctx.fillStyle = themeColor("--accent-soft");
        ctx.strokeStyle = accentColor;
        ctx.lineWidth = 1.4;
        ctx.setLineDash([5, 3]);
        ctx.fillRect(b.x, b.y, b.w, b.h);
        ctx.strokeRect(b.x, b.y, b.w, b.h);
        ctx.restore();
      }

      ctx.restore(); // end clip

      // Draw L-spines (bottom & left) + active panel subtle accent
      const accentSpine = pIdx === state.activePanelIdx && state.panels.length > 1 && !state.exporting;
      ctx.strokeStyle = accentSpine ? accentColor : axisColor;
      ctx.lineWidth = accentSpine ? 1.5 : 1.1;
      ctx.beginPath();
      ctx.moveTo(r.x, r.y); ctx.lineTo(r.x, r.y + r.h); ctx.lineTo(r.x + r.w, r.y + r.h);
      ctx.stroke();

      // Tick marks & labels (plans come from the same functions the layout used)
      ctx.fillStyle = axisColor;
      ctx.strokeStyle = axisColor;
      ctx.lineWidth = 1;
      const xtk = ticksOf(p, r, "x"), ytk = ticksOf(p, r, "y");
      const xtP = xTickPlan(p, r, xtk), ytP = yTickPlan(p, r, ytk);
      ctx.font = xtP.font;
      xtk.forEach((t, i) => {
        if (t.px < r.x - 2 || t.px > r.x + r.w + 2) return;
        ctx.beginPath(); ctx.moveTo(t.px, r.y + r.h); ctx.lineTo(t.px, r.y + r.h + 4); ctx.stroke();
        if (!xtP.show[i]) return;
        if (xtP.mode === "rot") {
          const lab = xtP.labels[i];
          ctx.save();
          ctx.translate(t.px, r.y + r.h + 7);
          ctx.rotate(xtP.angle);
          ctx.textAlign = "right";
          ctx.textBaseline = "middle";
          ctx.fillText(lab, 0, 0);
          recText("xtick", pIdx, lab, t.px, r.y + r.h + 7,
            lab !== t.label ? { angle: xtP.angle, truncated: true, full: t.label }
              : { angle: xtP.angle, truncated: t.srcCut, full: null });
          ctx.restore();
        } else {
          ctx.textAlign = "center";
          ctx.textBaseline = "top";
          const lines = xtP.mode === "wrap" ? xtP.lines[i] : [t.label];
          lines.forEach((ln, k) => {
            ctx.fillText(ln, t.px, r.y + r.h + 6 + k * 13);
            recText("xtick", pIdx, ln, t.px, r.y + r.h + 6 + k * 13, (t.srcCut && k === lines.length - 1) ? { truncated: true, full: null } : null);
          });
        }
      });
      if (p.xticks && xtP.shown < xtP.total) fit.notes.push(`Panel ${p.letter}: ${xtP.shown} of ${xtP.total} x-axis tick labels are drawn (too close together); the rest appear when zoomed in.`);
      const ylP = p.ylabel ? yLabelPlan(p, r) : null;
      const ylBlock = ylP ? 7 + ylP.lines.length * 14 : 0;
      const yMaxW = FIX ? Math.max(30, (p.leftRoom ?? (r.x - 4)) - 7 - ylBlock) : Infinity;
      let yDrawnW = 0;
      ctx.font = ytP.font;
      ctx.textAlign = "right";
      ctx.textBaseline = "middle";
      ytk.forEach((t, i) => {
        if (t.px < r.y - 2 || t.px > r.y + r.h + 2) return;
        ctx.beginPath(); ctx.moveTo(r.x - 4, t.px); ctx.lineTo(r.x, t.px); ctx.stroke();
        if (!ytP.show[i]) return;
        const lab = FIX ? cutText(t.label, ytP.font, yMaxW) : t.label;
        yDrawnW = Math.max(yDrawnW, textW(lab, ytP.font));
        ctx.fillText(lab, r.x - 7, t.px);
        recText("ytick", pIdx, lab, r.x - 7, t.px, lab !== t.label ? { truncated: true, full: t.label } : (t.srcCut ? { truncated: true, full: null } : null));
      });
      if (p.yticks && ytP.shown < ytP.total) fit.notes.push(`Panel ${p.letter}: ${ytP.shown} of ${ytP.total} y-axis tick labels are drawn (too close together); the rest appear when zoomed in.`);

      // Axis labels & panel title
      ctx.fillStyle = textColor;
      if (p.xlabel) {
        const xlP = xLabelPlan(p, r);
        const lh = Math.round(xlP.px * 1.2);
        ctx.font = xlP.font;
        ctx.textAlign = "center";
        ctx.textBaseline = "top";
        xlP.lines.forEach((ln, k) => {
          const y = r.y + r.h + 6 + xtP.h + 4 + k * lh;
          ctx.fillText(ln, r.x + r.w / 2, y);
          recText("xlabel", pIdx, ln, r.x + r.w / 2, y, (xlP.truncated && ln.endsWith("…")) ? { truncated: true, full: xlP.full } : null);
        });
      }
      if (ylP) {
        ctx.font = ylP.font;
        const n = ylP.lines.length;
        const right = FIX ? r.x - 7 - yDrawnW - 7 : r.x - 32;
        ylP.lines.forEach((ln, k) => {
          const cx = right - (n - 1 - k) * 14 - 6;
          ctx.save();
          ctx.translate(cx, r.y + r.h / 2);
          ctx.rotate(-Math.PI / 2);
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.fillText(ln, 0, 0);
          recText("ylabel", pIdx, ln, cx, r.y + r.h / 2,
            (ylP.truncated && ln.endsWith("…")) ? { angle: -Math.PI / 2, truncated: true, full: ylP.full } : { angle: -Math.PI / 2 });
          ctx.restore();
        });
      }
      const ttP = titlePlan(p, r);
      if (ttP) {
        const lh = Math.round(ttP.px * 1.2), n = ttP.lines.length;
        ctx.font = ttP.font;
        ctx.textAlign = "left";
        ctx.textBaseline = "bottom";
        ttP.lines.forEach((ln, k) => {
          const y = r.y - 7 - (n - 1 - k) * lh;
          ctx.fillText(ln, r.x, y);
          recText("title", pIdx, ln, r.x, y, (ttP.truncated && ln.endsWith("…")) ? { truncated: true, full: ttP.full } : null);
        });
      }
    }

    drawMarkFrame();
    drawLegends(textColor);

    // Draw Colorbars (when not maximized)
    if (state.maximizedPanelIdx === null) {
      for (const cb of state.colorbars) {
        const r = cb.rect || (state.panels.length === 1 ? {
          x: state.panels[0].rect.x + state.panels[0].rect.w + 16,
          y: state.panels[0].rect.y,
          w: 14,
          h: state.panels[0].rect.h,
        } : null);
        if (!r) continue;
        const grad = cb.orientation === "vertical"
          ? ctx.createLinearGradient(0, r.y + r.h, 0, r.y)
          : ctx.createLinearGradient(r.x, 0, r.x + r.w, 0);
        cb.ramp.forEach((hex, idx) => grad.addColorStop(idx / Math.max(1, cb.ramp.length - 1), hex));
        ctx.fillStyle = grad;
        ctx.fillRect(r.x, r.y, r.w, r.h);
        ctx.strokeStyle = axisColor;
        ctx.lineWidth = 1;
        ctx.strokeRect(r.x, r.y, r.w, r.h);
        ctx.fillStyle = axisColor;
        ctx.font = "10.5px Arial, Helvetica, sans-serif";
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        ctx.fillText(fmtNum(cb.vmax), r.x + r.w + 5, r.y + 4);
        ctx.fillText(fmtNum(cb.vmin), r.x + r.w + 5, r.y + r.h - 4);
        recText("colorbar", null, fmtNum(cb.vmax), r.x + r.w + 5, r.y + 4);
        recText("colorbar", null, fmtNum(cb.vmin), r.x + r.w + 5, r.y + r.h - 4);
        if (cb.label) {
          ctx.save();
          ctx.translate(r.x + r.w + 36, r.y + r.h / 2);
          ctx.rotate(-Math.PI / 2);
          ctx.textAlign = "center";
          ctx.fillText(cb.label, 0, 0);
          recText("colorbar", null, cb.label, r.x + r.w + 36, r.y + r.h / 2, { angle: -Math.PI / 2 });
          ctx.restore();
        }
      }
    }

    ctx.restore();
    updateZoomBadge();
  }

  function updateZoomBadge() {
    const p = state.panels[state.activePanelIdx];
    if (!p) return;
    const origSpan = Math.abs(toScale(p.origXlim[1], p.xscale) - toScale(p.origXlim[0], p.xscale)) || 1;
    const curSpan = Math.abs(toScale(p.xlim[1], p.xscale) - toScale(p.xlim[0], p.xscale)) || 1;
    const z = origSpan / curSpan;
    statZoomEl.textContent = z >= 10 ? `${Math.round(z)}×` : `${z.toFixed(1)}×`;
    panelTagEl.textContent = `Panel ${p.letter}`;
  }

  // ---- O(1) Hit Testing (Scatter + Line + Bar + Heatmap) ------------------
  function panelAt(mx, my) {
    for (const [idx, p] of visiblePanels()) {
      const r = p.rect;
      if (mx >= r.x && mx <= r.x + r.w && my >= r.y && my <= r.y + r.h) return idx;
    }
    return -1;
  }

  function buildDatumRecord(panelIdx, layerIdx, pointIdx) {
    const p = state.panels[panelIdx];
    const l = p.layers[layerIdx];
    const fields = {};
    let label = "";
    if (l.meta) {
      for (const col of Object.keys(l.meta)) {
        fields[col] = getMetaVal(l.meta, col, pointIdx);
      }
      if (l.label_col && fields[l.label_col] !== undefined && String(fields[l.label_col]).trim() !== "") {
        label = String(fields[l.label_col]);
      }
    }
    let color = l.swatch || l.color?.hex || l.color || "#0072b2";
    if (l.type === "scatter" && l.color.mode === "palette") {
      color = l.color.palette[l.colorIdx[pointIdx]];
    }
    return {
      panelIdx,
      kind: l.type,
      layerIdx,
      pointIdx,
      series: l.label,
      x: l.x[pointIdx],
      y: l.y[pointIdx],
      color,
      label: label || `${l.label} #${pointIdx + 1}`,
      fields,
    };
  }

  function hitTest(mx, my) {
    const pIdx = panelAt(mx, my);
    if (pIdx < 0) return null;
    const p = state.panels[pIdx];
    const r = p.rect;
    const sx0 = toScale(p.xlim[0], p.xscale), sx1 = toScale(p.xlim[1], p.xscale);
    const sy0 = toScale(p.ylim[0], p.yscale), sy1 = toScale(p.ylim[1], p.yscale);
    const invDx = r.w / ((sx1 - sx0) || 1);
    const invDy = r.h / ((sy1 - sy0) || 1);

    // 1. O(1) Spatial Grid hit test for scatter & line points
    if (p.grid) {
      const g = p.grid;
      const radiusPx = 12;
      const sLeft = screenToScaleX(p, mx - radiusPx);
      const sRight = screenToScaleX(p, mx + radiusPx);
      const sTop = screenToScaleY(p, my - radiusPx);
      const sBot = screenToScaleY(p, my + radiusPx);
      const qx0 = Math.min(sLeft, sRight), qx1 = Math.max(sLeft, sRight);
      const qy0 = Math.min(sTop, sBot), qy1 = Math.max(sTop, sBot);

      const cx0 = Math.max(0, Math.min(GRID_N - 1, Math.floor(((qx0 - g.xmin) / g.dx) * GRID_N)));
      const cx1 = Math.max(0, Math.min(GRID_N - 1, Math.floor(((qx1 - g.xmin) / g.dx) * GRID_N)));
      const cy0 = Math.max(0, Math.min(GRID_N - 1, Math.floor(((qy0 - g.ymin) / g.dy) * GRID_N)));
      const cy1 = Math.max(0, Math.min(GRID_N - 1, Math.floor(((qy1 - g.ymin) / g.dy) * GRID_N)));

      let bestD2 = radiusPx * radiusPx;
      let bestLi = -1, bestPi = -1;
      for (let cy = cy0; cy <= cy1; cy++) {
        for (let cx = cx0; cx <= cx1; cx++) {
          const cell = cy * GRID_N + cx;
          const start = g.starts[cell], end = g.starts[cell + 1];
          // Cap scan inside a single hyper-dense cell so hover never stalls
          const step = (end - start) > 600 ? Math.floor((end - start) / 600) : 1;
          for (let k = start; k < end; k += step) {
            const li = g.ptLayer[k];
            const l = p.layers[li];
            if (l.label && state.hiddenSeries.has(l.label)) continue;
            const pi = g.ptIdx[k];
            const px = r.x + (l.sx[pi] - sx0) * invDx;
            const py = r.y + r.h - (l.sy[pi] - sy0) * invDy;
            const ddx = px - mx, ddy = py - my;
            const d2 = ddx * ddx + ddy * ddy;
            if (d2 < bestD2) { bestD2 = d2; bestLi = li; bestPi = pi; }
          }
        }
      }
      if (bestLi >= 0) return buildDatumRecord(pIdx, bestLi, bestPi);
    }

    // 2. Bar hit test
    for (let li = p.layers.length - 1; li >= 0; li--) {
      const l = p.layers[li];
      if (l.type !== "bar" || (l.label && state.hiddenSeries.has(l.label))) continue;
      for (let bi = 0; bi < l.bars.length; bi++) {
        const b = l.bars[bi];
        const px0 = r.x + (toScale(b.x, p.xscale) - sx0) * invDx;
        const px1 = r.x + (toScale(b.x + b.w, p.xscale) - sx0) * invDx;
        const py0 = r.y + r.h - (toScale(b.y, p.yscale) - sy0) * invDy;
        const py1 = r.y + r.h - (toScale(b.y + b.h, p.yscale) - sy0) * invDy;
        if (mx >= Math.min(px0, px1) && mx <= Math.max(px0, px1) && my >= Math.min(py0, py1) && my <= Math.max(py0, py1)) {
          const fields = { width: b.w, height: b.h, ...(b.meta || {}) };
          const lbl = (l.label_col && fields[l.label_col]) ? String(fields[l.label_col]) : `${l.label} #${bi + 1}`;
          return {
            panelIdx: pIdx, kind: "bar", layerIdx: li, pointIdx: bi, series: l.label,
            x: b.x + b.w / 2, y: b.y + b.h, color: b.fill, label: lbl, fields,
          };
        }
      }
    }

    // 3. Heatmap cell hit test (exact screen-space alignment with rendered bitmap!)
    for (let li = p.layers.length - 1; li >= 0; li--) {
      const l = p.layers[li];
      if (l.type !== "heatmap") continue;
      const e = l.extent;
      const xA = r.x + (toScale(e[0], p.xscale) - sx0) * invDx;
      const xB = r.x + (toScale(e[1], p.xscale) - sx0) * invDx;
      const yA = r.y + r.h - (toScale(e[2], p.yscale) - sy0) * invDy;
      const yB = r.y + r.h - (toScale(e[3], p.yscale) - sy0) * invDy;
      const dx0 = Math.min(xA, xB), dw = Math.abs(xB - xA);
      const dy0 = Math.min(yA, yB), dh = Math.abs(yB - yA);
      if (mx >= dx0 && mx <= dx0 + dw && my >= dy0 && my <= dy0 + dh) {
        const col = Math.max(0, Math.min(l.cols - 1, Math.floor(((mx - dx0) / (dw || 1)) * l.cols)));
        const fracY = (my - dy0) / (dh || 1);
        const row = l.origin === "lower"
          ? Math.max(0, Math.min(l.rows - 1, Math.floor((1 - fracY) * l.rows)))
          : Math.max(0, Math.min(l.rows - 1, Math.floor(fracY * l.rows)));
        const val = l.values[row * l.cols + col];
        const colName = (p.xticks && p.xticks.labels[col]) ? p.xticks.labels[col] : `col ${col}`;
        const rowName = (p.yticks && p.yticks.labels[row]) ? p.yticks.labels[row] : `row ${row}`;
        const dxVal = fromScale(screenToScaleX(p, mx), p.xscale);
        const dyVal = fromScale(screenToScaleY(p, my), p.yscale);
        return {
          panelIdx: pIdx, kind: "heatmap", layerIdx: li, pointIdx: row * l.cols + col,
          row, col,
          series: l.label, x: dxVal, y: dyVal, color: themeColor("--accent"),
          label: `${rowName} × ${colName}`,
          fields: { row: rowName, column: colName, value: val },
        };
      }
    }
    return null;
  }

  // ---- Tooltip & Inspector Rendering -------------------------------------
  function showTooltip(hit, clientX, clientY) {
    if (!hit) { tooltipEl.style.display = "none"; return; }
    const p = state.panels[hit.panelIdx];
    const xLbl = p.xlabel || "X", yLbl = p.ylabel || "Y";
    let html = `<div class="tooltip-title"><span class="legend-dot" style="background:${hit.color}"></span><span>${escapeHtml(hit.label)}</span></div>`;
    if (hit.kind !== "heatmap") {
      html += `<div class="tooltip-row"><span>${escapeHtml(xLbl)}</span><span class="tooltip-val">${escapeHtml(fmtNum(hit.x))}</span></div>`;
      html += `<div class="tooltip-row"><span>${escapeHtml(yLbl)}</span><span class="tooltip-val">${escapeHtml(fmtNum(hit.y))}</span></div>`;
    }
    let extra = 0;
    for (const [k, v] of Object.entries(hit.fields || {})) {
      if (v === "" || v === null || v === undefined) continue;
      if (extra >= 3) break;
      html += `<div class="tooltip-row"><span>${escapeHtml(k)}</span><span class="tooltip-val">${escapeHtml(fmtNum(v))}</span></div>`;
      extra++;
    }
    tooltipEl.innerHTML = html;
    tooltipEl.style.display = "block";
    const tw = tooltipEl.offsetWidth, th = tooltipEl.offsetHeight;
    let left = clientX + 14, top = clientY + 14;
    if (left + tw > window.innerWidth - 10) left = clientX - tw - 14;
    if (top + th > window.innerHeight - 10) top = clientY - th - 14;
    tooltipEl.style.left = `${Math.max(8, left)}px`;
    tooltipEl.style.top = `${Math.max(8, top)}px`;
  }

  function renderInspector() {
    const sel = state.selected;
    if (!sel) {
      selCoordsBadge.textContent = "";
      selContentEl.innerHTML = 'Click any dot, bar, line vertex, or heatmap cell to inspect all values and metadata. Hold <b>Shift + Click</b> to pin multiple points for comparison.';
      return;
    }
    const p = state.panels[sel.panelIdx];
    panelTagEl.textContent = `Panel ${p.letter}`;
    selCoordsBadge.textContent = sel.kind;
    const rows = [
      ["Label", sel.label],
      ["Series", sel.series],
      [p.xlabel || "X", fmtNum(sel.x)],
      [p.ylabel || "Y", fmtNum(sel.y)],
    ];
    for (const [k, v] of Object.entries(sel.fields || {})) {
      rows.push([k, fmtNum(v)]);
    }
    const isPinned = state.pins.some(x => x.panelIdx === sel.panelIdx && x.layerIdx === sel.layerIdx && x.pointIdx === sel.pointIdx);
    const igvLoc = (typeof extractLocusFromItem === "function") ? extractLocusFromItem(sel) : null;
    selContentEl.innerHTML = `
      <table class="kv-table">
        ${rows.map(([k, v]) => `<tr><th>${escapeHtml(k)}</th><td>${escapeHtml(v)}</td></tr>`).join("")}
      </table>
      <div class="action-row">
        ${igvLoc ? `<button class="btn primary" id="btn-igv-sel" style="font-size:11px">Inspect IGV</button>` : ""}
        <button class="btn" id="btn-pin-sel" style="font-size:11px">${isPinned ? "Unpin" : "Pin to Compare"}</button>
        <button class="btn" id="btn-copy-sel" style="font-size:11px">Copy TSV</button>
      </div>
    `;
    const igvSelBtn = document.getElementById("btn-igv-sel");
    if (igvSelBtn) igvSelBtn.addEventListener("click", () => openIgvForItem(sel, true));
    document.getElementById("btn-pin-sel").addEventListener("click", () => togglePin(sel));
    document.getElementById("btn-copy-sel").addEventListener("click", () => {
      const hdr = rows.map(r => r[0]).join("\t");
      const vals = rows.map(r => r[1]).join("\t");
      navigator.clipboard?.writeText(hdr + "\n" + vals).then(() => showToast("Copied row as TSV"));
    });
    if (igvLoc && typeof igvState !== "undefined" && igvState.open && igvState.mode !== "cmp") {
      openIgvForItem(sel, false);
    }
  }

  function togglePin(item) {
    const idx = state.pins.findIndex(x => x.panelIdx === item.panelIdx && x.layerIdx === item.layerIdx && x.pointIdx === item.pointIdx);
    if (idx >= 0) state.pins.splice(idx, 1);
    else if (state.pins.length < 100) state.pins.push(item);
    else showToast("Pin limit (100) reached");
    renderPins();
    renderInspector();
    requestRender();
  }

  function renderPins() {
    const card = document.getElementById("pins-card");
    const countEl = document.getElementById("pin-count");
    const tbl = document.getElementById("pin-table");
    if (state.pins.length === 0) {
      card.style.display = "none";
      return;
    }
    card.style.display = "block";
    countEl.textContent = String(state.pins.length);
    const extraKeys = [];
    for (const pin of state.pins) {
      for (const k of Object.keys(pin.fields || {})) {
        if (!extraKeys.includes(k) && extraKeys.length < 4) extraKeys.push(k);
      }
    }
    const head = `<tr><th>Label</th><th>X</th><th>Y</th>${extraKeys.map(k => `<th>${escapeHtml(k)}</th>`).join("")}<th></th></tr>`;
    const body = state.pins.map((pin, idx) => `
      <tr data-pin="${idx}">
        <td>${escapeHtml(pin.label)}</td>
        <td>${escapeHtml(fmtNum(pin.x))}</td>
        <td>${escapeHtml(fmtNum(pin.y))}</td>
        ${extraKeys.map(k => `<td>${escapeHtml(fmtNum(pin.fields?.[k] ?? ""))}</td>`).join("")}
        <td><button type="button" class="btn" data-unpin="${idx}" title="Remove this pinned point" style="padding:0 5px;font-size:11px;line-height:1.4">×</button></td>
      </tr>
    `).join("");
    tbl.innerHTML = `<thead>${head}</thead><tbody>${body}</tbody>`;
    tbl.querySelectorAll("[data-unpin]").forEach(btn => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        state.pins.splice(Number(btn.dataset.unpin), 1);
        renderPins();
        renderInspector();
        requestRender();
      });
    });
    tbl.querySelectorAll("tbody tr").forEach(tr => {
      tr.addEventListener("click", () => {
        const pin = state.pins[Number(tr.dataset.pin)];
        state.selected = pin;
        state.activePanelIdx = pin.panelIdx;
        renderInspector();
        requestRender();
      });
    });
    const cmpBtn = document.getElementById("btn-igv-cmp-pins");
    const bedBtn = document.getElementById("btn-bed-pins");
    if (typeof extractLocusFromItem === "function") {
      const nLoc = state.pins.map(extractLocusFromItem).filter(Boolean).length;
      if (cmpBtn) cmpBtn.style.display = nLoc >= 2 ? "" : "none";
      if (bedBtn) bedBtn.style.display = nLoc >= 1 ? "" : "none";
      if (typeof updateIgvChrome === "function" && typeof igvState !== "undefined" && igvState.open) updateIgvChrome();
    }
  }

  // ---- Zoom & Pan with Shared-Axis Sync + LOD Settle ----------------------
  function markInteracting() {
    state.interacting = true;
    clearTimeout(state.settleTimer);
    state.settleTimer = setTimeout(() => {
      state.interacting = false;
      requestRender();
    }, 90);
  }

  function applyXlim(panel, newXlim) {
    panel.xlim = [newXlim[0], newXlim[1]];
    if (panel.sharex) {
      for (const other of state.panels) {
        if (other !== panel && other.sharex === panel.sharex) {
          other.xlim = [newXlim[0], newXlim[1]];
        }
      }
    }
  }
  function applyYlim(panel, newYlim) {
    panel.ylim = [newYlim[0], newYlim[1]];
    if (panel.sharey) {
      for (const other of state.panels) {
        if (other !== panel && other.sharey === panel.sharey) {
          other.ylim = [newYlim[0], newYlim[1]];
        }
      }
    }
  }

  function zoomPanel(panelIdx, factor, anchorPxX, anchorPxY, axisMode = "both") {
    const p = state.panels[panelIdx];
    if (!p) return;
    markInteracting();
    if (axisMode === "both" || axisMode === "x") {
      const s0 = toScale(p.xlim[0], p.xscale), s1 = toScale(p.xlim[1], p.xscale);
      const sc = anchorPxX !== null ? screenToScaleX(p, anchorPxX) : (s0 + s1) / 2;
      const n0 = sc + (s0 - sc) * factor;
      const n1 = sc + (s1 - sc) * factor;
      if (Math.abs(n1 - n0) > 1e-12) applyXlim(p, [fromScale(n0, p.xscale), fromScale(n1, p.xscale)]);
    }
    if (axisMode === "both" || axisMode === "y") {
      const s0 = toScale(p.ylim[0], p.yscale), s1 = toScale(p.ylim[1], p.yscale);
      const sc = anchorPxY !== null ? screenToScaleY(p, anchorPxY) : (s0 + s1) / 2;
      const n0 = sc + (s0 - sc) * factor;
      const n1 = sc + (s1 - sc) * factor;
      if (Math.abs(n1 - n0) > 1e-12) applyYlim(p, [fromScale(n0, p.yscale), fromScale(n1, p.yscale)]);
    }
    requestRender();
  }

  function resetPanel(panelIdx) {
    const p = state.panels[panelIdx];
    if (!p) return;
    applyXlim(p, p.origXlim);
    applyYlim(p, p.origYlim);
    requestRender();
  }

  function resetAll() {
    for (const p of state.panels) {
      p.xlim = [...p.origXlim];
      p.ylim = [...p.origYlim];
    }
    state.maximizedPanelIdx = null;
    state.hiddenSeries.clear();
    legendBar.querySelectorAll(".legend-chip").forEach(c => c.classList.remove("hidden"));
    state.searchQuery = "";
    state.searchMatches = [];
    state.selected = null;
    state.pins = [];
    state.linkedTokens = [];
    state.markPanel = null;
    state.linkedMatches = [];
    state.linkedSource = "";
    state.brushedPoints = [];
    state.brushBoxData = null;
    renderPins();
    renderInspector();
    renderLinkedCard();
    renderBrushCard();
    buildLineage();
    searchBox.value = "";
    searchCountEl.textContent = "";
    focusMatchesBtn.style.display = "none";
    relayout();
    requestRender();
    showToast("View reset");
  }

  function executeBrush(panelIdx, x0, x1, y0, y1) {
    const p = state.panels[panelIdx];
    const sxLo = Math.min(toScale(x0, p.xscale), toScale(x1, p.xscale));
    const sxHi = Math.max(toScale(x0, p.xscale), toScale(x1, p.xscale));
    const syLo = Math.min(toScale(y0, p.yscale), toScale(y1, p.yscale));
    const syHi = Math.max(toScale(y0, p.yscale), toScale(y1, p.yscale));
    state.brushBoxData = { panelIdx, x0, x1, y0, y1 };
    const pts = [];
    const tokens = new Set();
    const skipStatus = new Set(["up", "down", "ns", "yes", "no", "na"]);
    for (let li = 0; li < p.layers.length; li++) {
      const l = p.layers[li];
      if ((l.type !== "scatter" && l.type !== "line") || (l.label && state.hiddenSeries.has(l.label))) continue;
      for (let i = 0; i < l.n; i++) {
        if (l.sx[i] >= sxLo && l.sx[i] <= sxHi && l.sy[i] >= syLo && l.sy[i] <= syHi) {
          pts.push({ panelIdx, layerIdx: li, pointIdx: i });
          if (tokens.size < 250 && l.meta) {
            for (const [col, spec] of Object.entries(l.meta)) {
              if (spec.kind === "cat" || (spec.kind === "str" && col === l.label_col)) {
                const v = getMetaVal(l.meta, col, i);
                for (const t of normTokens(v)) if (!skipStatus.has(t)) tokens.add(t);
              }
            }
          }
          if (pts.length >= 50000) break;
        }
      }
    }
    state.brushedPoints = pts;
    renderBrushCard();
    applyLinkedTokens(Array.from(tokens), "", true);
    requestRender();
  }

  function renderBrushCard() {
    const card = document.getElementById("brush-card");
    const cnt = document.getElementById("brush-count");
    const body = document.getElementById("brush-body");
    if (state.brushedPoints.length === 0) {
      card.style.display = "none";
      return;
    }
    card.style.display = "block";
    cnt.textContent = state.brushedPoints.length.toLocaleString();
    const p = state.panels[state.brushBoxData.panelIdx];
    body.innerHTML = `Selected <b>${state.brushedPoints.length.toLocaleString()}</b> points in <b>Panel ${escapeHtml(p.letter)}</b> (${state.linkedTokens.length} linked entit${state.linkedTokens.length === 1 ? "y" : "ies"} highlighted across panels).`;
    const bedBrushBtn = document.getElementById("btn-bed-brush");
    if (bedBrushBtn) bedBrushBtn.style.display = (typeof igvState !== "undefined" && igvState.enabled) ? "" : "none";
  }

  function exportBrushedCsv() {
    if (state.brushedPoints.length === 0) return;
    const p = state.panels[state.brushedPoints[0].panelIdx];
    const metaKeys = [];
    for (const l of p.layers) {
      if ((l.type === "scatter" || l.type === "line") && l.meta) {
        for (const k of Object.keys(l.meta)) if (!metaKeys.includes(k)) metaKeys.push(k);
      }
    }
    const rows = [["panel", "series", p.xlabel || "x", p.ylabel || "y", ...metaKeys]];
    for (const bp of state.brushedPoints) {
      const l = state.panels[bp.panelIdx].layers[bp.layerIdx];
      rows.push([p.letter, l.label, l.x[bp.pointIdx], l.y[bp.pointIdx], ...metaKeys.map(k => getMetaVal(l.meta || {}, k, bp.pointIdx))]);
    }
    downloadCsv(rows, `${SCENE.stem}_panel${p.letter}_brushed.csv`);
    showToast(`Downloaded ${state.brushedPoints.length.toLocaleString()} brushed points`);
  }

  // ---- Search Across All Labels & Metadata --------------------------------
  function runSearch(q) {
    state.searchQuery = q.trim().toLowerCase();
    state.searchMatches = [];
    if (!state.searchQuery) {
      searchCountEl.textContent = "";
      focusMatchesBtn.style.display = "none";
      requestRender();
      return;
    }
    const maxHits = 2000;
    outer:
    for (let pIdx = 0; pIdx < state.panels.length; pIdx++) {
      const p = state.panels[pIdx];
      for (let li = 0; li < p.layers.length; li++) {
        const l = p.layers[li];
        if ((l.type !== "scatter" && l.type !== "line") || !l.meta) continue;
        const cols = Object.keys(l.meta);
        if (cols.length === 0) continue;
        for (let i = 0; i < l.n; i++) {
          for (const c of cols) {
            const val = getMetaVal(l.meta, c, i);
            if (val !== "" && String(val).toLowerCase().includes(state.searchQuery)) {
              state.searchMatches.push({ panelIdx: pIdx, layerIdx: li, pointIdx: i });
              if (state.searchMatches.length >= maxHits) break outer;
              break;
            }
          }
        }
      }
    }
    searchCountEl.textContent = state.searchMatches.length >= maxHits ? `${maxHits}+` : String(state.searchMatches.length);
    focusMatchesBtn.style.display = state.searchMatches.length > 0 ? "inline-flex" : "none";
    if (state.searchMatches.length === 1) {
      const m = state.searchMatches[0];
      state.selected = buildDatumRecord(m.panelIdx, m.layerIdx, m.pointIdx);
      renderInspector();
    }
    requestRender();
  }

  function focusSearchMatches() {
    if (state.searchMatches.length === 0) return;
    const pIdx = state.searchMatches[0].panelIdx;
    const p = state.panels[pIdx];
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const m of state.searchMatches) {
      if (m.panelIdx !== pIdx) continue;
      const l = p.layers[m.layerIdx];
      minX = Math.min(minX, l.sx[m.pointIdx]);
      maxX = Math.max(maxX, l.sx[m.pointIdx]);
      minY = Math.min(minY, l.sy[m.pointIdx]);
      maxY = Math.max(maxY, l.sy[m.pointIdx]);
    }
    const origDx = Math.abs(toScale(p.origXlim[1], p.xscale) - toScale(p.origXlim[0], p.xscale)) || 1;
    const origDy = Math.abs(toScale(p.origYlim[1], p.yscale) - toScale(p.origYlim[0], p.yscale)) || 1;
    const padX = Math.max((maxX - minX) * 0.25, origDx * 0.08);
    const padY = Math.max((maxY - minY) * 0.25, origDy * 0.08);
    applyXlim(p, [fromScale(minX - padX, p.xscale), fromScale(maxX + padX, p.xscale)]);
    applyYlim(p, [fromScale(minY - padY, p.yscale), fromScale(maxY + padY, p.yscale)]);
    state.activePanelIdx = pIdx;
    requestRender();
  }

  // ---- Exports (PNG 2x & CSV of Visible/Pinned Points) --------------------
  // The exported picture is the drawing itself at 2x, legend included. A series
  // the reader has hidden is left out of the legend and named in a note.
  function exportPngDataUrl() {
    const prevDpr = state.dpr, prevHover = state.hovered;
    state.exporting = true;
    state.hovered = null;
    state.dpr = Math.max(2, prevDpr);
    canvas.width = Math.round(state.canvasW * state.dpr);
    canvas.height = Math.round(state.canvasH * state.dpr);
    computePanelRects();
    renderAll();
    const url = canvas.toDataURL("image/png");
    state.lastExportLegend = fit.legend ? fit.legend.summary : [];
    state.exporting = false;
    state.hovered = prevHover;
    state.dpr = prevDpr;
    canvas.width = Math.round(state.canvasW * state.scale * prevDpr);
    canvas.height = Math.round(state.canvasH * state.scale * prevDpr);
    computePanelRects();
    renderAll();
    return url;
  }

  function exportPng() {
    const url = exportPngDataUrl();
    const a = document.createElement("a");
    a.href = url;
    a.download = `${SCENE.stem}_interactive.png`;
    a.click();
    showToast("Downloaded 2× PNG snapshot");
  }

  function downloadCsv(rows, filename) {
    const esc = v => {
      const s = String(v ?? "");
      return /[,"\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const csv = rows.map(r => r.map(esc).join(",")).join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function exportVisibleCsv() {
    const p = state.panels[state.activePanelIdx];
    if (!p) return;
    const xLo = Math.min(toScale(p.xlim[0], p.xscale), toScale(p.xlim[1], p.xscale));
    const xHi = Math.max(toScale(p.xlim[0], p.xscale), toScale(p.xlim[1], p.xscale));
    const yLo = Math.min(toScale(p.ylim[0], p.yscale), toScale(p.ylim[1], p.yscale));
    const yHi = Math.max(toScale(p.ylim[0], p.yscale), toScale(p.ylim[1], p.yscale));
    const metaKeys = [];
    for (const l of p.layers) {
      if ((l.type === "scatter" || l.type === "line") && l.meta) {
        for (const k of Object.keys(l.meta)) if (!metaKeys.includes(k)) metaKeys.push(k);
      }
    }
    const rows = [["panel", "series", p.xlabel || "x", p.ylabel || "y", ...metaKeys]];
    const cap = 50000;
    for (const l of p.layers) {
      if ((l.type !== "scatter" && l.type !== "line") || (l.label && state.hiddenSeries.has(l.label))) continue;
      for (let i = 0; i < l.n; i++) {
        if (l.sx[i] < xLo || l.sx[i] > xHi || l.sy[i] < yLo || l.sy[i] > yHi) continue;
        rows.push([p.letter, l.label, l.x[i], l.y[i], ...metaKeys.map(k => getMetaVal(l.meta || {}, k, i))]);
        if (rows.length > cap) break;
      }
    }
    downloadCsv(rows, `${SCENE.stem}_panel${p.letter}_visible.csv`);
    showToast(`Exported ${(rows.length - 1).toLocaleString()} visible points`);
  }

  function exportPinnedCsv(asTsv = false) {
    if (state.pins.length === 0) return;
    const keys = [];
    for (const pin of state.pins) {
      for (const k of Object.keys(pin.fields || {})) if (!keys.includes(k)) keys.push(k);
    }
    const rows = [["panel", "label", "series", "x", "y", ...keys]];
    for (const pin of state.pins) {
      rows.push([state.panels[pin.panelIdx].letter, pin.label, pin.series, pin.x, pin.y, ...keys.map(k => pin.fields?.[k] ?? "")]);
    }
    if (asTsv) {
      const tsv = rows.map(r => r.join("\t")).join("\n");
      navigator.clipboard?.writeText(tsv).then(() => showToast(`Copied ${state.pins.length} pinned rows as TSV`));
    } else {
      downloadCsv(rows, `${SCENE.stem}_pinned.csv`);
      showToast(`Downloaded ${state.pins.length} pinned points`);
    }
  }

  // ---- Canvas Pointer Events ----------------------------------------------
  function canvasPos(e) {
    const rect = canvas.getBoundingClientRect();
    return { x: (e.clientX - rect.left) / state.scale, y: (e.clientY - rect.top) / state.scale };
  }

  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    const pos = canvasPos(e);
    const pIdx = panelAt(pos.x, pos.y);
    if (pIdx < 0) return;
    state.activePanelIdx = pIdx;
    const factor = e.deltaY > 0 ? 1.16 : (1 / 1.16);
    const axisMode = e.shiftKey ? "x" : (e.altKey ? "y" : "both");
    zoomPanel(pIdx, factor, pos.x, pos.y, axisMode);
  }, { passive: false });

  canvas.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    const pos = canvasPos(e);
    const pIdx = panelAt(pos.x, pos.y);
    if (pIdx < 0) return;
    state.activePanelIdx = pIdx;
    canvas.setPointerCapture(e.pointerId);
    const p = state.panels[pIdx];
    state.drag = {
      panelIdx: pIdx,
      startX: pos.x,
      startY: pos.y,
      moved: false,
      origXlim: [...p.xlim],
      origYlim: [...p.ylim],
      mode: state.mode,
    };
    if (state.mode === "pan") canvas.classList.add("dragging");
  });

  canvas.addEventListener("pointermove", (e) => {
    const pos = canvasPos(e);
    if (state.drag) {
      const dxPx = pos.x - state.drag.startX;
      const dyPx = pos.y - state.drag.startY;
      if (Math.hypot(dxPx, dyPx) > 3) state.drag.moved = true;
      if (!state.drag.moved) return;
      const p = state.panels[state.drag.panelIdx];
      showTooltip(null);
      if (state.drag.mode === "box" || state.drag.mode === "brush") {
        const r = p.rect;
        const cx = Math.max(r.x, Math.min(r.x + r.w, pos.x));
        const cy = Math.max(r.y, Math.min(r.y + r.h, pos.y));
        state.boxRect = {
          panelIdx: state.drag.panelIdx,
          x: Math.min(state.drag.startX, cx),
          y: Math.min(state.drag.startY, cy),
          w: Math.abs(cx - state.drag.startX),
          h: Math.abs(cy - state.drag.startY),
        };
        requestRender();
      } else {
        markInteracting();
        const sx0 = toScale(state.drag.origXlim[0], p.xscale);
        const sx1 = toScale(state.drag.origXlim[1], p.xscale);
        const sy0 = toScale(state.drag.origYlim[0], p.yscale);
        const sy1 = toScale(state.drag.origYlim[1], p.yscale);
        const shiftX = -(dxPx / (p.rect.w || 1)) * (sx1 - sx0);
        const shiftY = (dyPx / (p.rect.h || 1)) * (sy1 - sy0);
        applyXlim(p, [fromScale(sx0 + shiftX, p.xscale), fromScale(sx1 + shiftX, p.xscale)]);
        applyYlim(p, [fromScale(sy0 + shiftY, p.yscale), fromScale(sy1 + shiftY, p.yscale)]);
        requestRender();
      }
      return;
    }

    // Hover hit test + accurate context-aware cursor
    const onLegend = legendHitAt(pos);
    canvas.style.cursor = onLegend ? "pointer" : "";
    canvas.title = onLegend ? "Click to show or hide this series" : "";
    const inPanel = panelAt(pos.x, pos.y) >= 0;
    const hit = inPanel ? hitTest(pos.x, pos.y) : null;
    const changed = (hit?.pointIdx !== state.hovered?.pointIdx) || (hit?.layerIdx !== state.hovered?.layerIdx) || (hit?.panelIdx !== state.hovered?.panelIdx);
    state.hovered = hit;
    canvas.classList.toggle("in-panel", inPanel && state.mode === "pan" && !hit);
    canvas.classList.toggle("box-zoom", inPanel && (state.mode === "box" || state.mode === "brush") && !hit);
    canvas.classList.toggle("hovering", Boolean(hit));
    showTooltip(hit, e.clientX, e.clientY);
    if (changed) requestRender();
  });

  canvas.addEventListener("pointerup", (e) => {
    if (!state.drag) return;
    const d = state.drag;
    state.drag = null;
    canvas.classList.remove("dragging");

    if (d.moved && (d.mode === "box" || d.mode === "brush") && state.boxRect) {
      const b = state.boxRect;
      state.boxRect = null;
      if (b.w > 8 && b.h > 8) {
        const p = state.panels[d.panelIdx];
        const nx0 = fromScale(screenToScaleX(p, b.x), p.xscale);
        const nx1 = fromScale(screenToScaleX(p, b.x + b.w), p.xscale);
        const ny0 = fromScale(screenToScaleY(p, b.y + b.h), p.yscale);
        const ny1 = fromScale(screenToScaleY(p, b.y), p.yscale);
        if (d.mode === "box") {
          applyXlim(p, [nx0, nx1]);
          applyYlim(p, [ny0, ny1]);
        } else {
          executeBrush(d.panelIdx, nx0, nx1, ny0, ny1);
          if (inspectorEl.classList.contains("collapsed")) {
            inspectorEl.classList.remove("collapsed");
            resizeCanvas();
          }
        }
      }
      requestRender();
      return;
    }

    if (!d.moved) {
      const pos = canvasPos(e);
      const hit = hitTest(pos.x, pos.y);
      if (hit) {
        const prevSel = state.selected;
        state.selected = hit;
        if (e.shiftKey) {
          // If dot 1 was already selected and user Shift+Clicks dot 2, auto-pin dot 1 too!
          if (prevSel && (prevSel.panelIdx !== hit.panelIdx || prevSel.layerIdx !== hit.layerIdx || prevSel.pointIdx !== hit.pointIdx)) {
            const prevPinned = state.pins.some(x => x.panelIdx === prevSel.panelIdx && x.layerIdx === prevSel.layerIdx && x.pointIdx === prevSel.pointIdx);
            if (!prevPinned && state.pins.length < 100) state.pins.push(prevSel);
          }
          togglePin(hit);
        }
        applyLinkedTokens(extractTokensFromDatum(hit), "", true);
        if (!isEmbedded && window.innerWidth >= 980 && inspectorEl.classList.contains("collapsed")) {
          inspectorEl.classList.remove("collapsed");
          resizeCanvas();
        }
        renderInspector();
      } else {
        state.selected = null;
        applyLinkedTokens([], "", true);
        renderInspector();
      }
      requestRender();
    }
  });

  function legendHitAt(pos) {
    for (const h of state.legendHits || []) {
      if (pos.x >= h.x0 && pos.x <= h.x1 && pos.y >= h.y0 && pos.y <= h.y1) return h;
    }
    return null;
  }
  function toggleSeries(label, hide) {
    const off = hide === undefined ? !state.hiddenSeries.has(label) : Boolean(hide);
    if (off) state.hiddenSeries.add(label); else state.hiddenSeries.delete(label);
    computePanelRects();
    requestRender();
  }
  canvas.addEventListener("click", (e) => {
    const hit = legendHitAt(canvasPos(e));
    if (hit) toggleSeries(hit.label);
  });

  canvas.addEventListener("pointerleave", () => {
    canvas.classList.remove("in-panel", "hovering", "box-zoom");
    if (state.hovered) { state.hovered = null; requestRender(); }
    showTooltip(null);
  });

  canvas.addEventListener("dblclick", (e) => {
    const pos = canvasPos(e);
    const pIdx = panelAt(pos.x, pos.y);
    if (pIdx >= 0) { resetPanel(pIdx); showToast(`Reset Panel ${state.panels[pIdx].letter}`); }
  });

  // ---- Toolbar & Keyboard Wiring ------------------------------------------
  function setMode(m) {
    state.mode = m;
    document.getElementById("btn-mode-pan").classList.toggle("active", m === "pan");
    document.getElementById("btn-mode-box").classList.toggle("active", m === "box");
    document.getElementById("btn-mode-brush").classList.toggle("active", m === "brush");
    canvas.classList.toggle("box-zoom", m === "box" || m === "brush");
  }
  document.getElementById("btn-mode-pan").addEventListener("click", () => setMode("pan"));
  document.getElementById("btn-mode-box").addEventListener("click", () => setMode("box"));
  document.getElementById("btn-mode-brush").addEventListener("click", () => setMode("brush"));
  document.getElementById("btn-clear-link").addEventListener("click", () => {
    applyLinkedTokens([], "", true);
    requestRender();
  });
  document.getElementById("btn-clear-brush").addEventListener("click", () => {
    state.brushedPoints = [];
    state.brushBoxData = null;
    renderBrushCard();
    applyLinkedTokens([], "", true);
    requestRender();
  });
  document.getElementById("btn-csv-brush").addEventListener("click", exportBrushedCsv);
  const bedBrushBtnEl = document.getElementById("btn-bed-brush");
  if (bedBrushBtnEl) bedBrushBtnEl.addEventListener("click", () => {
    if (typeof exportBedForItems !== "function" || state.brushedPoints.length === 0) return;
    const items = state.brushedPoints.slice(0, 5000).map(bp => {
      const l = state.panels[bp.panelIdx].layers[bp.layerIdx];
      const fields = {};
      if (l.meta) for (const k of Object.keys(l.meta)) fields[k] = getMetaVal(l.meta, k, bp.pointIdx);
      const label = (l.label_col && l.meta) ? String(getMetaVal(l.meta, l.label_col, bp.pointIdx)) : `${l.label} #${bp.pointIdx + 1}`;
      return { label, fields };
    });
    exportBedForItems(items, `${SCENE.stem}_brushed_${(SCENE.igv && SCENE.igv.genome) || "loci"}.bed`);
  });
  const igvCmpPinsEl = document.getElementById("btn-igv-cmp-pins");
  if (igvCmpPinsEl) igvCmpPinsEl.addEventListener("click", () => { if (typeof openIgvComparePinned === "function") openIgvComparePinned(); });
  const bedPinsEl = document.getElementById("btn-bed-pins");
  if (bedPinsEl) bedPinsEl.addEventListener("click", () => {
    if (typeof exportBedForItems === "function") exportBedForItems(state.pins, `${SCENE.stem}_pinned_${(SCENE.igv && SCENE.igv.genome) || "loci"}.bed`);
  });
  document.getElementById("btn-zoom-in").addEventListener("click", () => zoomPanel(state.activePanelIdx, 0.72, null, null));
  document.getElementById("btn-zoom-out").addEventListener("click", () => zoomPanel(state.activePanelIdx, 1.38, null, null));
  document.getElementById("btn-reset").addEventListener("click", resetAll);
  document.getElementById("btn-export-png").addEventListener("click", exportPng);
  document.getElementById("btn-export-csv").addEventListener("click", exportVisibleCsv);
  document.getElementById("btn-copy-pins").addEventListener("click", () => exportPinnedCsv(true));
  document.getElementById("btn-csv-pins").addEventListener("click", () => exportPinnedCsv(false));
  document.getElementById("btn-clear-pins").addEventListener("click", () => {
    state.pins = []; renderPins(); renderInspector(); requestRender();
  });
  document.getElementById("btn-theme").addEventListener("click", () => {
    state.theme = state.theme === "light" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", state.theme);
    requestRender();
    if (typeof igvState !== "undefined" && igvState.open && typeof loadActiveIgvLocus === "function") {
      loadActiveIgvLocus(false);
    }
  });
  const sidebarBtn = document.getElementById("btn-sidebar");
  sidebarBtn.addEventListener("click", () => {
    const collapsed = inspectorEl.classList.toggle("collapsed");
    sidebarBtn.setAttribute("aria-expanded", String(!collapsed));
    sidebarBtn.title = collapsed ? "Show inspector" : "Hide inspector";
    setTimeout(resizeCanvas, 190);
  });

  let searchTimer = null;
  searchBox.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => runSearch(searchBox.value), 120);
  });
  focusMatchesBtn.addEventListener("click", focusSearchMatches);

  window.addEventListener("keydown", (e) => {
    if (document.activeElement === searchBox) {
      if (e.key === "Escape") { searchBox.blur(); }
      return;
    }
    if (e.key === "/") { e.preventDefault(); searchBox.focus(); }
    else if (e.key === "+" || e.key === "=") zoomPanel(state.activePanelIdx, 0.75, null, null);
    else if (e.key === "-") zoomPanel(state.activePanelIdx, 1.33, null, null);
    else if (e.key === "r" || e.key === "R" || e.key === "0") resetAll();
    else if (e.key === "b" || e.key === "B") setMode(state.mode === "box" ? "pan" : "box");
    else if (e.key === "f" || e.key === "F") setMode(state.mode === "brush" ? "pan" : "brush");
    else if (e.key === "Escape") {
      if (typeof igvState !== "undefined" && igvState.open && typeof closeIgvDrawer === "function") {
        closeIgvDrawer();
      } else if (state.maximizedPanelIdx !== null) { state.maximizedPanelIdx = null; relayout(); requestRender(); }
      else if (state.selected || state.pins.length || state.linkedMatches.length || state.brushedPoints.length) {
        state.selected = null;
        state.pins = [];
        state.brushedPoints = [];
        state.brushBoxData = null;
        renderPins();
        renderBrushCard();
        applyLinkedTokens([], "", true);
        renderInspector();
        requestRender();
      }
    }
  });

  let lastNarrow = startCollapsed;
  function resizeCanvas() {
    const nowNarrow = isEmbedded || window.innerWidth < 980;
    if (nowNarrow && !lastNarrow && !inspectorEl.classList.contains("collapsed")) {
      inspectorEl.classList.add("collapsed");
      sidebarBtn.setAttribute("aria-expanded", "false");
      sidebarBtn.title = "Show inspector";
    }
    lastNarrow = nowNarrow;
    const rect = stageEl.getBoundingClientRect();
    state.stageW = Math.max(200, Math.floor(rect.width));
    state.stageH = Math.max(180, Math.floor(rect.height));
    state.dpr = Math.min(window.devicePixelRatio || 1, 2);
    relayout();
    renderAll();
  }

  // ---- A frame too narrow for the figure --------------------------------
  // Below DESIGN_W px the figure is first laid out at the frame's own width.
  // If its labels do not fit there, it is laid out on a wider drawing and the
  // whole drawing is shown smaller (as a picture would be), but never so small
  // that 10 px text falls under MIN_TEXT_PX on screen. Layout, hit-testing and
  // the fit report all work in the drawing's own px; only the pointer position
  // and the panel buttons are converted.
  function setDrawingWidth(D) {
    const sw = state.stageW, sh = state.stageH;
    const s = Math.min(1, sw / D);
    state.scale = s;
    state.canvasW = s === 1 ? sw : D;
    state.canvasH = s === 1 ? sh : Math.round(sh * D / sw);
    canvas.width = Math.round(sw * state.dpr);
    canvas.height = Math.round(sh * state.dpr);
  }
  function relayout() {
    if (!state.stageW) { computePanelRects(); return; }
    const sw = state.stageW, sh = state.stageH;
    let D = sw;
    if (FIX && sw < DESIGN_W && state.maximizedPanelIdx === null) {
      const key = `${sw}x${sh}`;
      if (state.drawingMemo && state.drawingMemo.key === key) D = state.drawingMemo.D;
      else {
        const maxD = Math.min(DESIGN_W, Math.floor(sw / SCALE_FLOOR));
        let cands = [sw, 660, 720, 760, 800, 830, DESIGN_W].filter(d => d >= sw && d <= maxD);
        if (!cands.includes(maxD)) cands.push(maxD);
        if ((SCENE.total_points || 0) > 50000) cands = [sw, maxD];      // each trial draws the figure once
        // A width passes when nothing overlaps or is cut, labels do not lie further
        // on bars than at the widest drawing (a note pushed onto a bar is not a
        // finding, but it is not what the author composed either), and no more
        // labels stand closer than 3 px side by side than at the widest drawing.
        // A value left too small inside its bar (small-in-bar) only breaks a tie: a width
        // where labels are crowded onto bars or each other is worse than one small value.
        // A value too small in a heat-map cell (small-in-cell) breaks a tie after that.
        const trial = (d) => {
          setDrawingWidth(d);
          computePanelRects();
          const rep = fitReport();
          // colour findings do not depend on the drawing width, so they do not steer it
          const f = rep.findings.filter(f => f.kind !== "no-legend" && f.kind !== "low-contrast");
          const small = f.filter(f => f.kind === "small-in-bar").length;
          const cell = f.filter(f => f.kind === "small-in-cell").length;
          return { n: f.length - small - cell, small, cell, onBars: rep.label_bar_cover, tight: rep.tight_labels };
        };
        const ref = trial(maxD);
        let best = { d: maxD, score: ref.n, small: ref.small, cell: ref.cell };
        for (const d of cands) {
          if (d === maxD) continue;
          const t = trial(d);
          const score = t.n + (t.onBars > ref.onBars + 0.15 ? 1 : 0) + (t.tight > ref.tight ? 1 : 0);
          const better = score !== best.score ? score < best.score
            : t.small !== best.small ? t.small < best.small
            : t.cell !== best.cell ? t.cell < best.cell : d < best.d;
          if (better) best = { d, score, small: t.small, cell: t.cell };
          if (!score && !t.small && !t.cell) break;
        }
        D = best.d;
        state.drawingMemo = { key, D };
      }
    }
    setDrawingWidth(D);
    computePanelRects();
  }
  window.addEventListener("resize", resizeCanvas);

  // Expose read-only inspection API for automated testing / Playwright QA
  window.__LAB_FIGURE__ = {
    getScene: () => SCENE,
    getState: () => ({
      panels: state.panels.length,
      totalPoints: SCENE.total_points,
      activePanelIdx: state.activePanelIdx,
      selected: state.selected,
      pins: state.pins.length,
      searchMatches: state.searchMatches.length,
      linkedMatches: state.linkedMatches.length,
      linkedPanels: new Set(state.linkedMatches.map(m => m.panelIdx)).size,
      brushedPoints: state.brushedPoints.length,
      xlim: state.panels[0]?.xlim,
      ylim: state.panels[0]?.ylim,
      igvEnabled: typeof igvState !== "undefined" ? igvState.enabled : false,
      igvOpen: typeof igvState !== "undefined" ? igvState.open : false,
      igvMode: typeof igvState !== "undefined" ? igvState.mode : null,
      igvServerLive: typeof igvState !== "undefined" ? igvState.serverLive : false,
      igvLocus: typeof igvState !== "undefined" && igvState.activeLocus ? `${igvState.activeLocus.chr}:${igvState.activeLocus.start}-${igvState.activeLocus.end}` : null,
    }),
    openIgvForSelected: () => (typeof openIgvForItem === "function" && state.selected) ? openIgvForItem(state.selected, true) : false,
    openIgvComparePinned: () => (typeof openIgvComparePinned === "function") ? (openIgvComparePinned(), true) : false,
    closeIgvDrawer: () => (typeof closeIgvDrawer === "function") ? closeIgvDrawer() : false,
    zoomIn: () => zoomPanel(state.activePanelIdx, 0.5, null, null),
    resetAll,
    runSearch,
    selectByToken: (tok) => { applyLinkedTokens([tok], "api", true); requestRender(); return state.linkedMatches.length; },
    markByName: (names, panel) => { const n = markByName(names, "api", panel); requestRender(); return n; },
    markSummary: () => markSummary(),
    isReady: () => state.ready === true,
    fitReport,
    // Where the drawing is on screen (the drawing is shown smaller in a narrow frame).
    scale: () => state.scale,
    screenOfData: (panelIdx, x, y) => {
      const p = state.panels[panelIdx], b = canvas.getBoundingClientRect();
      return { x: b.left + dataToScreenX(p, toScale(x, p.xscale)) * state.scale, y: b.top + dataToScreenY(p, toScale(y, p.yscale)) * state.scale };
    },
    legendTargets: () => {
      const b = canvas.getBoundingClientRect();
      return (state.legendHits || []).map(h => ({ label: h.label, x: b.left + (h.x0 + h.x1) / 2 * state.scale, y: b.top + (h.y0 + h.y1) / 2 * state.scale }));
    },
    hiddenSeries: () => [...state.hiddenSeries],
    exportPngDataUrl,
    lastExportLegend: () => state.lastExportLegend || [],
    setHiddenSeries: (labels) => {
      state.hiddenSeries = new Set(labels || []);
      computePanelRects();
      renderAll();
      return state.hiddenSeries.size;
    },
    setTheme: (theme) => { state.theme = theme; document.documentElement.setAttribute("data-theme", theme); renderAll(); return state.theme; },
    brushRectData: (panelIdx, x0, x1, y0, y1) => { executeBrush(panelIdx, x0, x1, y0, y1); return state.brushedPoints.length; },
    clickNearestToData: (panelIdx, dataX, dataY) => {
      const p = state.panels[panelIdx];
      const px = dataToScreenX(p, toScale(dataX, p.xscale));
      const py = dataToScreenY(p, toScale(dataY, p.yscale));
      const hit = hitTest(px, py);
      state.selected = hit;
      applyLinkedTokens(extractTokensFromDatum(hit), "", true);
      renderInspector();
      requestRender();
      return hit;
    },
  };

__IGV_JS__

  initScene().catch(err => {
    console.error(err);
    selContentEl.innerHTML = `<span style="color:#d55e00">Error loading figure: ${escapeHtml(err.message)}</span>`;
  });
})();
</script>
</body>
</html>
"""


def render_scene_html(scene: dict[str, Any]) -> str:
    """Compile a scene dictionary into a standalone offline HTML document."""
    title_esc = _html.escape(str(scene.get("title") or scene.get("stem") or "Scientific Figure"))
    # Escape </script> defensively so user metadata cannot break the embedded JSON tag
    scene_json = json.dumps(scene, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")
    has_igv = bool(scene.get("igv") and scene["igv"].get("enabled") and _IGV_BRIDGE is not None)
    igv_css = _IGV_BRIDGE.IGV_DRAWER_CSS if has_igv else ""
    igv_html = _IGV_BRIDGE.IGV_DRAWER_HTML if has_igv else ""
    igv_js = _IGV_BRIDGE.IGV_DRAWER_JS if has_igv else ""
    return (
        _HTML_TEMPLATE
        .replace("__TITLE_ESC__", title_esc)
        .replace("__SCENE_JSON__", scene_json)
        .replace("__IGV_CSS__", igv_css)
        .replace("__IGV_HTML__", igv_html)
        .replace("__IGV_JS__", igv_js)
    )


def scene_from_html(html_text: str) -> dict[str, Any]:
    """Read the figure data (the "scene") back out of an interactive figure page.

    Parameters: ``html_text`` -- the text of a figure HTML written by this module.
    Returns: the scene dictionary, ready for :func:`render_scene_html`.

    Example::

        scene = scene_from_html(open("figures/html/volcano.html").read())
        open("volcano_remade.html", "w").write(render_scene_html(scene))
    """
    m = re.search(r'<script id="figure-scene" type="application/json">', html_text)
    if m is None:
        raise ValueError("no embedded figure-scene JSON: not a lab-figure-format interactive figure")
    scene, _ = json.JSONDecoder().raw_decode(html_text, m.end())
    return scene


def export_interactive_html(
    fig,
    html_path: str,
    *,
    stem: str | None = None,
    data=None,
    title: str | None = None,
    subtitle: str | None = None,
    notes: str | None = None,
    metadata: dict[str, Any] | None = None,
    link_key: str | list[str] | None = None,
    upstream: list[str] | None = None,
    script: str | None = None,
    linked_figures: list[Any] | None = None,
    downstream: list[str] | None = None,
    igv: dict[str, Any] | bool | None = None,
    compress: str | bool = "auto",
) -> str:
    """Export a Matplotlib Figure directly to a standalone interactive HTML file."""
    if stem is None:
        stem = os.path.splitext(os.path.basename(html_path))[0]
    scene = extract_figure_scene(
        fig,
        stem=stem,
        data=data,
        title=title,
        subtitle=subtitle,
        notes=notes,
        metadata=metadata,
        link_key=link_key,
        upstream=upstream,
        script=script,
        linked_figures=linked_figures,
        downstream=downstream,
        igv=igv,
        html_path=html_path,
        compress=compress,
    )
    html_text = render_scene_html(scene)
    parent = os.path.dirname(os.path.abspath(html_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(html_path, "w", encoding="utf-8") as fh:
        fh.write(html_text)
    return html_path


def verify_interactive_html(html_path: str) -> dict[str, Any]:
    """Verify a minted interactive HTML figure is standalone, interactive, and memory-safe.

    Checks:
      - Zero external CDN script/stylesheet links (works 100% offline).
      - Valid embedded ``lab-figure-interactive/v1`` scene JSON.
      - HTML5 ``<canvas>`` renderer with Reset View button (no DOM-per-dot SVG bloat).
      - Reports panel count, total points, and file size in kB.
    """
    text = open(html_path, "r", encoding="utf-8").read()
    size_kb = round(os.path.getsize(html_path) / 1000, 1)
    ext_refs = re.findall(r'(?:src|href)\s*=\s*["\']https?://[^"\']+["\']', text, flags=re.I)
    m = re.search(r'<script id="figure-scene" type="application/json">(.*?)</script>', text, flags=re.S)
    scene = json.loads(m.group(1).replace("<\\/", "</")) if m else {}
    has_canvas = "<canvas" in text
    has_reset = 'id="btn-reset"' in text
    has_spatial = "buildSpatialGrid" in text

    # IGV portability & live-iris config audit
    igv_cfg = scene.get("igv") if isinstance(scene.get("igv"), dict) else {}
    igv_enabled = bool(igv_cfg.get("enabled"))
    igv_config_path = str(igv_cfg.get("config_path") or "").strip()
    igv_warnings: list[str] = []
    igv_config_ok = True
    if igv_enabled:
        snap_count = int(igv_cfg.get("snapshot_count") or 0)
        emb_count = int(igv_cfg.get("embedded_count") or 0)
        if igv_config_path:
            cp = os.path.expanduser(igv_config_path)
            if not os.path.isfile(cp):
                igv_config_ok = False
                igv_warnings.append(f"IGV config_path not found on disk: {igv_config_path}")
            elif cp.lower().endswith(".json"):
                try:
                    with open(cp, "r", encoding="utf-8") as cfh:
                        cdata = json.load(cfh)
                    if not cdata.get("bams"):
                        igv_warnings.append(f"IGV config_path has 0 BAM tracks: {igv_config_path}")
                    if snap_count > 0 and not cdata.get("gallery_dir"):
                        igv_warnings.append(f"IGV config_path missing gallery_dir for downloaded Snapshot fallback: {igv_config_path}")
                except Exception as exc:
                    igv_config_ok = False
                    igv_warnings.append(f"IGV config_path invalid JSON: {exc}")
        elif snap_count > 0 and emb_count == 0:
            igv_warnings.append(
                "IGV figure has pre-rendered manifest snapshots but no config_path (igv_tracks*.json); "
                "standalone downloads will fail to stream live iris tracks or remote gallery PNGs."
            )

    ok = bool(
        not ext_refs
        and scene.get("schema") == "lab-figure-interactive/v1"
        and has_canvas
        and has_reset
        and has_spatial
        and len(scene.get("panels", [])) >= 1
        and igv_config_ok
    )
    return {
        "ok": ok,
        "size_kb": size_kb,
        "panels": len(scene.get("panels", [])),
        "total_points": int(scene.get("total_points", 0)),
        "external_refs": ext_refs,
        "has_canvas": has_canvas,
        "has_reset": has_reset,
        "has_spatial_grid": has_spatial,
        "igv_enabled": igv_enabled,
        "igv_config_path": igv_config_path,
        "igv_warnings": igv_warnings,
    }


def _cli() -> int:
    """CLI bridge so R/other scripts can compile a scene JSON into standalone HTML."""
    import argparse
    ap = argparse.ArgumentParser(description="Compile a lab-figure-interactive scene JSON into standalone HTML.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--scene-json", help="Input scene JSON file")
    src.add_argument("--from-html", help="Re-make an existing interactive figure HTML with the current "
                     "viewer code: its embedded data is reused unchanged")
    ap.add_argument("--out", required=True, help="Output .html path")
    ap.add_argument("--igv-genome", help="Enable IGV bridge for this genome (e.g. mm39, hg38)")
    ap.add_argument("--igv-manifest", help="Optional IGV gallery TSV/JSONL manifest or igver PNG directory")
    ap.add_argument("--igv-config", help="Optional multi-project igv_tracks.json path (bams + gallery_dir)")
    ap.add_argument("--igv-server", help="Optional live igv_locus_server URL (default http://127.0.0.1:8765)")
    args = ap.parse_args()
    if args.from_html:
        if os.path.abspath(args.from_html) == os.path.abspath(args.out):
            ap.error("--out must be a new file: the input figure is never overwritten")
        with open(args.from_html, "r", encoding="utf-8") as fh:
            scene = scene_from_html(fh.read())
    else:
        with open(args.scene_json, "r", encoding="utf-8") as fh:
            scene = json.load(fh)
    if _IGV_BRIDGE is not None and "igv" not in scene and not args.from_html:
        has_gen = _detect_genomic_columns(scene.get("panels", []))
        if args.igv_genome or args.igv_manifest or args.igv_config or args.igv_server or has_gen:
            spec = {}
            if args.igv_genome:
                spec["genome"] = args.igv_genome
            if args.igv_manifest:
                spec["manifest"] = args.igv_manifest
            if args.igv_config:
                spec["config_path"] = args.igv_config
            if args.igv_server:
                spec["server_url"] = args.igv_server
            igv_p = _IGV_BRIDGE.build_igv_payload(spec or None, html_path=args.out, has_genomic_columns=has_gen or bool(spec))
            if igv_p is not None:
                scene["igv"] = igv_p
    html_text = render_scene_html(scene)
    parent = os.path.dirname(os.path.abspath(args.out))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(html_text)
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
