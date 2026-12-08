#!/bin/bash
#SBATCH --job-name=ref_sha256
#SBATCH --partition=componc_cpu
#SBATCH --account=greenbab
#SBATCH --cpus-per-task=1
#SBATCH --mem-per-cpu=2000
#SBATCH --time=01:00:00
#SBATCH --output=/data1/greenbab/users/ahunos/apps/llm_configs/logs/ref_sha256_%j.log
unset SLURM_MEM_PER_NODE
D=/data1/greenbab/users/ahunos/apps/llm_configs/logs
while IFS=$'\t' read -r n f; do
  printf '%s\t%s\t%s\n' "$n" "$(sha256sum "$f" | cut -d' ' -f1)" "$f"
done < $D/ref_fastas.tsv > $D/ref_checksums.tsv
echo DONE
