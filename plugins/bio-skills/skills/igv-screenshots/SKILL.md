---
name: igv-screenshots
description: |
  This skill generates static publication-quality IGV screenshots (PNG/SVG/PDF)
  using igver 1.3.1 for small-to-medium locus sets (1-30 regions).
  Use when user asks to "take IGV screenshot", "IGV snapshot", "visualize BAM
  in IGV", "igver screenshot", "show me the reads at", "screenshot genomic
  region", "visualize methylation in IGV", "IGV plot of BAM", "generate IGV
  images", "screenshot structural variant", or "haplotype visualization in IGV".
  DO NOT use for clickable/offline igv.js HTML reports (use igv-reports),
  large 50-5,000 locus SLURM galleries (use igv-batch-gallery), or instant
  click-a-dot IGV inside scatter/volcano plots (use lab-figure-format IGV bridge).
version: 2.0.0
author: Samuel Ahuno
---

# IGV Screenshots with igver (1.3.1+)

Generate verified, publication-quality static IGV screenshots (`png`, `svg`, `pdf`) programmatically from BAM/bigWig/BED/VCF files using [igver](https://github.com/sahuno/igver).

## Which IGV Tool Should You Use? (No Overlap)

| Need | Use this skill / engine | Why |
|---|---|---|
| **1–30 static publication PNG / SVG / PDF screenshots** | **This skill (`igv-screenshots` / `igver 1.3.1`)** | Verified locus check, isolated `$TMPDIR` IGV home, SVG/PDF export, `-j` parallel JVMs |
| **50–5,000+ static PNGs on SLURM / offline gallery** | `igv-batch-gallery` (`igv_batch_turbo.py`) | **2.56× faster** Multi-Locus Mini-BAM engine + resumable gallery manifest |
| **1–50 clickable, zoomable, single-file offline `igv.js` HTML** | `igv-reports` (`github.com/sahuno/igv-reports-skill`) | Self-contained emailable HTML with embedded BAM slices + cohort verifiers |
| **Click any dot on a 50,000-locus volcano/scatter plot → instant IGV** | `lab-figure-format` (`igv_bridge.py` + `igv_locus_server.py`) | **~9–20 ms/click** live Canvas IGV tracks over SSH tunnel + 0 ms pre-rendered PNG loupe |

## Required Information

1. **Input files**: BAM/bigWig/VCF/BED path(s), or a `.txt` track list (one path per line). Each BAM must have a `.bai` index.
2. **Regions**: BED file (with `#` header), region `.txt` (`chr1:start-end<TAB>UID`), or inline `chr:start-end`.
3. **Genome**: `hg38`, `hg19`, `mm10`, `mm39`, `hs1` (aliases in `references/genome-aliases.md`).
4. **Visualization type**:
   - Standard alignment (`squish`, `-p 200`, `--dpi 300`)
   - ONT/PacBio methylation (**safe default**: `collapse`, `-p 300`, `--dpi 300`, `--color-by BASE_MODIFICATION`, 2 representative BAMs — **never** combine `expand` + `-p 1000` + `--dpi 600` on large ONT BAMs; see `references/gotchas.md`)
   - Per-CpG methylation across all replicates (use modkit bigWigs + `-c` with `setDataRange 0,100`)
   - Haplotagged reads (`group TAG HP` + `colorBy TAG HP`)
5. **Output directory**: `IGV_{genome}_{description}` (e.g., `IGV_mm39_ERVK_methylation`).

## Pre-flight Checks

```bash
# 1. Confirm BAM vs BED chromosome naming (chr1 vs 1)
samtools view -H sample.bam | grep @SQ | head -3
head -3 regions.bed

# 2. Confirm BAM index exists
ls -lh sample.bam.bai

# 3. Check region count (>50 regions -> switch to igv-batch-gallery!)
wc -l regions.bed
```

## Script Templates (igver 1.3.1+ & Local Lab SIF)

On MSKCC HPC, prefer the local SIF `/data1/greenbab/software/images/igver_latest.sif` (points to `igver_1.3.1_igv2.19.8.sif`) over `docker://sahuno/igver:latest` to avoid pull latency.

**Opt-in IGV 3.0.0-beta.9 image (added 2026-12-12).** `igver_latest.sif` stays on IGV 2.19.8 (the default for all lab figures). To try the IGV 3 beta, swap only the image path: `/data1/greenbab/software/images/igver_1.3.1_igv3.0.0-beta.9.sif` (same igver 1.3.1, same commands, same `--no-singularity` rule; inside it `/opt/IGV_2.19.8` is a symlink to `/opt/IGV_3.0.0-beta.9`, and `/opt/IGV_VERSION` names the real version). Use it only when the user asks for IGV 3 or the beta: its PNGs are 1150x400 where 2.19.8 gives 1150x512, and the coverage track draws fewer coloured mismatch bars, so do not mix the two images within one figure set. Say which IGV version made a figure when you report it. There is no final IGV 3.0.0 release yet. Gate (2026-12-12, igver e2e suite, 33 cases): 33/33 on the 2.19.8 image, 31/33 on the beta image; the 2 misses (E1, E8) still wrote their PNGs and fail only a log check, because IGV 3 prints `Loading genome:` twice per run.

### Standard Screenshot

```bash
#!/bin/bash
set -euo pipefail

BAM="<BAM_PATH>"
REGIONS="<REGIONS_PATH>"
OUTDIR="IGV_<GENOME>_<DESCRIPTION>"
GENOME="<GENOME>"  # hg38, hg19, mm10, mm39
IGVER_SIF="/data1/greenbab/software/images/igver_latest.sif"

mkdir -p "${OUTDIR}"

apptainer exec \
    --bind /data1/greenbab \
    "${IGVER_SIF}" \
    igver \
        --input "${BAM}" \
        --regions "${REGIONS}" \
        --output "${OUTDIR}" \
        --genome "${GENOME}" \
        --dpi 300 \
        --overlap-display squish \
        --max-panel-height 200 \
        --jobs 2 \
        --stall-timeout 300 \
        --no-singularity \
        --format png
```

### ONT / PacBio Methylation Screenshot (Gotcha-Safe Settings)

> **Critical (`references/gotchas.md`):** On ~100 GB ONT modBaseCalls BAMs, `expand` + `-p 1000` + `--dpi 600` hangs IGV for 45+ minutes. Use 2 representative BAMs with `collapse`, `-p 300`, `--dpi 300`, and `--color-by BASE_MODIFICATION` (8 regions finish in ~30 s). For comparing all replicates, render modkit bigWigs with `setDataRange 0,100`.

```bash
#!/bin/bash
set -euo pipefail

CTRL_BAM="<CTRL_ONT_BAM>"
TRT_BAM="<TRT_ONT_BAM>"
REGIONS="<REGIONS_PATH>"
OUTDIR="IGV_hg38_methylation"
IGVER_SIF="/data1/greenbab/software/images/igver_latest.sif"

mkdir -p "${OUTDIR}"

apptainer exec \
    --bind /data1/greenbab \
    "${IGVER_SIF}" \
    igver \
        --input "${CTRL_BAM}" "${TRT_BAM}" \
        --regions "${REGIONS}" \
        --output "${OUTDIR}" \
        --genome hg38 \
        --color-by BASE_MODIFICATION \
        --overlap-display collapse \
        --max-panel-height 300 \
        --dpi 300 \
        --jobs 2 \
        --stall-timeout 300 \
        --no-singularity \
        --format png
```

**Methylation colors**: Red = methylated CpG (5mC), Blue = unmethylated CpG.

### Methylation BigWig Comparison (All Replicates, Shared Y-Axis)

```bash
echo "setDataRange 0,100" > "${OUTDIR}/igv_bw_range.txt"
# Pass: --igv-config "${OUTDIR}/igv_bw_range.txt" --dpi 300
```

### Haplotype Screenshot

```bash
cat > "${OUTDIR}/igv_haplotype_cmds.txt" << 'EOF'
group TAG HP
colorBy TAG HP
sort READNAME
EOF
# Pass: --igv-config "${OUTDIR}/igv_haplotype_cmds.txt"
```

## CLI Options (`igver 1.3.1+`)

| Flag | Description | Default |
|---|---|---|
| `-i`, `--input` | BAM/BEDPE/VCF/bigWig file(s), or `.txt` track list | *required* |
| `-r`, `--regions` | `chr1:100-200`, `.txt`, or `.bed` | *required* |
| `-o`, `--output` | Output directory | `/tmp` |
| `-g`, `--genome` | Reference genome (aliases supported) | `hg19` |
| `--color-by` | IGV `colorBy` enum (`BASE_MODIFICATION`, `FIRST_OF_PAIR_STRAND`, `'TAG HP'`, …) | *none* |
| `--methylation` / `--meth` | Alias for `--color-by BASE_MODIFICATION` (does NOT change display/panel/dpi) | *off* |
| `-d`, `--overlap-display` | `squish`, `collapse`, or `expand` (applied to BAM tracks only since 1.2.3) | `squish` |
| `-p`, `--max-panel-height` | Max pixel height per track panel | `200` |
| `--dpi` | Output DPI | `300` |
| `-c`, `--igv-config` | Raw IGV batch commands file (injected before each snapshot) | *none* |
| `--igv-prefs` | Extra `KEY=VALUE` IGV preferences file (run uses fresh `$TMPDIR` IGV dir) | *none* |
| `-j`, `--jobs` | Parallel IGV JVM workers (budget ~4–8 GB RAM per JVM) | `1` |
| `--stall-timeout` | Kill hung headless IGV dialog after N sec and retry missing regions | `600` |
| `-f`, `--format` | `png`, `svg`, or `pdf` | `png` |
| `--no-singularity` | Mandatory inside Apptainer/Singularity | `false` |

## Recommended Settings by Data Type

| Data Type | `-d` | `-p` | `--dpi` | Extra flags |
|---|---|---|---|---|
| Short-read WGS/WES/RNA | `squish` | `200` | `300` | `--color-by FIRST_OF_PAIR_STRAND` (stranded RNA) |
| Long-read ONT per-read 5mC (≤2 BAMs) | `collapse` | `300` | `300` | `--color-by BASE_MODIFICATION` |
| ONT methylation bigWigs (all reps) | `squish` | `200` | `300` | `-c` with `setDataRange 0,100` |
| Haplotagged reads | `squish` | `400` | `300` | `-c` with `group TAG HP` + `colorBy TAG HP` |
| >50 loci / full cohort | — | — | — | **Switch to `igv-batch-gallery` (`igv_batch_turbo.py`)** |

## Resources

- **Known failure modes (read before ONT / HPC runs):** `references/gotchas.md`
- **Genome aliases:** `references/genome-aliases.md`
- **IGV batch commands:** `references/igv-batch-commands.md`
- **igver source:** `tools.igver_src` in `$SITE_CONFIG/paths.yaml` (https://github.com/sahuno/igver)
