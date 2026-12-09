#!/bin/bash
# Author: Samuel Ahuno
# Date: 2026-12-08
# Purpose: sort, bgzip and tabix-index the mm39 UCSC rmsk table dump into a NEW derived file; the original is never modified.
#SBATCH --job-name=index_mm39_rmsk
#SBATCH --partition=componc_cpu
#SBATCH --account=greenbab
#SBATCH --cpus-per-task=1
#SBATCH --mem-per-cpu=4000
#SBATCH --time=01:00:00
#SBATCH --output=/data1/greenbab/users/ahunos/apps/llm_configs/logs/index_mm39_rmsk_%j.log
set -euo pipefail
unset SLURM_MEM_PER_NODE
export PATH=/data1/greenbab/users/ahunos/apps/htslib-1.20:$PATH

log() { echo "[$(date '+%F %T')] $*"; }
SRC=/data1/greenbab/database/RepeatMaskerDB/ucsc/mm39/mm39_repeatMasker_UCSC.bed
OUT=${SRC%.bed}.sorted.bed.gz
TMPOUT=$OUT.partial.$SLURM_JOB_ID

log "=== Session ==="
log "host=$(hostname) job=$SLURM_JOB_ID bgzip=$(bgzip --version | head -1) tabix=$(tabix --version | head -1)"
log "src=$SRC out=$OUT"
[ -e "$OUT" ] && { log "ERROR: $OUT already exists; refusing to overwrite"; exit 1; }
[ -e "$OUT.tbi" ] && { log "ERROR: $OUT.tbi already exists; refusing to overwrite"; exit 1; }

log "=== Load ==="
HDR=$(head -1 "$SRC")
case "$HDR" in '#'*) log "header ok: starts with #";; *) log "ERROR: first line is not a # header"; exit 1;; esac
N_IN=$(tail -n +2 "$SRC" | wc -l)
log "data rows in: $N_IN"

log "=== Sort (LC_ALL=C, chrom col 6, start col 7, end col 8) + bgzip ==="
SORT_TMP=$(mktemp -d)
trap 'rm -rf "$SORT_TMP" "$TMPOUT"' EXIT
{ printf '%s\n' "$HDR"; tail -n +2 "$SRC" | LC_ALL=C sort -S 2G -T "$SORT_TMP" -k6,6 -k7,7n -k8,8n; } | bgzip -c > "$TMPOUT"
mv "$TMPOUT" "$OUT"
log "wrote $OUT ($(stat -c %s "$OUT") bytes)"

log "=== Index (tabix: seq=6 begin=7 end=8, 0-based half-open, comment #) ==="
tabix -0 -s 6 -b 7 -e 8 -c '#' "$OUT"
log "wrote $OUT.tbi ($(stat -c %s "$OUT.tbi") bytes)"

log "=== Verify ==="
N_OUT=$(zcat "$OUT" | tail -n +2 | wc -l)
log "data rows out: $N_OUT (in: $N_IN)"
[ "$N_IN" -eq "$N_OUT" ] || { log "ERROR: row count changed"; exit 1; }
[ "$(zcat "$OUT" | head -1)" = "$HDR" ] || { log "ERROR: header changed"; exit 1; }
N_CONTIGS=$(tabix -l "$OUT" | wc -l)
log "contigs in index: $N_CONTIGS"
N_CHR1=$(tabix "$OUT" chr1 | wc -l)
N_CHR1_SRC=$(awk -F'\t' '$6=="chr1"' "$SRC" | wc -l)
log "chr1 rows via tabix: $N_CHR1 ; via awk on source: $N_CHR1_SRC"
[ "$N_CHR1" -eq "$N_CHR1_SRC" ] || { log "ERROR: chr1 count mismatch"; exit 1; }
log "sha256: $(sha256sum "$OUT" | cut -d' ' -f1)  $OUT"
log "=== DONE: index_mm39_rmsk.sbatch completed successfully ==="
