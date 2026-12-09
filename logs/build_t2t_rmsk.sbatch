#!/bin/bash
# Author: Samuel Ahuno
# Date: 2026-12-08
# Purpose: build the T2T-CHM13 RepeatMasker BED (sorted, bgzipped, tabix-indexed) from the UCSC hub FASTA.
#SBATCH --job-name=build_t2t_rmsk
#SBATCH --partition=componc_cpu
#SBATCH --account=greenbab
#SBATCH --cpus-per-task=1
#SBATCH --mem-per-cpu=12000
#SBATCH --time=02:00:00
#SBATCH --output=/data1/greenbab/users/ahunos/apps/llm_configs/logs/build_t2t_rmsk_%j.out
set -euo pipefail
unset SLURM_MEM_PER_NODE
export PATH=/data1/greenbab/users/ahunos/apps/htslib-1.20:$PATH

REPO=/data1/greenbab/users/ahunos/apps/llm_configs
UCSC=/data1/greenbab/database/RepeatMaskerDB/ucsc/t2t
python3 "$REPO/logs/build_t2t_rmsk.py" \
    --input "$UCSC/hub_3671779_t2tRepeatMasker.gz" \
    --databases_yaml "$REPO/plugins/hpc-site/profiles/sites/mskcc-greenbaum/databases.yaml" \
    --genome t2t_CHM13v2_plusY \
    --output "$UCSC/chm13v2.0.t2t.RepeatMasker.sorted.bed.gz" \
    --log_dir "$REPO/logs"
