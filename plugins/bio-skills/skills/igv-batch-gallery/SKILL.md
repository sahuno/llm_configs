---
name: igv-batch-gallery
description: >-
  High-throughput, deadlock-free SLURM IGV 2.19.8 snapshot rendering (Multi-Locus
  Mini-BAM turbo engine) and searchable offline HTML gallery generation for RNA-seq,
  methylation, or TE locus cohorts (50 to 5,000+ loci), plus direct manifest linking
  into interactive dot-plot figures. Use when generating large IGV verification
  galleries on HPC or wiring pre-rendered IGV snapshots into interactive figures.
version: 2.0.0
author: Samuel Ahuno
---

# High-Throughput IGV Batch Rendering & Gallery Bridge


> **Opt-in IGV 3.0.0-beta.9 (added 2026-12-12).** The default image stays IGV 2.19.8. To render with the IGV 3 beta, pass `--sif /data1/greenbab/software/images/igver_1.3.1_igv3.0.0-beta.9.sif` and leave `--igv-sh` at its default (in that image `/opt/IGV_2.19.8` is a symlink to the beta). Only on request: snapshot height and coverage colouring differ from 2.19.8, the speed benchmarks below were measured on 2.19.8, and a gallery must not mix the two versions. `igv_batch_turbo.py` itself has **not** been run against the beta image (only igver 1.3.1 has: 31/33 of its e2e cases pass); render a 5-locus pilot and open the PNGs before a full gallery.

## Which IGV Tool Should You Use? (No Overlap)

| Need | Use this skill / engine | Latency / Scale |
|---|---|---|
| **Click any dot on a 50,000-locus volcano/scatter plot → instant IGV** | `lab-figure-format` (`igv_bridge.py` + `igv_locus_server.py`) | **~9–20 ms/click** live over SSH tunnel, or **0 ms** with pre-rendered manifest / embedded tracks |
| **1–30 static publication PNG / SVG / PDF snapshots** | `igv-screenshots` (`igver 1.3.1`) | ~1.8 s/locus; includes built-in locus-verification & settle checks |
| **1–50 clickable, zoomable, single-file offline `igv.js` HTML** (variants, fusions, viral integrations, DMRs to email) | `igv-reports` (`github.com/sahuno/igv-reports-skill`) | ~1–3 s/locus; embeds BAM slices + `igv.js` in one emailable HTML |
| **50–5,000+ static IGV 2.19.8 PNGs + offline gallery / volcano manifest** | **This skill** (`scripts/igv_batch_turbo.py`) | **~0.4–1.2 s/locus** (**2.56× faster** than per-locus `new` slicing; scales linearly across SLURM arrays) |

## 1. Hill-Climbed Multi-Locus Mini-BAM Engine (`scripts/igv_batch_turbo.py`)

Benchmarked head-to-head on MSKCC `iris` (`cpushort`, 12 loci, 2 BAMs, IGV 2.19.8):
- Per-locus slice + `new`/`load` per locus: **3.14 s/locus** (37.63 s)
- Standard `igver 1.3.1`: **1.78 s/locus** (21.37 s)
- **Multi-Locus Mini-BAM (`igv_batch_turbo.py`)**: **1.23 s/locus** (14.72 s — **2.56× faster** than per-locus `new`, **1.45× faster** than `igver`, and ~0.4 s/locus amortized at 50 loci per JVM).

Why it is faster without sacrificing a single pixel of IGV 2.19.8 quality:
1. **Group by track set**: Loci sharing the same BAM tracks (e.g. same `(DMSO, Treatment)` pair in a multi-arm cohort) are chunked into batches of `--batch-size 50`.
2. **One sorted mini-BAM per track**: Each worker slices all 50 loci into **one** coordinate-sorted, indexed mini-BAM per BAM track inside node-local `$TMPDIR`, dropping splice-over host-gene alignments with zero aligned bases inside the target windows.
3. **Zero `new` / track reload**: IGV loads each mini-BAM **once** per JVM and runs `goto` → `setDataRange 0,<ymax>` → `snapshot` back-to-back.
4. **Deadlock-free isolation**: Every SLURM worker isolates IGV state in `$TMPDIR/igv_home` (`PORT_ENABLED=false`, `DEFAULT_GENOME_KEY=<genome>`, `SAM.MAX_VISIBLE_RANGE=50`, `SHOW_SINGLE_TRACK_PANE_KEY=false`), passes `--home "$TMPDIR/igv_home"` and `--igvDirectory "$TMPDIR/igv_home"`, and uses task-unique Xvfb displays (`100 + TASK_ID * 7 + BATCH_IDX`).
5. **Resumable & strided**: Strided assignment balances heavy/light loci across workers and skips existing valid PNGs (`>1 KB`).

### Quick Command (SLURM Array)

```bash
python3 scripts/igv_batch_turbo.py \
  --loci significant_loci.mm39.bed \
  --bam ctrl.bam --bam treatment.bam \
  --bed retroem_targets.bed --bed gencode.bed12 \
  --genome mm39 \
  --outdir igv_gallery \
  --batch-size 50 \
  --color-by FIRST_OF_PAIR_STRAND \
  --task-id "${SLURM_ARRAY_TASK_ID:-1}" \
  --task-max "${SLURM_ARRAY_TASK_COUNT:-1}"
```

## 2. Wire Directly into Interactive Dot Plots (`lab-figure-format`)

`igv_batch_turbo.py` emits `master_gallery_manifest.tsv` with `#uid`, `locus`, `chr`, `start`, `end`, `window`, and `img_rel`. Pass it directly to `save_figure()`:

```python
save_figure(
    fig, "volcano_te", outdir="figures",
    data=df, link_key=["locus", "subfamily"],
    igv={
        "genome": "mm39",
        "manifest": "igv_gallery/master_gallery_manifest.tsv",
        "server_url": "http://127.0.0.1:8765",  # live <20 ms fallback for un-rendered dots
    },
)
```

Clicking any dot opens the pre-rendered IGV 2.19.8 PNG in 0 ms (with 2-Rep ↔ 6-Rep toggle, click-to-zoom loupe, and side-by-side 2-locus comparison on `Shift+Click`), and falls back seamlessly to live streaming for any of the remaining 50,000 loci.

## 3. Standalone Offline HTML Gallery Rules (>100 Loci)
- For small cohorts (≤50 loci), base64-inlined single-file HTML is convenient.
- For large galleries (>100 loci), keep 300 DPI PNGs on disk (`png/<group>/...png`) with `<img loading="lazy">` and emit metadata as `data/gallery_data.js` (`window.GALLERY_DATA = ...`) rather than `fetch('*.json')` so the gallery opens directly via `file://` without CORS errors.
- Always run a 5-locus 1-task smoke test first, visually inspect one PNG (`read_file`), and assert `100%` PNG completeness (`>1 KB`) before building the final gallery.

## 4. Copy-Paste Prompt Playbook
Ready-to-use prompts chaining `igv-batch-gallery`, `igv-screenshots`, `igv-reports`, and `lab-figure-format` click-a-dot live IGV live in `science-skills/lab-figure-format/prompt_playbook.md`.
