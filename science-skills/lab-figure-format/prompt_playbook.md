# Prompt Playbook: Interactive Figures, Linked Atlases, and Instant Click-a-Dot IGV

Copy-paste prompts for AI agents (Claude Code, Antigravity, Codex) using `lab-figure-format` together with `igv-batch-gallery`, `igv-screenshots`, and `igv-reports`.

Written for: a biologist or computational scientist directing an AI agent. Replace `<ANGLE_BRACKETS>` with your file paths, genome build, or sample names. Every prompt asks the agent to handle setup, formatting, cluster connections, and browser checks so you do not have to type shell commands.

## Quick selector: which prompt category do you need?

| Goal | Jump to |
|---|---|
| Click dots on a 50,000-locus volcano or MA plot to see live reads | [1. Differential expression and instant read verification](#1-differential-expression-and-instant-read-verification) |
| Inspect 5mC / 5hmC Nanopore or PacBio methylation at DMRs or promoters | [2. Long-read DNA methylation and epigenetic forensics](#2-long-read-dna-methylation-and-epigenetic-forensics) |
| Triage structural variants, fusions, viral integrations, or haplotypes | [3. Structural variants, viral integrations, and haplotypes](#3-structural-variants-viral-integrations-and-haplotypes) |
| Brush across multiple panels or compare two figures side by side | [4. Cross-panel brushing and multi-figure linked exploration](#4-cross-panel-brushing-and-multi-figure-linked-exploration) |
| Send an interactive figure or referee package that works completely offline | [5. Collaborator-ready and offline emailable deliverables](#5-collaborator-ready-and-offline-emailable-deliverables) |
| Wake, check, share, or stop the live `iris` IGV worker | [6. Live multi-project iris streaming and zero-touch sessions](#6-live-multi-project-iris-streaming-and-zero-touch-sessions) |
| Upgrade an R `ggplot2` script or mix R and Python figures in one run | [7. R ggplot2 and mixed Python-R pipelines](#7-r-ggplot2-and-mixed-python-r-pipelines) |
| Track upstream inputs, detect stale figures, and check blast radius | [8. Provenance, staleness, and blast-radius auditing](#8-provenance-staleness-and-blast-radius-auditing) |
| Run live browser checks before sharing with a PI, collaborator, or journal | [9. Pre-send quality assurance and visual bulletproofing](#9-pre-send-quality-assurance-and-visual-bulletproofing) |
| Chain triage to publication across all four IGV engines | [10. Triage-to-publication workflows across all four IGV engines](#10-triage-to-publication-workflows-across-all-four-igv-engines) |

---

## 1. Differential expression and instant read verification

### 1A. Genome-wide volcano plot wired to live `iris` BAMs
**When to use:** You have a DESeq2 or RetroEM results table with thousands of genes or transposable-element loci and want to click any dot to inspect raw alignments immediately.

```text
Using `lab-figure-format`, build a publication volcano plot from `<RESULTS_TSV>`
comparing `<TREATMENT>` vs `<CONTROL>` (genome `<mm39|hg38>`).

Requirements:
- Save all 4 formats (`png`, `pdf`, `svg`, `html`) into `<RUN_DIR>/figures/` with
  `rasterize_dense()` so the PDF/SVG stay small while every dot stays clickable in HTML.
- Attach full locus metadata (`locus`, `subfamily` or `gene`, `chr`, `start`, `end`,
  `strand`, `log2FC`, `padj`) with `link_key=["locus", "subfamily"]`.
- Write `<RUN_DIR>/igv_tracks.json` pointing to these `iris` BAMs and annotations:
  - Control BAM(s): `<CTRL_BAMS>`
  - Treatment BAM(s): `<TRT_BAMS>`
  - Annotations: `<TE_BED_GZ>`, `<GENCODE_BED_GZ>`
- Wire `igv={"genome": "<mm39|hg38>", "flank": 2000, "config_path": "<RUN_DIR>/igv_tracks.json", "server_url": "http://127.0.0.1:8765"}`.
- Start the live `iris` bridge with `igv_session.py up --config <RUN_DIR>/igv_tracks.json`,
  verify one real dot loads reads in headless Chrome with 0 errors, and open the HTML
  on my screen.
```

### 1B. Intronic transposable element vs host-gene decoupling scatter
**When to use:** You want to tell autonomous transposable-element activation apart from passive read-through or intron retention inside an upregulated host gene.

```text
Build a 2-panel interactive decoupling figure from `<TE_HOST_DECOUPLING_TSV>` using
`lab-figure-format`:
- Panel A: TE `log2FC` (x) vs host-gene `log2FC` (y), colored by `decoupling_class`
  (`autonomous`, `coregulated`, `antisense`).
- Panel B: TE active-transcript count vs passive-transcript count.
- Link both panels on `link_key=["locus", "host_gene", "subfamily"]` so clicking a
  suspected autonomous TE highlights its host gene in Panel B.
- Wire live IGV to `<RUN_DIR>/igv_tracks.json` with `FIRST_OF_PAIR_STRAND` coloring
  and splice-over read filtering so I can click any dot and check whether reads start
  inside the element or splice across from the host exon.
- Save all 4 formats and open the interactive HTML.
```

### 1C. Multi-arm drug comparison with 2-locus side-by-side IGV compare
**When to use:** You tested several drug arms (for example 5-Aza, SETDB1i, Quisinostat, combinations) and want to compare how two candidate loci behave across arms and in raw reads.

```text
Create a multi-panel volcano/effect-size figure across arms `<ARM_LIST>` from
`<MULTI_ARM_TSV>` using `lab-figure-format`:
- Share axes where appropriate and set `link_key=["locus", "subfamily"]` across all
  panels so clicking a locus in one drug arm highlights it in every other arm.
- Attach genomic coordinates and wire live `iris` IGV (`<RUN_DIR>/igv_tracks.json`)
  so I can Shift+Click any two dots (e.g. an upregulated ERVK and a downregulated IAP)
  and open **Compare 2 in IGV** side by side with a matched coverage Y-axis.
- Export all 4 formats, index in `figure_index.tsv`, and verify 2-locus comparison in
  live Chrome before handing me the link.
```

---

## 2. Long-read DNA methylation and epigenetic forensics

### 2A. DMR volcano or Manhattan plot with live ONT 5mC / 5hmC read inspection
**When to use:** You called differentially methylated regions (DMRs, genomic windows with a shift in DNA methylation between conditions) from Nanopore or PacBio `modBaseCalls` BAMs and want per-read 5mC/5hmC confirmation on click.

```text
Using `lab-figure-format`, plot the DMR results from `<DMR_TSV>` (`delta_beta` vs
`-log10(qval)` or genomic position, genome `<hg38|mm39>`) in all 4 formats:
- Attach `chr`, `start`, `end`, `delta_beta`, `n_cpg`, `nearest_gene`, and `te_overlap`
  to every dot.
- Write `<RUN_DIR>/igv_tracks_5mc.json` with representative control and treatment
  Nanopore BAMs (`color_by: "BASE_MODIFICATION"`) plus CpG island and GENCODE tracks.
- Wire the figure to `<RUN_DIR>/igv_tracks_5mc.json` and wake the `iris` IGV bridge.
- Confirm in headless Chrome that clicking a top DMR displays per-read red (5mC) and
  blue (unmethylated) modification ticks with 0 errors, then open the HTML.
```

### 2B. Promoter methylation vs expression quadrant plot
**When to use:** You want to inspect genes or retroelements where promoter hypomethylation actually drives transcriptional reactivation (and check discordant outliers).

```text
Build a promoter-methylation vs expression scatter plot from `<METH_RNA_TSV>` using
`lab-figure-format`:
- X-axis: promoter methylation change (`delta_5mC`, %); Y-axis: RNA-seq `log2FC`.
- Label quadrants (demethylated & activated, demethylated & silent, etc.) and link on
  `link_key=["gene", "locus"]`.
- Configure `<RUN_DIR>/igv_tracks_multiomic.json` with BOTH Nanopore methylation BAMs
  and matched RNA-seq BAMs so clicking a discordant gene shows methylation and RNA
  coverage stacked together in the IGV drawer.
- Save all 4 formats and verify both tracks render cleanly in Light and Dark themes.
```

### 2C. Publication-safe ONT methylation static snapshots (all replicates + per-read check)
**When to use:** You need publication-grade static PNG/PDF IGV figures for 5–20 key DMRs without triggering the known `igver` ONT hang.

```text
Using `igv-screenshots` (`igver 1.3.1` gotcha-safe settings, NOT the old `expand` +
`1000` + `600 dpi` preset), generate static methylation snapshots for `<TOP_DMRS_BED>`
(genome `<hg38|mm39>`):
1. All-replicate comparison using modkit methylation bigWigs (`<BIGWIG_LIST>`) with a
   shared `setDataRange 0,100` axis.
2. Per-read forensic confirmation using 2 representative BAMs (`<CTRL_BAM>`,
   `<TRT_BAM>`) with `--color-by BASE_MODIFICATION --overlap-display collapse -p 300 --dpi 300`.
Run on `iris` via `iris sbatch`, inspect at least one PNG visually, and wire the output
directory into my DMR volcano figure via `igv={"manifest": "<OUTDIR>"}`.
```

---

## 3. Structural variants, viral integrations, and haplotypes

### 3A. Viral integration or SV breakpoint scatter linked to an offline `igv-reports` viewer
**When to use:** You have candidate viral integration sites (for example HTLV-1 or EBV), gene fusions, or structural variants (SVs) and want both a cohort overview scatter plot and full clickable `igv.js` breakpoint inspection.

```text
Create an interactive breakpoint-support scatter plot (supporting split reads vs VAF
or clonal fraction) from `<SV_OR_INTEGRATION_TSV>` using `lab-figure-format`:
- Attach exact coordinates (`chr`, `start`, `end`, `patient`, `svtype`, `gene`,
  `supporting_reads`, `vaf`) with `link_key=["locus", "patient", "gene"]`.
- Link per-patient offline `igv-reports` HTML files via `igv={"genome": "<hg38>",
  "reports": {<PATIENT_TO_REPORT_MAP>}, "config_path": "<RUN_DIR>/igv_tracks.json"}`
  so clicking any candidate breakpoint lets me inspect live reads OR jump straight to
  that patient's standalone `igv.js` report.
- Save all 4 formats and verify links resolve cleanly.
```

### 3B. Brush a suspicious cluster on a plot → export BED → build verified `igv-reports` cohort viewer
**When to use:** You spotted 15–30 unexpected outliers while exploring an interactive figure and want to package just those loci into a standalone emailable `igv.js` report for a collaborator.

```text
Take the BED file I just exported from the brushed volcano selection
(`<BRUSHED_LOCI_BED>`, genome `<hg38|mm39>`) and build a self-contained offline
`igv.js` report using the `igv-reports` skill (`build_igvreports.py` on `iris`):
- Include `<BAM_FILES>` and default CpG island, GENCODE, and RepeatMasker tracks.
- Run `verify_report.py` (and `verify_cohort.py` if multi-sample) and confirm 0 failed
  checks.
- Pull the verified standalone HTML down to `<LOCAL_OUT_DIR>` and wire it back into my
  interactive figure's `igv["reports"]` field.
```

### 3C. Haplotype-resolved allele-specific expression or methylation triage
**When to use:** You have phased long reads (`HP` tag) and want to verify parent-of-origin or allele-specific bias at outlier loci.

```text
Plot allele-specific bias (`hap1_vs_hap2_log2FC` or `delta_meth_hap` vs significance)
from `<ASE_TSV>` using `lab-figure-format` (all 4 formats, `link_key=["locus", "gene"]`).
- Wire live `iris` IGV for rapid locus browsing, AND for the top `<N>` hits run
  `igv-screenshots` (`igver 1.3.1`) with `group TAG HP` + `colorBy TAG HP` +
  `sort READNAME` so haplotype-split PNGs appear directly in the figure's Snapshot tab.
```

---

## 4. Cross-panel brushing and multi-figure linked exploration

### 4A. Linked multi-omics run with Run Figure Atlas and Split-Screen Explorer
**When to use:** You have 3+ companion figures in one analysis run (for example RNA volcano, methylation scatter, class barplot, and cohort heatmap) and want clicking or brushing in one figure to highlight matching genes/loci in all others.

```text
Rebuild the figures in `<RUN_DIR>` using `lab-figure-format` with a shared
`link_key=["locus", "subfamily"]` (or `["gene", "patient"]`), recording `upstream`,
`script`, `linked_figures`, and `downstream` on every `save_figure()` call.
- Register every figure with `figure_manifest.py --depends-on` and compile the Run
  Figure Atlas (`figure_manifest.py --atlas` -> `<RUN_DIR>/figures/html/index.html`).
- Verify in headless Chrome that:
  1. Split-Screen Linked View syncs clicks live across two figures (`postMessage`).
  2. The Dependency Graph highlights only causal upstream/downstream nodes.
- Open `index.html` on my screen.
```

### 4B. Deep-link a specific locus to drop straight into a Slack message or email
**When to use:** You want a colleague to open an interactive figure and land immediately zoomed in and focused on one exact gene or transposable element.

```text
Check the exact entity token for `<GENE_OR_LOCUS>` inside `<FIGURE_HTML>`, verify that
opening `<FIGURE_HTML>#select=<TOKEN>&focus=1` highlights and centers on that exact
locus with 0 console errors in headless Chrome, and give me the exact ready-to-share
deep-link URL (or relative path inside the Run Figure Atlas).
```

---

## 5. Collaborator-ready and offline emailable deliverables

### 5A. Single-file emailable volcano with pre-baked offline mini-IGV tracks (zero server needed)
**When to use:** You are emailing a figure to a PI, collaborator, or reviewer who does not have MSK `iris` access, and you want the top 50 hits to show real interactive zoomable IGV tracks completely offline.

```text
Using `lab-figure-format` on `iris`, build a single-file collaborator HTML of
`<RESULTS_TSV>` (genome `<mm39|hg38>`):
- Select the top `<50>` significant loci and run `extract_embedded_mini_tracks()`
  against `<CTRL_BAM>`, `<TRT_BAM>`, and `<ANNOTATION_BEDS>` (`flank=2000`, `nbins=160`,
  `max_reads=120`) so their real coverage, splice junctions, reads, and annotations are
  compressed directly inside the HTML.
- Pass `igv={"genome": "<mm39|hg38>", "embedded_tracks": mini_tracks}` (no `server_url`
  auto-probe so the collaborator's browser has 0 network errors offline).
- Verify file size (< 5 MB), 0 external links (`verify_interactive_html`), and live
  Chrome rendering of at least 2 embedded tracks before pulling the HTML to my Mac.
```

### 5B. Hybrid 2,000-locus gallery + 50,000-locus volcano (`0 ms` PNGs + live fallback)
**When to use:** You want instant zero-latency official IGV 2.19.8 PNGs for every significant hit (including 2-rep and 6-rep toggle) AND live streaming for all remaining background loci.

```text
Combine `igv-batch-gallery` and `lab-figure-format` for `<RUN_DIR>` (genome `<mm39>`):
1. Run `igv_batch_turbo.py` (Multi-Locus Mini-BAM SLURM array on `iris`, `--batch-size 50`)
   for the `<N>` significant loci in `<SIG_LOCI_BED>` to generate PNGs and
   `master_gallery_manifest.tsv` (5-locus smoke test first, then full array, assert
   100% PNGs > 1 KB).
2. Wire `master_gallery_manifest.tsv` AND `config_path: "<RUN_DIR>/igv_tracks.json"`
   into `save_figure()` for the full 50,000-locus volcano plot so significant dots show
   pre-rendered IGV 2.19.8 PNGs in 0 ms and any un-rendered background dot streams live
   from `iris` on click.
```

### 5C. Referee rebuttal evidence pack (side-by-side positive/negative controls)
**When to use:** Reviewer 2 questions whether a candidate TE or DMR hit is real or a mapping artifact.

```text
For `<CANDIDATE_LOCUS>` vs positive control `<POS_CTRL_LOCUS>` and negative control
`<NEG_CTRL_LOCUS>`:
1. Open the interactive figure wired to `<RUN_DIR>/igv_tracks.json` in headless Chrome.
2. Pin `<CANDIDATE_LOCUS>` + `<POS_CTRL_LOCUS>`, capture a high-DPI **Compare 2 in IGV**
   screenshot (matched Y-axis, Light theme for manuscript/rebuttal PDF), plus exact
   read counts (`n_reads`, `n_mapq0`, strand ratio) from `igv_locus_server.py`.
3. Export the exact 3-locus `#chrom`-headed BED file and matching 300 DPI `igver 1.3.1`
   PNGs into `<RUN_DIR>/rebuttal_evidence/` so I can drop them straight into the
   response letter.
```

---

## 6. Live multi-project `iris` streaming and zero-touch sessions

### 6A. Wake or check the live `iris` IGV bridge for a project (agent-run)
**When to use:** You are about to review interactive figures on your Mac and want live reads ready before your first click.

```text
Check the local IGV bridge status (`igv_session.py status --json`). If `iris` is
sleeping, wake it for `<RUN_DIR>/igv_tracks.json` (genome `<mm39|hg38>`) using
`igv_session.py up --config <RUN_DIR>/igv_tracks.json`, confirm a test window returns
real reads in < 200 ms, and open `<FIGURE_HTML>` on my screen.
```

### 6B. Inspect two different projects simultaneously (mouse + human) through one `iris` worker
**When to use:** You want to switch back and forth between two completely different datasets (for example an mm39 TE RNA-seq volcano and an hg38 ONT methylation volcano) without restarting tunnels or servers.

```text
Verify both `<PROJECT_A>/igv_tracks.json` (`mm39`) and `<PROJECT_B>/igv_tracks.json`
(`hg38`) are valid on `iris` and embedded as `config_path` in their respective
interactive HTMLs. Wake the shared `iris` IGV worker once (`igv_session.py up`), confirm
both figures stream their own project's BAMs cleanly through `http://127.0.0.1:8765`,
and open both HTMLs side by side on my screen.
```

### 6C. Clean shutdown of the `iris` IGV worker
**When to use:** You are done reviewing for the day and want to release the 2-CPU `iris` allocation right away instead of waiting for the 30-minute idle timeout.

```text
Run `igv_session.py stop` to cancel the `iris` IGV worker job and close the dynamic
forward, then report `igv_session.py status`.
```

---

## 7. R `ggplot2` and mixed Python–R pipelines

### 7A. Upgrade an existing `ggplot2` script to 4 mandatory formats + Click-a-Dot IGV
**When to use:** You already have a polished R `ggplot2` script (DESeq2, edgeR, Seurat, DSS) that only writes PNG/PDF and want zero-effort interactive HTML + click-a-dot IGV.

```text
Update `<PLOT_SCRIPT.R>` to source `lab_figure_format.R` and replace `ggsave()` with
`save_figure_4fmt()`:
- Pass the full data frame (`data = df`) including genomic columns (`chr`, `start`,
  `end`, `strand`, `locus`) and `igv = list(genome = "<mm39|hg38>", manifest =
  "<OPTIONAL_MANIFEST>", server_url = "http://127.0.0.1:8765")`.
- Re-run the script, verify all 4 formats (`png`, `pdf`, `svg`, `html`) exist and pass
  `verify_interactive_html()`, and confirm clicking a dot opens the IGV drawer.
```

### 7B. Unify R-generated and Python-generated figures in one Run Figure Atlas
**When to use:** Half your run's plots come from R (`DESeq2`/`ComplexHeatmap`/`ggplot2`) and half from Python (`RetroEM`/Matplotlib), and you want one searchable atlas + dependency DAG for the whole run.

```text
Index every figure in `<RUN_DIR>/figures/` (both R and Python outputs) into
`<RUN_DIR>/figure_index.tsv` with `--script`, `--inputs`, and `--depends-on`, then build
the unified Run Figure Atlas (`figure_manifest.py --atlas`). Verify `--check` passes
with 0 unindexed figures and open `figures/html/index.html` on my screen.
```

---

## 8. Provenance, staleness, and blast-radius auditing

### 8A. Pre-meeting freshness and 4-format gate audit
**When to use:** Right before lab meeting or sending figures to a collaborator, to make sure no figure is secretly out of date after an upstream table changed.

```text
Audit `<RUN_DIR>` before I share these figures:
1. Run `figure_manifest.py --check <RUN_DIR>` to confirm every figure is indexed and
   has all 4 formats (`png`, `pdf`, `svg`, `html`).
2. Rebuild `<RUN_DIR>/figures/html/index.html` with `build_figure_atlas()` and report
   any stale figures (where an upstream table or script is newer than the figure).
3. Summarize the causal blast radius of any changed upstream file in a short table
   telling me which figures (if any) need re-minting.
```

### 8B. Impact check before editing an upstream count matrix or annotation
**When to use:** You are about to re-run quantification or change a filter threshold and want to know exactly which downstream figures and manuscript plates will be affected.

```text
Inspect `<RUN_DIR>/figures/html/index.html` (and `figure_index.tsv`) and list every
script, figure, and downstream manuscript plate that causally depends on
`<UPSTREAM_FILE>`. Exclude non-causal sibling visual links. Give me the exact re-run
order.
```

---

## 9. Pre-send quality assurance and visual bulletproofing

### 9A. Mandatory 6-point live Chrome QA before sending to collaborators or a journal
**When to use:** Before emailing any interactive HTML figure or Run Figure Atlas to people who rely on your data.

```text
Run the full 6-point live browser QA checklist from
`plugins/bio-skills/skills/analysis-gotchas/references/interactive_html_qa.md` on
`<FIGURE_OR_ATLAS_HTML>`:
1. Capture and visually inspect screenshots at desktop (`1280x760`), narrow (`640x700`),
   and Split-Screen iframe (if an atlas). Check for squished panels, clipped titles,
   or overlapping controls.
2. Spot-check ground-truth coordinates and hit-testing on at least one dot/cell (assert
   exact 1-bp integer coordinates, never rounded `Float32` or `1.059e+8`).
3. Audit mouse cursors (`default` margins, `grab` open plot, `pointer` clickable datum,
   `crosshair` Box Zoom/Brush).
4. Verify 2-dot pinning (`Shift+Click`), single-row unpin (`x`), `Clear`, `Esc`, and
   `Reset View` leave zero stuck highlights.
5. Verify live IGV read hover tooltip and Compare-2 pane symmetry (if genomic).
6. Assert `0` console/network errors and `0` external CDN links.
Fix anything that fails, re-screenshot, and show me the verified screenshots.
```

### 9B. Retrofit an old Matplotlib script without changing its publication look
**When to use:** You have a legacy plotting script whose PDF/PNG is already approved for a paper, and you want to add interactive HTML + click-a-dot IGV without altering the vector styling.

```text
Retrofit `<LEGACY_PLOT.py>` to use `lab-figure-format`:
- Keep the existing panel layout, colors, and axis limits unchanged.
- Add `rasterize_dense(ax)` on dense scatter layers, `attach_point_data()` for locus
  metadata, and `save_figure(..., formats=("png", "pdf", "svg", "html"), igv=...)`.
- Visually compare the new PDF/PNG side by side against the old one to confirm zero
  visual regression, and verify the new interactive HTML passes `verify_interactive_html()`.
```

---

## 10. Triage-to-publication workflows across all four IGV engines

### 10A. Full triage-to-publication chain (50,000 dots → top 20 → collaborator HTML + publication plate)
**When to use:** Starting from a raw differential table all the way to both an exploratory live dashboard and publication-ready figure panels.

```text
Run the complete triage-to-publication figure pipeline for `<RUN_DIR>` (genome
`<mm39|hg38>`):
1. **Explore (50k loci):** Mint the 4-format volcano/MA plots wired to live `iris` IGV
   (`igv_session.py up`) so I can click any dot and compare candidates side by side.
2. **Verify cohort hits (50-5,000 loci):** Once I confirm the significant cutoffs,
   render static IGV 2.19.8 PNGs with `igv_batch_turbo.py` (Multi-Locus Mini-BAM SLURM
   array) and wire `master_gallery_manifest.tsv` back into the volcano plot.
3. **Collaborator viewer (top 15-30 hits):** Build a standalone emailable `igv-reports`
   HTML (`build_igvreports.py` + `verify_report.py`) for the top hits.
4. **Publication plate panels (top 4-8 hits):** Render final 300 DPI static snapshots
   with `igv-screenshots` (`igver 1.3.1`), log every artifact in `figure_index.tsv`,
   and compile the Run Figure Atlas (`index.html`).
Stop after Step 1 so I can review the live volcano before submitting the SLURM array.
```

### 10B. Auto-route an IGV request to the right tool (zero guesswork)
**When to use:** You are not sure which of the four IGV skills fits your dataset size and deliverable.

```text
I want to inspect `<N>` genomic loci from `<BAM_OR_BIGWIG_PATHS>` (genome `<GENOME>`)
for `<GOAL: e.g. lab meeting triage | emailing collaborator | manuscript panel |
volcano click-through>`.

Pick the single best IGV tool using the 4-tool routing table (`lab-figure-format` live
bridge vs `igv-screenshots` vs `igv-reports` vs `igv-batch-gallery`), tell me in two
lines why it fits best, and prepare the exact run without starting heavy cluster jobs
until I say go.
```
