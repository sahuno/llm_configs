#!/bin/bash
# Author: Samuel Ahuno
# Date: 2026-12-08
# Purpose: compare the repeatmasker.org and UCSC RepeatMasker files registered in databases.yaml, one run per build.
#SBATCH --job-name=cmp_repeat_src
#SBATCH --partition=componc_cpu
#SBATCH --account=greenbab
#SBATCH --cpus-per-task=1
#SBATCH --mem-per-cpu=24000
#SBATCH --time=02:00:00
#SBATCH --output=/data1/greenbab/users/ahunos/apps/llm_configs/logs/compare_repeat_sources_%j.out
set -uo pipefail
unset SLURM_MEM_PER_NODE

REPO=/data1/greenbab/users/ahunos/apps/llm_configs
OUT=$REPO/results/20261208_repeat_source_comparison
mkdir -p "$OUT"
rc=0
for g in hg38 mm10; do
  python3 "$REPO/logs/compare_repeat_sources.py" \
      --databases_yaml "$REPO/plugins/hpc-site/profiles/sites/mskcc-greenbaum/databases.yaml" \
      --genome "$g" --out_dir "$OUT" --log_dir "$REPO/logs" || rc=1
done
exit $rc
