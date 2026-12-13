"""Helpers for house figure typography and 4-format export (PNG, PDF, SVG, interactive HTML)."""
import importlib.util
import os

DEFAULT_FONT = "Arial"
FALLBACK_CHAIN = ("Arial", "Helvetica", "DejaVu Sans")
SIZE_LADDER = (8, 7, 6)


def _load_sibling_module(filename, mod_name):
    """Load a sibling module regardless of caller sys.path."""
    here = os.path.dirname(os.path.abspath(__file__))
    mod_path = os.path.join(here, filename)
    spec = importlib.util.spec_from_file_location(mod_name, mod_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_ihtml = _load_sibling_module("interactive_html.py", "_lab_figure_interactive_html")
_atlas = _load_sibling_module("figure_atlas.py", "_lab_figure_atlas")
_igvb = _load_sibling_module("igv_bridge.py", "_lab_figure_igv_bridge")
attach_point_data = _ihtml.attach_point_data
export_interactive_html = _ihtml.export_interactive_html
verify_interactive_html = _ihtml.verify_interactive_html
_fitc = _load_sibling_module("fit_check.py", "_lab_figure_fit_check")
check_figure_fit = _fitc.check_figures      # measure label fit in a headless browser
load_figures = _fitc.load_figures
format_fit_report = _fitc.format_report
build_figure_atlas = _atlas.build_figure_atlas
build_igv_payload = _igvb.build_igv_payload
load_igv_gallery_manifest = _igvb.load_igv_gallery_manifest
extract_embedded_mini_tracks = _igvb.extract_embedded_mini_tracks


def house_style(font=None, family="sans-serif", sizes=None, verbose=True):
    """Apply the house matplotlib style. Returns the resolved rcParams dict.

    font    : family name, e.g. "Arial" (default), "Helvetica", "Times New Roman".
              Pass family="serif" for a serif face.
    sizes   : (base, annotation, tick) point sizes; defaults to (8, 7, 6).

    Sets three things a bare rcParams['font.family'] assignment misses:
      * a fallback chain, so a machine without `font` gets a near neighbour
        rather than silently dropping to DejaVu;
      * matched mathtext, so $...$ is not rendered in DejaVu while the rest
        of the figure uses `font`;
      * pdf/ps.fonttype 42, so vector exports embed editable TrueType
        outlines instead of Type 3.
    """
    import matplotlib as mpl
    from matplotlib.font_manager import findfont, FontProperties

    if font is None:
        font = DEFAULT_FONT
    if sizes is None:
        sizes = SIZE_LADDER
    base, ann, tick = sizes
    chain = [font] + [f for f in FALLBACK_CHAIN if f != font]
    rc = {
        "font.family": family,
        f"font.{family}": chain + list(mpl.rcParams.get(f"font.{family}", [])),
        "font.size": base, "axes.titlesize": base, "axes.labelsize": base,
        "legend.fontsize": ann, "xtick.labelsize": tick, "ytick.labelsize": tick,
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.titlelocation": "left", "axes.titleweight": "normal",
        # 200 matches figure-style's screen dpi, so composing the two skills
        # does not silently downgrade preview resolution
        "figure.dpi": 200, "savefig.dpi": 300,
        "mathtext.fontset": "custom", "mathtext.rm": font,
        "mathtext.it": font + ":italic", "mathtext.bf": font + ":bold",
        "pdf.fonttype": 42, "ps.fonttype": 42, "svg.fonttype": "none",
    }
    mpl.rcParams.update(rc)
    # resolve the concrete family, not the generic alias: FontProperties parses
    # "sans-serif" as a fontconfig pattern and raises.
    actual = findfont(FontProperties(family=[font])).split(os.sep)[-1]
    ok = font.split()[0].lower().replace(" ", "") in actual.lower().replace(" ", "")
    if verbose:
        print(f"font requested {font!r} -> file loaded {actual!r}")
        if not ok:
            print(f"  WARNING: {font!r} is not installed; matplotlib substituted a fallback.")
    return {"font": font, "resolved_file": actual, "installed": ok}


def available_fonts(filter_common=True):
    """List installed font families. filter_common keeps journal-relevant ones."""
    import matplotlib.font_manager as fm
    names = sorted({f.name for f in fm.fontManager.ttflist})
    if not filter_common:
        return names
    common = ["Arial", "Helvetica", "Helvetica Neue", "Times New Roman", "Times",
              "Calibri", "Cambria", "Georgia", "Verdana", "Myriad Pro", "Minion Pro",
              "Nimbus Sans", "Liberation Sans", "DejaVu Sans", "DejaVu Serif"]
    return [c for c in common if c in names]


def save_figure(fig, stem, outdir="figures", formats=("png", "pdf", "svg", "html"),
                svg_text="none", dpi=300, verbose=True, *,
                data=None, title=None, subtitle=None, notes=None,
                metadata=None, link_key=None, upstream=None, script=None,
                linked_figures=None, downstream=None, igv=None,
                html_compress="auto"):
    """Write `fig` to <outdir>/<fmt>/<stem>.<fmt> for each format.

    png  : raster, for slides and quick viewing
    pdf  : vector, fonts embedded as a TrueType subset -- the submission format
    svg  : vector, editable in Illustrator/Inkscape
    html : standalone offline interactive HTML5 Canvas viewer (zoom/pan,
           box-zoom, cross-panel brush & linked entity highlighting, O(1) dot
           click inspector, deep-link URL hashes, cross-figure postMessage
           sync, search, CSV/PNG export, zero DOM-per-dot memory bloat even at
           100,000+ points)

    svg_text="none" keeps text as <text> elements (editable and searchable, but
    the opener needs the font installed). svg_text="path" converts glyphs to
    outlines: renders identically anywhere, no longer editable as text.

    data : optional DataFrame or dict mapping artist/axes/label -> DataFrame,
           embedded into the interactive HTML inspector (or attach directly on
           an artist with `attach_point_data(artist, df, link_key=...)`).
    link_key : column name or list of columns shared across panels / figures
               for linked brushing and cross-highlighting.
    upstream / script / linked_figures / downstream : provenance & dependency
               links displayed in the Data Inspector and indexed by
               `build_figure_atlas()`.

    For dense scatter plots pass rasterized=True to the plotting call first --
    see rasterize_dense() -- or vector files balloon (one XML element per point).
    The interactive HTML stays fully clickable even after rasterize_dense(ax).
    """
    import matplotlib as mpl
    written = []
    # Every exported figure needs a legend when colour separates its series.
    check_figure_legend(fig, verbose=verbose)
    for fmt in formats:
        sub = os.path.join(outdir, fmt)
        os.makedirs(sub, exist_ok=True)
        path = os.path.join(sub, f"{stem}.{fmt}")
        if fmt == "html":
            export_interactive_html(
                fig,
                path,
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
                compress=html_compress,
            )
        else:
            with mpl.rc_context({"svg.fonttype": svg_text}):
                try:
                    fig.savefig(path, dpi=dpi, bbox_inches="tight")
                except RuntimeError as exc:
                    # FreeType 2.14.x + Matplotlib 3.11 Agg can raise
                    # "FT_Render_Glyph ... raster overflow" on PNG export even
                    # when PDF/SVG succeed cleanly. Fall back to rendering the
                    # exact vector PDF via pypdfium2 at the requested DPI.
                    if fmt == "png" and "FT_Render_Glyph" in str(exc):
                        import io
                        import pypdfium2
                        buf = io.BytesIO()
                        fig.savefig(buf, format="pdf", dpi=dpi, bbox_inches="tight")
                        doc = pypdfium2.PdfDocument(buf.getvalue())
                        try:
                            pil_img = doc[0].render(scale=dpi / 72.0).to_pil()
                            pil_img.save(path, dpi=(dpi, dpi))
                        finally:
                            doc.close()
                    else:
                        raise
        written.append(path)
        if verbose:
            print(f"  wrote {path}  ({os.path.getsize(path)/1000:.0f} kB)")
    return written


def check_figure_legend(fig, verbose=True):
    """Flag axes that use several colours for their data and carry no legend.

    A reader of the saved PNG/PDF/SVG has only the picture, so every colour
    that separates series must be named in it. Counted as colours: lines,
    categorical scatter colours and bar fills. Not counted: greys on unnamed
    lines (error bars, guides), scatter coloured by a number (that needs a
    colour bar, not a legend), and bars whose colour only repeats their own
    axis position, because the axis already names them.

    Parameters: ``fig`` -- a Matplotlib Figure; ``verbose`` -- print each issue.
    Returns: a list of ``{"axes", "title", "colours", "message"}``; empty when
        every multi-colour axes has a legend (its own or a figure legend).

    Example::

        for issue in check_figure_legend(fig):
            print(issue["message"])     # "Axes 2 ('Dose'): 3 colours and no legend ..."
    """
    import numpy as np
    from matplotlib.colors import to_hex, to_rgba

    def neutral(rgba):
        r, g, b = rgba[:3]
        return max(r, g, b) - min(r, g, b) < 24 / 255

    issues = []
    has_fig_legend = bool(getattr(fig, "legends", []))
    for n, ax in enumerate(fig.axes, 1):
        if getattr(ax, "_colorbar", None) is not None or ax.get_label() == "<colorbar>":
            continue
        colours = set()
        for line in ax.lines:
            rgba = to_rgba(line.get_color())
            named = bool(line.get_label()) and not str(line.get_label()).startswith("_")
            if rgba[3] > 0 and (named or not neutral(rgba)):
                colours.add(to_hex(rgba))
        for coll in ax.collections:
            if getattr(coll, "get_array", lambda: None)() is not None:
                continue  # coloured by a number: a colour bar explains it
            try:
                face = np.atleast_2d(np.asarray(coll.get_facecolor(), dtype=float))
            except Exception:
                continue
            uniq = {to_hex(row) for row in face if row[3] > 0}
            if len(uniq) <= 32:
                colours |= uniq
        bar_pos, bar_col = {}, {}
        for patch in ax.patches:
            if not hasattr(patch, "get_x"):
                continue
            rgba = to_rgba(patch.get_facecolor())
            if rgba[3] == 0:
                continue
            hexc = to_hex(rgba)
            pos = (round(patch.get_x(), 6), round(patch.get_width(), 6))
            bar_pos.setdefault(pos, set()).add(hexc)
            bar_col.setdefault(hexc, set()).add(pos)
        direct = (len(bar_pos) > 1 and all(len(v) == 1 for v in bar_pos.values())
                  and all(len(v) == 1 for v in bar_col.values()))
        if not direct:
            colours |= set(bar_col)
        if len(colours) < 2 or ax.get_legend() is not None or has_fig_legend:
            continue
        title = ax.get_title().strip()
        msg = (f"Axes {n}{f' ({title!r})' if title else ''}: {len(colours)} colours and no legend. "
               "Add ax.legend() or fig.legend() so the saved picture says what each colour means.")
        issues.append({"axes": n, "title": title, "colours": len(colours), "message": msg})
        if verbose:
            print(f"  WARNING: {msg}")
    return issues


def rasterize_dense(ax, threshold=2000):
    """Mark scatter collections with > `threshold` points as rasterized.

    Text, axes and lines stay vector. Without this a genome-scale volcano SVG
    is tens of MB because every point becomes its own XML element.
    Returns the number of collections rasterized.
    """
    n = 0
    for coll in ax.collections:
        try:
            size = len(coll.get_offsets())
        except Exception:
            continue
        if size > threshold:
            coll.set_rasterized(True)
            n += 1
    return n


def verify_embedded_fonts(pdf_path):
    """Return the font names embedded in a PDF, to confirm the export worked."""
    import re
    data = open(pdf_path, "rb").read()
    names = sorted({m.decode() for m in re.findall(rb"/BaseFont\s*/([A-Za-z0-9+\-]+)", data)})
    return {"fonts": names, "embedded_streams": data.count(b"/FontFile2"),
            "size_kb": round(len(data) / 1000)}


COLUMN_WIDTH_IN = 3.5
PAGE_WIDTH_IN = 7.2
SINGLE_PANEL_PT = 8


def figure_size(width="single", height=None, aspect=0.75):
    """Return (w, h) inches at a journal-standard width.

    width  : "single" -> 3.5 in (one column), "wide"/"double" -> 7.2 in
             (full page), or an explicit number of inches.
    height : explicit height in inches; if None, derived from `aspect` (h/w).

    Figures must be authored at final print size. A figure drawn 14 in wide and
    reduced to 7.2 in on the page has every font halved -- a 9 pt title prints
    at 4.7 pt.
    """
    if isinstance(width, str):
        key = width.lower()
        if key == "single":
            w = COLUMN_WIDTH_IN
        elif key in ("wide", "double", "page", "full"):
            w = PAGE_WIDTH_IN
        else:
            raise ValueError("width must be 'single', 'wide', or a number")
    else:
        w = float(width)
    return (w, float(height) if height is not None else w * aspect)


def check_print_size(fig, target=None, min_pt=5.0, verbose=True):
    """Check a figure against the print width and report effective font sizes.

    Returns {"width_in", "target_in", "scale", "smallest_pt", "effective_pt",
             "ok"}. `ok` is False when the figure must be reduced to fit, or
            when any text would print below `min_pt`.
    """
    import matplotlib as mpl
    if target is None:
        w = fig.get_size_inches()[0]
        target = COLUMN_WIDTH_IN if w <= COLUMN_WIDTH_IN * 1.15 else PAGE_WIDTH_IN
    width_in = float(fig.get_size_inches()[0])
    scale = target / width_in
    sizes = [t.get_fontsize() for t in fig.findobj(mpl.text.Text)
             if t.get_text().strip() and t.get_visible()]
    smallest = min(sizes) if sizes else float("nan")
    eff = smallest * scale if sizes else float("nan")
    ok = bool(scale >= 0.999 and (not sizes or eff >= min_pt))
    if verbose:
        print(f"width {width_in:.2f} in -> target {target:.2f} in (scale {scale:.2f}x)")
        print(f"  smallest text {smallest:.1f} pt -> prints at {eff:.1f} pt")
        if scale < 0.999:
            print(f"  WARNING: figure is {1/scale:.2f}x too wide; author it at "
                  f"{target} in instead of scaling down.")
        if sizes and eff < min_pt:
            print(f"  WARNING: {eff:.1f} pt is below the {min_pt} pt legibility floor.")
    return {"width_in": width_in, "target_in": target, "scale": scale,
            "smallest_pt": smallest, "effective_pt": eff, "ok": ok}

