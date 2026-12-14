---
name: lab-figure-format
description: Apply a consistent house typography, journal-standard figure widths (3.5 in single column, 7.2 in full page) and a strict point-size ladder, then export every figure in all four formats: PNG, PDF, SVG, and standalone offline interactive HTML (zoom, pan, box-zoom, clickable dots with O(1) spatial-grid hit-testing and memory-safe TypedArray packing for 100,000+ points). Use when producing figures for a paper, poster, thesis or grant where all panels must share one typeface and size scale, when sizing a figure for a journal's column width, when checking whether text will still be legible at print size, when a journal requires vector files with embedded fonts, when figures across scripts or notebooks look typographically inconsistent, when text renders in the wrong font after setting font.family, when math/LaTeX labels appear in a different typeface from the surrounding axis labels, when a vector export is unexpectedly huge, or when checking whether a font is actually installed rather than silently substituted. Default typeface is Arial, overridable per journal. This is a house style, not design guidance -- load `figure-style` alongside it for chart choice, labelling and layout rules.
---

# Lab figure format

House typography and export mechanics for matplotlib figures. **Personal
convention of this user** — Arial by default, overridable per journal.

This skill sets *how figures look typographically and what files ship*. It
deliberately says nothing about chart choice, label economy, colour or layout —
load **`figure-style`** alongside it for those, and call `apply_figure_style()`
before `house_style()` so the house font wins.

## Composing with `figure-style`

`figure-style` is the design checklist (chart choice, labelling, layout); this
skill is typography and export. They compose — call in this order:

```python
apply_figure_style()   # figure-style: ticks, spines, legend, size ladder
house_style()          # this skill: font, matched mathtext, embed-safe vectors
```

`house_style()` deliberately overwrites three things `apply_figure_style()` sets,
and leaves everything else (tick length/direction, spine width, frameless
legends, size ladder) untouched:

| rcParam | figure-style | house_style | why |
|---|---|---|---|
| `font.sans-serif` | `[font, DejaVu Sans]` | `[font, Helvetica, DejaVu Sans]` | an intermediate fallback, so a machine without the font gets a near neighbour |
| `mathtext.fontset` / `.rm` | `dejavusans` / `sans` | `custom` / the chosen font | otherwise `$...$` renders in DejaVu while the rest of the figure does not |
| `svg.fonttype` | `path` (glyphs outlined) | `none` (live `<text>`) | keeps SVG text editable and searchable; pass `svg_text="path"` to `save_figure` when sending outside the lab |

`pdf.fonttype: 42` is set by both — no conflict.

**On order.** `apply_figure_style()` only writes `font.sans-serif` when you pass
its own `font=` argument. So:

* `house_style()` then `apply_figure_style()` (no `font=`) — nothing is lost; the
  house font and matched mathtext survive.
* `house_style()` then `apply_figure_style(font="Helvetica")` — the house font IS
  overwritten (`['Arial','Helvetica','DejaVu Sans']` becomes
  `['Helvetica','DejaVu Sans']`), though matched mathtext still survives.

Calling `house_style()` last is the reliable order: it works whether or not
`apply_figure_style` was given a font.

## Quick start

```python
house_style()                       # Arial, matched mathtext, embed-safe vectors
# ... build fig ...
sc = ax.scatter(df["log2FC"], df["neg_log10_padj"], c=colors, s=6)
attach_point_data(sc, df, label_col="gene")  # optional: rich metadata on click
rasterize_dense(ax)                 # shrinks PDF/SVG; HTML stays 100% clickable
save_figure(fig, "volcano_all_contrasts")
```

Writes `figures/png/`, `figures/pdf/`, `figures/svg/`, and `figures/html/`.

## Figure size and the point-size ladder

**House convention — author figures at final print size.**

| | width | use |
|---|---|---|
| single column | **3.50 in** | one panel |
| full page | **7.20 in** | multi-panel / wide |

```python
fig, ax = plt.subplots(figsize=figure_size("single"))        # 3.5 x 2.625
fig = plt.figure(figsize=figure_size("wide", height=7.8))    # 7.2 x 7.8
```

**A single-panel figure uses 8 pt.** For multi-panel figures keep a strict
ladder and map by role, never per-figure taste:

| role | pt |
|---|---|
| panel/figure title | 9 |
| axis label, body text | 8 |
| tick label, legend, annotation | 7 |
| dense in-plot label (gene names, cell values) | 6 |

Nothing below 6 pt in the source, and nothing that *prints* below ~5 pt.

**Why authoring size matters more than it looks.** Fonts do not rescale with
the figure. A figure drawn 14 in wide and reduced to 7.2 in on the page has
every point size halved — a 9 pt title prints at 4.7 pt, an illegible 6 pt
gene label prints at 3.1 pt. Drawing at final width and choosing sizes from the
ladder is the only way the numbers in your code mean what they say on paper.

```python
check_print_size(fig)
# width 15.40 in -> target 7.20 in (scale 0.47x)
#   smallest text 5.6 pt -> prints at 2.6 pt
#   WARNING: figure is 2.14x too wide; author it at 7.2 in instead of scaling down.
```

Call it before `save_figure()`; `ok` is False if the figure must be reduced to
fit or if any text would print below the legibility floor.

**One thing neither the size check nor a bbox collision check can see: bleed.**
The standard geometric check in `figure-style` §9.1 tests text boxes against
each other and against `fig.bbox` — the *figure* box. A label that leaves its
own *axes* box and lands in the neighbouring panel is inside `fig.bbox`, so it
passes, and at print size it reads as a label on the wrong panel. Two cheap
guards, once, on the first render: compare each non-tick text box against
`ax.bbox` for the axes it belongs to, and read the saved image. Axis labels,
panel titles, panel letters and colorbar labels sit outside the axes box by
design, rotated text reports an unrotated box, and tick labels outside the view
limits are never drawn — so this list is meant to be skimmed for the one real
crossing, not driven to empty.

## Changing the typeface per journal

```python
house_style("Helvetica")                        # another sans
house_style("Times New Roman", family="serif")  # serif journal
available_fonts()                               # what is installed here
```

`house_style()` returns `{"font", "resolved_file", "installed"}` — check
`installed` in a script, because **matplotlib substitutes a missing font
silently** and the figure ships in the wrong face with no error.

## Why not just set `rcParams["font.family"]`

Three things that assignment misses, all of which `house_style()` handles:

1. **Mathtext ignores it.** A label like `$-\log_{10} p$` renders in DejaVu
   regardless of `font.family` unless `mathtext.fontset` is `"custom"` and the
   `mathtext.rm/it/bf` roles are set. Symptom: tick labels in Arial, axis label
   in DejaVu, in the same figure.
2. **No fallback.** A collaborator without the font drops to DejaVu rather than
   a near neighbour. `house_style()` sets Arial → Helvetica → DejaVu Sans.
3. **Type 3 vector text.** Matplotlib's default `pdf.fonttype` is 3, which is
   not editable in Illustrator and is rejected by some journals.
   `house_style()` sets 42 (TrueType).

## Export (4 mandatory formats)

`save_figure(fig, stem)` writes all four formats by default:

| Format | Folder | Role |
|---|---|---|
| **PNG** | `figures/png/` | 300 DPI raster for slides and quick visual checks |
| **PDF** | `figures/pdf/` | Vector with embedded TrueType font subset — journal submission format |
| **SVG** | `figures/svg/` | Editable vector for Illustrator / Inkscape |
| **HTML** | `figures/html/` | Standalone, zero-CDN interactive Canvas viewer (zoom, pan, box-zoom, clickable dots, search, CSV/PNG export) |

Submit the **PDF** to journals and confirm embedded fonts with:

```python
verify_embedded_fonts("figures/pdf/my_figure.pdf")
# {"fonts": ["BQXPMH+ArialMT", ...], "embedded_streams": 3, "size_kb": 82}
```

Subset-name prefixes (`BQXPMH+`) are the evidence the font is genuinely
embedded rather than merely referenced.

**Sending an SVG outside the lab?** Default `svg_text="none"` references the
font by name, so the opener needs it installed. Use
`save_figure(fig, stem, svg_text="path")` to convert glyphs to outlines —
identical rendering anywhere, but text is no longer editable or searchable.

## Interactive HTML (memory-safe & clickable every time)

Every `save_figure()` call mints `figures/html/<stem>.html` automatically using
`interactive_html.py`. It is built for real genomics scale — not fragile
DOM-per-dot SVG wrappers:

- **Zero external dependencies:** 100% offline single file; works on Mac, iris
  HPC, OneDrive, or email attachments with no CDN.
- **Zero memory hogs:** Data coordinates are packed as little-endian
  `Float32Array` buffers with palette-indexed colors and adaptive raw-deflate
  compression; metadata is stored columnar and unpacked lazily on click.
  Rendered on HiDPI HTML5 `<canvas>` with zero DOM nodes per dot, plus
  progressive 60 fps level-of-detail during drag/wheel on >25,000-point plots.
- **O(1) clickable dots:** A flat 64×64 CSR uniform spatial grid makes hover
  and click hit-testing sub-millisecond even on 100,000-locus volcano or UMAP
  plots. Clicking a dot opens the **Data Inspector** drawer; **Shift+Click**
  pins multiple dots into a side-by-side comparison table with TSV/CSV export.
- **Zoom & explore:** Mouse-wheel zoom at cursor (`Shift` X-only, `Alt` Y-only),
  click-drag pan, **Box Zoom** rectangle tool, **Brush** cross-panel selection
  tool (`F`), synchronized `sharex`/`sharey` multi-panel zooming, per-panel
  expand button (`⤢`), live search bar across labels and metadata, **Reset
  View** button, Light + Sage Horizon Dark theme toggle, and 1-click **Export
  CSV** (visible or brushed points) and **PNG 2×**.
- **Cross-panel & cross-figure linking:** Pass `link_key="subfamily"` (or a
  list of columns) to `attach_point_data()` / `save_figure()`, or rely on
  automatic matching across scatter, line, bar, and heatmap tick labels.
  Clicking any dot, bar, or heatmap row highlights all matching entities across
  every panel, broadcasts live selection events (`postMessage`) when paired in
  the Split-Screen Atlas, and appends `#select=<label>&focus=1` deep-links to
  companion figures listed in `linked_figures=[...]`.
- **Mark by name from a host page:** a page that embeds the figure in a frame
  can post `{type: "lab-figure-mark", names: ["IFNG"]}` to it. The figure marks
  every item whose label contains that name as a whole word, ignoring case
  (`IFNG` marks `Cohort1 treated IFNG`, not `IFNGR1`), and answers with
  `{type: "lab-figure-marked", matches: N, panels: [...], counts: {...}}`. An
  empty list clears the marks. Add `panel: "B"` to name the panel the reader
  chose: that panel gets a frame and full-strength marks, other panels a
  fainter mark, and the answer adds `panel`, `inPanel` (items marked there)
  and `panelMarked` (`"items"`; `"title"` when the name stands only in that
  panel's title or axis label, so only the frame is drawn; `"none"`). The
  mark colour is the candidate furthest from every series colour of the
  figure, chosen per theme and returned as `ring`.
  Living Manuscripts uses this to go from a gene name in the text to its panel.
- **Lineage & Run Figure Atlas (`build_figure_atlas`):** Pass `upstream=[...]`,
  `script=...`, `linked_figures=[...]`, and `downstream=[...]` to
  `save_figure()` to display provenance inside the Data Inspector. Run
  `build_figure_atlas("results/<run>")` (or `/figure-manifest --atlas
  results/<run>`) to compile `figures/html/index.html` — a standalone offline
  Run Atlas with cross-figure search, an interactive **Inputs → Scripts →
  Figures → Plates** dependency DAG (with staleness and blast-radius
  highlighting), and a **Split-Screen Linked Explorer** for live cross-figure
  brushing across separate HTML files.
- **Rich metadata (3 ways):**
  1. `attach_point_data(artist, df, label_col="gene")` right after `ax.scatter` / `ax.plot` / `ax.bar`.
  2. `save_figure(fig, stem, data=df)` (or `data={ax: df}` / `data={artist: df}`).
  3. Zero extra code: nearest `ax.text` / `ax.annotate` labels auto-link to their points, and coordinates + series + heatmap cell values are always inspectable.
- **Legend on the figure itself:** the legend is drawn on the drawing surface,
  under the panels it explains, so the **PNG 2×** export always carries it. Two
  colour systems in one figure get two legends, each starting with its panel
  letters (`A:` and `B–F:`). Click a legend entry to hide or show that series;
  a hidden series is left out of the exported legend and named in a note there.
  Legend text is never invented: it comes from named series, from a Matplotlib
  legend you drew (`ax.legend()` / `fig.legend()`, carried over word for word),
  or from a category column that the point colours follow one to one. A name
  the panel already shows as its title or on its own axis gets no entry.
- **Keys that are not a named series:** a continuous colour scale gets a small
  colour bar in the legend (scale name, lowest value, bar, highest value), and a
  size scale gets sized dots. The R companion writes both from the plot's own
  scales. A mark the series names cannot explain (an asterisk, a fitted line, a
  ring, a dashed reference line) gets a key only when the figure script names
  it: `save_figure_4fmt(p, stem, legend_keys = list(B = list(list(label =
  "p < 0.05", kind = "glyph", glyph = "*"))))`. Kinds: `box`, `line`, `dash`,
  `point`, `ring`, `glyph`. The list is named by the panel letter the viewer
  shows; a letter that is not in the figure stops the export. In a scene these
  are entries of the panel's `legend` list with `key: true`.
- **Upright value labels:** a text drawn at 90 degrees (`angle = 90` in ggplot2,
  `rotation=90` in Matplotlib) stays upright in the interactive figure, is
  measured as an upright box, and is only ever moved up or down, so it stays on
  its own bar. Use it when a value label is wider than its bar.
- **A frame narrower than 860 px:** the figure is first laid out at the frame's
  own width. If its labels do not fit there, it is laid out on a wider drawing
  (the narrowest of 660, 720, 760, 800, 830, 860 px where nothing overlaps or
  is cut, no note is pushed onto a bar, and values in neighbouring cells do
  not run together) and the whole drawing is shown smaller, as a picture would be.
  Clicking, zooming, the legend and the panel buttons work as before. The
  drawing is never shown below 65 % (the viewer's 10 px text stays 6.5 px, about
  5 pt, on screen); in a frame narrower than about 560 px a busy figure can
  therefore still have findings. Expanding one panel shows it at full size.
  The PNG export is the full-size drawing.
- **Labels are made to fit before anything is cut:** long panel titles and axis
  labels wrap, then use smaller type; crowded category tick labels wrap, then
  slant, then stand upright, the same way across a row of panels; a label inside
  a plot that sits on another label, on a reference line or on another item's
  mark is moved to the nearest free spot. Cutting with "…" is the last resort
  and the fit check always reports it.
- **Verify the HTML:**

```python
verify_interactive_html("figures/html/volcano_all_contrasts.html")
# {"ok": True, "size_kb": 184.2, "panels": 1, "total_points": 50000, "external_refs": [], ...}
```

- **Live browser QA before sharing with collaborators:** Unit tests alone miss
  rendering and pointer bugs (inverted heatmap rows, narrow/Split-Screen drawer
  overlap, panel aspect squish, wrong margin cursors, or stuck pinned dots).
  Before sending custom interactive HTML figures or atlases externally, run the
  6-point multi-viewport browser QA checklist in `bio-skills` →
  `analysis-gotchas/references/interactive_html_qa.md`.

## Do the labels fit? (fit check)

Two layers. Layer A is measured and should run on every figure build. Layer B
is a look by a reviewer, on request and before a release.

### Layer A: measured

```bash
python3 science-skills/lab-figure-format/fit_check.py figures/html/my_figure.html
python3 science-skills/lab-figure-format/fit_check.py manuscript.html \
    --export-png out/png --json out/fit.json      # every figure a manuscript page embeds
```

It opens each figure in headless Firefox inside a frame, the way a manuscript
embeds it, at 860 × 720 px (the manuscript frame) and 420 × 720 px (a phone),
light and dark, and prints each finding in plain words with the panel, the
position and the size in pixels:

| finding | meaning |
|---|---|
| `text-overlap` | two pieces of text are printed over each other |
| `figure-edge` | text runs past the edge of the figure |
| `panel-edge` | a label inside a plot is cut off at its panel edge, or outside text runs into another panel |
| `cut-short` | text was shortened with "…" (by the viewer, or already when the figure was made) |
| `label-over-mark` | a label crosses a reference line or a line or point of another item |
| `no-legend` | a panel uses several colours and the picture does not name them |
| `label-far` | a label inside the plot was moved so far that it no longer sits beside the mark it names (more than 1.5 lines, at least 12 px, further than where the script put it) |
| `low-contrast` | a label printed on a bar or cell has a colour that hardly stands out from it (contrast under 3, measured on the colour actually drawn, light and dark) |
| `small-in-bar` | a value printed inside a bar is too small to read at the size the drawing is shown (its digits under 6.5 px tall on screen) and there was no clear spot just beyond the bar end to put it |
| `small-in-cell` | a value printed in a heat-map cell is too small to read at the size the drawing is shown (its digits under 6.5 px tall on screen); reported only, the value stays in its cell |

Exit status: `0` no findings, `1` findings, `2` a figure could not be measured
(made with older code: re-make it), `3` **not checked** because no browser is
installed. Never read status 3 as a pass. `--export-png` also saves the figure's
own PNG export, which is the picture to hand to layer B.

Each report also carries notes that are not findings: which labels the viewer
moved, which tick labels it thinned, and how many labels are printed on a bar
or cell (a moved label is not put further onto a bar than it already was, unless it would otherwise be cut off at the panel edge;
and it stays beside the mark it names: if no clear spot is that close, it stays where the script put it and the overlap is reported,
or, when it was cut off or printed over another label, it goes to the nearest spot beside its mark that is clear of text, even over another point).

What it does not flag, by design: greys on unnamed layers (error bars, single
data points over bars), bars whose colour only repeats their own axis position,
and the placement of text over bars or heat-map cells (labels are often put there on purpose;
only their colour, by `low-contrast`, and their size, by `small-in-bar` and `small-in-cell`, are judged).

When a narrow frame shows the drawing smaller and a value printed inside a bar would have
digits under 6.5 px tall on screen (digit height is taken as 0.716 of the font size; for the
usual 10 px label that is below about 90 %), the viewer puts the value just beyond the end of
its bar: above a standing bar, past the end of a lying one, in the theme's text colour. It goes
there only if that spot is inside the panel and clear of other labels, of other bars and of every
point or line; otherwise the value stays and `small-in-bar` reports it. Values in heat-map cells
are never moved: one whose digits would be under 6.5 px on screen is reported as `small-in-cell`
(text without a digit is not counted). This covers heat maps drawn as cells, as the R companion
writes a `geom_tile`; a heat map drawn as one image (matplotlib `imshow` or `pcolormesh`) is not
checked for this yet. At full size nothing changes. In choosing how wide to lay out a narrow-frame drawing, a value left small
inside its bar only breaks ties, and a value small in a cell breaks a tie after that: a width where labels crowd onto bars or each other,
or where text is cut, is worse. In the dark theme the viewer already switches a
label on a bar to white or near-black when its own colour has contrast under 3; in the light theme it
keeps the colour the script chose, as the PNG and PDF do, so the fix belongs in the script.

A figure made before this check can be re-made without re-running its script;
its stored data is reused unchanged and the input file is never overwritten:

```bash
python3 science-skills/lab-figure-format/interactive_html.py \
    --from-html old_figure.html --out new_figure.html
```

Limits worth knowing. A row of many panels cannot fit a 420 px frame: the viewer
shows the drawing smaller but stops at 65 %, the check reports what is left, and
the viewer does not re-flow panels. The report line says how small a drawing is
shown ("shown at 74%, smallest text 7.4 px"); the exported PNG is the full-size
drawing, so shrink it by that percentage to see what the reader sees. Only what the figure
data stores can be shown: a name that was cut when the figure was made and is
not stored anywhere else stays cut and is reported. Set `"fit": "off"` in a
scene to switch the fixes and the drawn legend off (used by the tests).

**Static files (PNG, PDF, SVG).** `save_figure()` calls
`check_figure_legend(fig)` and prints a warning for every axes that uses
several colours and has no legend. Add `ax.legend()` or `fig.legend()`; the
same legend then reaches the interactive figure.

### Layer B: visual review

Measurement cannot judge whether a figure reads well. Before a release, or
when asked, a reviewer (a person, or a separate agent that did not make the
figure) looks at each exported PNG, whole and then panel by panel, and answers
this checklist. Each "no" comes back as a fix request naming the panel.

1. **Legend tied to its marks.** Is every colour, line style and marker named,
   and is it clear which panels each legend belongs to?
2. **Nothing overlaps or bleeds.** Does any text touch other text, a data mark
   or a neighbouring panel? Does a label read as if it belonged to the wrong
   panel?
3. **Nothing lost.** Is any title, axis label or tick label cut with "…"? Are
   tick labels missing where the reader needs them?
4. **Smallest text readable.** Can the smallest text be read at the size the
   figure will be shown (no smaller than about 5 pt in print)?
5. **Colours distinguishable.** Can neighbouring colours be told apart, also in
   grey print and for colour-blind readers? Is the same thing the same colour
   in every panel, and are different things different colours?
6. **Smallest mark visible.** Can the thinnest line and smallest point be seen?
7. **Leader lines and moved labels.** Is it still obvious which mark each label
   belongs to, including labels the viewer moved (layer A lists them)?
8. **Says what it shows.** Do the title and axis labels, with units, match the
   data drawn?

The review ends with **pass**, or a numbered list of fixes; fix and repeat
until it passes. Record the verdict next to the figure.

## R / ggplot2 companion

R scripts can mint the exact same 4-format output (using the same Canvas HTML
engine via `interactive_html.py`, with a `plotly::toWebGL` fallback if Python
is absent). `lab_figure_format.R` recursively unpacks nested `patchwork`
multi-panel figures (`|`, `/`, `+`, `plot_layout()`, `plot_annotation()`) and
translates `geom_point`/`jitter`, `geom_line`/`path`, `geom_col`/`bar`/`rect`,
`geom_tile` heatmaps, `geom_boxplot`, `geom_errorbar`/`errorbarh`/`linerange`/`pointrange`,
`geom_segment`, `geom_smooth`, `geom_ribbon`/`area`, `geom_hline`/`vline`/`abline`,
`geom_text`/`label`/`ggrepel`, `coord_flip()`, and `scale_*_log10()`.
Category names on axes and line breaks in text labels are passed on in full;
the viewer makes them fit (see the fit check above).
For dense genomics plots (>5,000 points) or click-a-dot IGV bridges, prefer
Python/Matplotlib + `save_figure()` directly so full DataFrame metadata packs
into compressed TypedArrays.

```r
source("~/projects/llm_configs/science-skills/lab-figure-format/lab_figure_format.R")
save_figure_4fmt(p, "volcano_all_contrasts", outdir = "results/<run>/figures",
                 width = 7.2, height = 5.0, data = df)
```

## Instant Click-a-Dot IGV Bridge (4 Tiers)

Any scatter, volcano, MA, bar, or heatmap figure whose point metadata carries
genomic coordinates (`chr`/`chrom` + `start` + `end`, or a `locus`/`window`
string such as `IAPEz-int.1.chr11:105919071-105924386.-`) **automatically**
gains a docked, resizable **IGV Locus Inspector** inside its interactive HTML
(zero bytes added to non-genomic figures).

Pass `igv={...}` to `save_figure()` (or `save_figure_4fmt()` in R) to wire
pre-rendered snapshots, embedded offline mini-tracks, linked `igv-reports`
HTMLs, and/or the live `<20 ms` HPC locus server:

```python
save_figure(
    fig, "volcano_te", outdir="results/<run>/figures",
    data=df, link_key=["locus", "subfamily"],
    igv={
        "genome": "mm39",
        "flank": 2000,
        "manifest": "igv_gallery/master_gallery_manifest.tsv",  # 0 ms PNGs + 2/6-rep toggle
        "reports": {"LTR/ERVK": "../../igv_reports/mm39_ervk_igv_report.html"},
        "embedded_tracks": mini_tracks,  # optional offline Canvas tracks for top hits
        "config_path": "/data1/greenbab/projects/.../igv_tracks.json",  # multi-project iris config (MUST include bams + gallery_dir!)
        "server_url": "http://127.0.0.1:8765",  # local auto-wake proxy
    },
)
```

> **Downloaded-HTML Portability Guardrail (Mandatory):** Never ship an IGV-bridged interactive HTML (or embed one in a manuscript HTML) with `manifest` alone. Relative `../../igv_gallery/png/...` paths break the moment a user downloads the single `.html` file to `~/Downloads/`, and an iris worker without `config_path` has zero BAMs configured. Always write `igv_tracks.json` (containing `genome`, representative `bams`, `annotations`, **and** `"gallery_dir"`) beside `master_gallery_manifest.tsv` — `build_igv_payload()` auto-discovers `igv_tracks*.json` beside the manifest, streams both live `Tracks` and remote `/gallery/` Snapshot/6-Rep PNGs over iris, and `verify_interactive_html()` audits `igv_warnings` (failing on nonexistent `config_path`).

**Automated HPC session & dynamic tunnel (agent-run — never ask the user to type SSH commands):**
Because `iris` compute nodes and ports are dynamic, **the AI agent** writes `<run>/igv_tracks.json` (listing `genome`, `bams`, `annotations`) and runs one command before handing the user the interactive HTML:

```bash
python3 science-skills/lab-figure-format/igv_session.py up \
  --genome mm39 \
  --config /data1/greenbab/projects/.../igv_tracks.json
```

`igv_session.py` automatically:
1. Launches (or reuses) ONE lightweight `cpushort` worker on `iris` (`2 CPU, 8 GB`, `--idle-timeout 1800` auto-shutdown, OS-assigned free port, `0600` bearer token rejecting other cluster users).
2. Attaches a dynamic local forward onto the existing passwordless `iris` shared SSH connection (`ssh -O forward -L ...`) — no fixed port, no password prompts, auto-heals after Mac sleep.
3. Starts the tiny local Mac proxy on `http://127.0.0.1:8765` that injects the auth token, routes multiple projects simultaneously through the same worker via `?config=...`, and supports 1-click **"Connect / Wake iris"** straight from the browser (or install permanently at Mac login with `igv_session.py install`).

Capabilities built into every genomic interactive HTML:
- **Click any dot** → click **Inspect IGV** (once open, clicking subsequent dots flips the IGV drawer live in `<20 ms`).
- **Shift+Click 2 dots** → **Compare 2 in IGV** opens both loci side-by-side with a synchronized coverage Y-axis.
- **Hover any read** inside the Canvas IGV track to inspect read name, coordinates, strand, MAPQ, exon blocks, and 5mC/5hmC calls.
- **Always-on offline actions**: **Desktop IGV** (`localhost:60151/goto`), **UCSC**, **igv.js Report**, **Copy Locus / igver**, and **Export BED** (selected, pinned, or brushed dots).

## Prompt Playbook (Copy-Paste Prompts)

Ready-to-use copy-paste prompts covering 10 practical workflows (genome-wide
volcano + live `iris` BAMs, ONT 5mC methylation, SV/viral integrations,
cross-panel brushing, offline collaborator packages, multi-project `iris`
sessions, R `ggplot2`, staleness auditing, 6-point Chrome QA, and full
triage-to-publication chains) live in [`prompt_playbook.md`](prompt_playbook.md).

## Dense scatter plots

Call `rasterize_dense(ax)` before saving any plot with thousands of points
(volcano, MA, per-cell embedding). It rasterizes only the point collections in
PDF/SVG while text, axes and ticks stay vector — **and the interactive HTML
still preserves every single clickable dot** because it reads the underlying
NumPy coordinates before rasterization.

Measured on a 7-panel volcano with ~92,000 points: **SVG 10.2 MB → 0.58 MB,
PDF 1.4 MB → 344 kB**, with all 93 text elements still vector. On 100,000
scatter points, the companion interactive HTML stays compact (< 2.5 MB) with
sub-millisecond dot clicking.

## Bundled style file

`operon_arial.mplstyle` ships with this skill for scripts that prefer a style
file over a function call. Copy it beside the script and use:

```python
plt.style.use("operon_arial.mplstyle")
```

`house_style()` is preferred — it takes the font as an argument and verifies
the resolution; the style file hardcodes Arial.

## Caveats worth carrying into a methods section

- `bbox_inches="tight"` (used by `save_figure`) resizes the canvas to fit
  content, so the page is not exactly the `figsize` set. If a journal specifies
  exact column widths, size the figure explicitly and drop it.
- A `findfont: Failed to find font weight normal` warning appears with custom
  mathtext and some fonts. It is cosmetic — verify with
  `verify_embedded_fonts()` that the intended font is present in the output.
- PNG bakes the font into pixels; "consistent typography" only holds for the
  vector formats.
