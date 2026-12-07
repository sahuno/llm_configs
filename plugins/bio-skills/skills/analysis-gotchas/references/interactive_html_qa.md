---
tool: interactive HTML figures & visual artifacts
version_observed: "lab-figure-format v1 / Chrome 13x / Matplotlib 3.11.0 / FreeType 2.14.2"
date: 2026-12-06
status: active
detect_cmd: |
  python3 -c "import re,sys; h=open(sys.argv[1]).read(); assert '<canvas' in h and 'btn-reset' in h and not re.findall(r'(?:src|href)=[\"\']https?://',h,re.I)" <figure.html>
---
# interactive_html_qa.md — silent failure modes in interactive HTML figures & visual artifacts

Confirmed on 2026-12-06 during live multi-viewport Chrome QA of `lab-figure-format`
(50,000-locus volcano, bar chart, heatmap, and 3-figure Run Atlas). Every failure
below **passed unit tests, exited 0, and looked plausible in a single static
1440px screenshot**, yet broke real user interaction or misrepresented data when
clicked, hovered, resized, or opened side-by-side.

Consult this checklist before shipping **any** interactive HTML figure, atlas,
workflow viewer, dashboard, or visual prototype to collaborators or PIs.

---

## 1. Inverted heatmap row hit-testing (`origin="upper"` double-inversion)

- **Symptom:** Hovering or clicking row 2 of a heatmap (`L1MdF_I × CKi`) highlights
  a wrong spot (or draws a dot instead of outlining the cell) and reports row 3
  (`IAPEz-int × CKi`) in the tooltip and inspector. Silent data misreporting.
- **Cause:** Matplotlib's `imshow(..., origin="upper")` already sets an inverted
  `ylim` (e.g. `[3.5, -0.5]`), so `screenToDataY()` already maps top-to-bottom.
  Subtracting `rows - 1 - rawRow` a second time flips the row index upside down.
- **Fix:** Compute `(row, col)` directly from mouse screen coordinates `(mx, my)`
  against the exact rendered heatmap screen box `[dx0, dx0 + dw] × [dy0, dy0 + dh]`
  (the same rectangle passed to `ctx.drawImage`), and draw a crisp cell border
  rectangle on hover/selection instead of a circle.
- **Verification:** Hover a known asymmetric cell in a real browser (e.g. row 1,
  col 1) and assert that both the highlighted rectangle and tooltip text match
  the exact matrix entry.

## 2. Side inspector drawer covers half the plot on narrow screens and Split-Screen iframes

- **Symptom:** On a 13" laptop, a narrow window (`640px`), or inside a two-pane
  Split-Screen `<iframe>` (`~620px` per pane), a fixed `300–330px` side drawer
  starts open and covers the right half of the plot, slicing off axes and colorbars.
- **Cause:** Drawer defaults to open regardless of viewport width or embedded
  context (`window.parent !== window`), and narrow CSS switches it to
  `position: absolute` without collapsing it first.
- **Fix:** Auto-collapse the inspector on load and on resize whenever
  `window.innerWidth < 980` OR `window.parent !== window` (embedded iframe). Use
  compact toolbar padding in embedded mode (`body.embedded`) and never force-open
  the overlay drawer on click when narrow/embedded unless the user clicks the
  sidebar toggle.
- **Verification:** Capture screenshots at `1280×760`, `640×700`, and inside
  Split-Screen (`1280×760`); confirm `inspector.classList.contains("collapsed")`
  is `true` at `640px` and inside both Split-Screen iframes.

## 3. Aspect-ratio squish and panel-title collisions across display sizes

- **Symptom:** A wide multi-panel figure (e.g. `7.2 × 4.4 in`) stretched to fill
  a tall or narrow stage turns into skinny vertical strips; panel titles overlap
  corner overlay buttons (`⤢`) and adjacent panel tick labels crowd each other.
- **Cause:** Mapping `ax.get_position()` directly to the full viewport width and
  height ignores the figure's authored aspect ratio (`figsize_in`), and canvas
  text rendering does not clip/truncate before overlay controls.
- **Fix:** Fit the figure inside an aspect-preserving centered bounding box
  clamped near the authored aspect ratio (e.g. `±12%` before letterboxing).
  Measure every panel title with `ctx.measureText()` and ellipsis-truncate it
  before the corner button (`r.w - 30 px`).
- **Verification:** Screenshot the same multi-panel figure at `1440×860`,
  `1280×760`, and `640×700`; verify no panel is vertically squished and no title
  touches a corner button.

## 4. Misleading mouse cursors outside plot panels

- **Symptom:** Hovering in empty white margins, titles, or axis labels still
  shows a pan `grab` hand, making non-interactive whitespace look draggable and
  blunting the visual affordance of clickable dots.
- **Cause:** Setting `cursor: grab` globally on `<canvas>` instead of toggling
  cursor classes from live hit-testing.
- **Fix:** Default `<canvas>` to `cursor: default`. Update classes on every
  `pointermove` (and clear on `pointerleave`):
  - Outside all plot boxes → `default`
  - Inside a plot box, over a clickable dot/bar/cell → `pointer`
  - Inside a plot box, empty space, Pan mode → `grab` (`grabbing` on drag)
  - Inside a plot box, Box Zoom or Brush mode → `crosshair`
- **Verification:** Dispatch real mouse moves to margin, empty plot interior,
  and a data element; assert computed `getComputedStyle(canvas).cursor` returns
  `default`, `grab`, and `pointer` respectively.

## 5. Dependency-graph blast radius bleeds across non-causal visual links

- **Symptom:** In a Run Figure Atlas dependency DAG, clicking an upstream input
  table (`deseq2_te_loci.tsv`) falsely highlights an unrelated figure and
  manuscript plate that do not read that table, and long file paths clip off the
  right edge of the inspector.
- **Cause:** Graph reachability (`computeReach`) traversed bidirectional
  `linked_figure` visual/companion edges identically to causal data/script edges,
  included the clicked node itself in its own upstream/downstream lists, and
  rendered raw absolute paths without `overflow-wrap: anywhere`.
- **Fix:** Restrict causal upstream/downstream traversal to data/script/plate
  edges only (`input_to_script`, `input_to_figure`, `script_to_figure`,
  `figure_to_downstream`). Render sibling `linked_figure` relations separately
  only when a figure node is selected. Exclude `startId` from results, display
  short `dir/file` labels with full path in `title`, and apply
  `overflow-wrap: anywhere`.
- **Verification:** Click an input used by only 2 of 3 figures in the DAG; verify
  only those 2 figures and their downstream plate highlight, and zero text clips.

## 6. Incomplete multi-point selection and clearing flows

- **Symptom:** Selecting dot 1 then Shift+Clicking dot 2 pins only dot 2; once
  2 dots are pinned, pressing `Esc` or clicking `Reset View` leaves the green
  pin rings and active crosshair stuck on screen; there is no way to drop a
  single pinned dot without clearing all of them.
- **Cause:** `resetAll()` and `Escape` cleared zoom/search/brush state but
  omitted `state.pins` and `state.selected`; Shift+Click did not promote an
  already-selected first dot into the pin list; pinned table rows lacked a
  per-row remove control.
- **Fix:** On Shift+Click of dot 2 while dot 1 is selected, auto-pin dot 1 as
  well; add a per-row `×` unpin button; ensure `Clear`, `Esc`, and `Reset View`
  all clear pinned state cleanly (and `Reset View` restores a 100% clean slate).
- **Verification:** Run an automated click sequence in Chrome: click dot 1 →
  pin 2 dots → remove 1 via `×` (expect 1) → `Clear` (expect 0, card hidden) →
  pin 2 + `Escape` (expect 0 pins, null selected) → pin 2 + `Reset View` (expect
  0 pins, null selected).

## 7. Dense linked-highlight overdraw obscures the plot

- **Symptom:** Clicking a dot whose shared class/subfamily matches thousands of
  loci draws thousands of thick opaque highlight rings that turn a volcano plot
  into a solid orange blob.
- **Cause:** Fixed ring radius (`5.5 px`), full opacity (`1.0`), and high draw
  cap regardless of match density.
- **Fix:** Adapt ring styling by per-panel match count: above ~400 matches,
  switch to lighter translucent rings (`alpha = 0.55`, `r = 3.5 px`, `lw = 1.25`)
  with evenly strided sampling so the distribution stays legible; keep bold
  crisp rings for sparse selections (`<= 400`).
- **Verification:** Select a high-count category (>5,000 loci) in a 50k volcano
  and confirm underlying density and thresholds remain visually readable.

## 8. DOM-per-dot memory bloat & `rasterize_dense()` stripping clickability

- **Symptom:** Exporting 50,000+ points as SVG `<circle>` elements or verbose
  per-point JSON freezes Chrome and consumes 1–2 GB RAM; conversely, wrapping a
  rasterized PNG in HTML makes dots unclickable.
- **Cause:** One DOM node or JS object per point scales linearly in browser
  layout/GC overhead; reading rendered SVG after `rasterize_dense(ax)` loses
  point coordinates.
- **Fix:** Render on HiDPI HTML5 `<canvas>`, pack coordinates as little-endian
  `Float32Array` + palette-indexed `Uint8/16Array` + raw-deflate base64, build a
  flat CSR uniform spatial grid (`Int32Array`) for O(1) hit-testing, and extract
  NumPy artist coordinates before vector rasterization.
- **Verification:** Run the 100,000-point stress test: confirm HTML stays
  `< 2.5 MB`, zero external CDN refs, `<canvas>` present, and all 100,000 points
  remain clickable after `rasterize_dense(ax)`.

## 9. Matplotlib 3.11 + FreeType 2.14.2 macOS PNG `FT_Render_Glyph` overflow

- **Symptom:** `fig.savefig("...png", dpi=300)` crashes on macOS with
  `RuntimeError: FT_Render_Glyph ... failed with error 0x62: raster overflow`,
  even when PDF and SVG exports succeed cleanly on the exact same figure.
- **Cause:** FreeType 2.14.2 system library interaction with Matplotlib 3.11's
  Agg glyph rasterizer on macOS.
- **Fix:** Catch `RuntimeError` containing `FT_Render_Glyph` on PNG export and
  automatically render the exact embedded-font in-memory PDF via `pypdfium2` at
  `scale = dpi / 72.0`.
- **Verification:** Run `save_figure(fig, stem)` with `house_style()` on macOS
  and confirm all 4 files (`png`, `pdf`, `svg`, `html`) write non-empty outputs.

## 10. `Float32Array` silently corrupts genomic coordinates above 16.7 Mb

- **Symptom:** Genomic `start`/`end` coordinates on chromosomes longer than 16.7 Mb
  (e.g. `chr11:105,919,071–105,924,386`) display rounded off by 1–8 bp
  (`105,919,072–105,924,384`) or in scientific notation (`1.059e+8`).
- **Cause:** IEEE-754 `Float32` has only 24 bits of significand (`2^24 = 16,777,216`),
  so integers above 16.7 million lose single-base-pair precision; generic number
  formatters switch to exponential notation above `1e5`.
- **Fix:** Pack integer metadata columns whose values fit in signed 32-bit range
  (`±2.14e9`, covering every human/mouse chromosome to exact 1 bp) as
  `Int32Array` (`dtype="i32"`), and format integer fields with comma grouping
  (`toLocaleString()`) rather than scientific notation.
- **Verification:** Embed `chr11:105919071-105924386` in a 50,000-point figure,
  click the dot in live Chrome, and assert exact `105919071` and `105924386`.

## 11. Async DOM-append race and pre-layout canvas stretching in flex panes

- **Symptom:** Triggering two rapid renders (e.g., opening a 2-locus IGV compare
  view and toggling theme immediately) duplicates panes (4–5 panes instead of 2),
  or leaves the first flex pane horizontally squished because its canvas was
  measured at 100% width before sibling pane 2 was appended.
- **Cause:** Clearing `innerHTML` before an `await` allows concurrent async calls
  to append interleaved children; calling `getBoundingClientRect()` on pane 1
  before mounting pane 2 measures pre-split width (`890px`), then flexbox shrinks
  it to `445px` CSS.
- **Fix:** Guard async renderers with a monotonic sequence counter
  (`const seq = ++loadSeq; ... if (seq !== loadSeq) return;`), clear and mount
  ALL flex sibling panes first, and measure/draw canvases only after the full
  flex row is in the DOM.
- **Verification:** Trigger rapid compare + theme toggle in Chrome CDP, assert
  exact pane count (`2`) and identical HiDPI `width / cssWidth == dpr` on both
  canvases.

---

## Mandatory 6-point live browser QA checklist (before sending to collaborators)

Never ship an interactive HTML figure, atlas, or dashboard after unit tests
alone. Open it in a real Chromium browser (Aside Browser when running, or
headless Chrome CDP) and verify all six:

1. **Multi-viewport screenshot check:** inspect rendered screenshots at desktop
   (`1440×860`), laptop (`1280×760`), narrow (`640×700`), and any embedded
   Split-Screen iframe. Zero squished panels, zero occluded plots, zero clipped
   titles or paths.
2. **Ground-truth hit-test spot check:** hover/click at least one known scatter
   dot, bar, and asymmetric heatmap cell; confirm the highlight lands on the
   exact pixel/cell and the tooltip matches the underlying data value.
3. **Mouse pointer audit:** verify `cursor` is `default` in margins, `grab` in
   empty plot space, `pointer` on clickable elements, and `crosshair` in Box
   Zoom / Brush modes.
4. **Multi-select & clear round trip:** select and pin 2 points, drop 1, test
   `Clear`, test `Esc`, and test `Reset View` — confirm zero stuck highlights.
5. **Cross-panel / cross-figure sync & blast radius:** verify linked selection
   and Split-Screen `postMessage` sync work offline (`file://`), and verify any
   dependency DAG follows only causal data edges.
6. **Zero console/page errors & zero external CDN calls:** confirm `0` runtime
   exceptions and offline self-containment (no `http(s)://` script/CSS links).
