#!/usr/bin/env bash
# Behavioural test suite for the bio-guardrails hooks.
# Author: Samuel Ahuno
#
# Usage:
#   ./tests/test_hooks.sh              # run with the default JSON backend
#   JSON_BACKEND=python3 ./tests/...   # force the python3 fallback path
#
# Exit codes under test: 0 = allow (warnings still print to stderr), 2 = block.

set -uo pipefail
HOOKS="$(cd "$(dirname "${BASH_SOURCE[0]}")/../hooks" && pwd)"
PASS=0; FAIL=0; FAILED_NAMES=()

# check <hook> <expected-exit> <name> <json>
check() {
  local hook="$1" want="$2" name="$3" json="$4"
  local got out
  out=$(printf '%s' "$json" | "$HOOKS/$hook" 2>&1); got=$?
  if [ "$got" -eq "$want" ]; then
    PASS=$((PASS+1)); printf '  \033[32mok\033[0m   %-58s (exit %d)\n' "$name" "$got"
  else
    FAIL=$((FAIL+1)); FAILED_NAMES+=("$name")
    printf '  \033[31mFAIL\033[0m %-58s want %d got %d\n' "$name" "$want" "$got"
    [ -n "$out" ] && printf '       └─ %s\n' "$(echo "$out" | head -1 | cut -c1-100)"
  fi
}

bash_cmd() { printf '{"tool_name":"Bash","tool_input":{"command":"%s"}}' "$1"; }
write_file() { printf '{"tool_name":"Write","tool_input":{"file_path":"%s","content":"%s"}}' "$1" "${2:-x}"; }

echo "=== block-dangerous-commands ==="
check block-dangerous-commands.sh 0 "benign command"            "$(bash_cmd 'echo hello')"
check block-dangerous-commands.sh 2 "rm -rf on data root"        "$(bash_cmd 'rm -rf /data1/greenbab/db')"
check block-dangerous-commands.sh 2 "rm -rf ."                   "$(bash_cmd 'rm -rf .')"
check block-dangerous-commands.sh 2 "rm -rf ./"                  "$(bash_cmd 'rm -rf ./')"
check block-dangerous-commands.sh 2 "rm -rf .. then more"        "$(bash_cmd 'rm -rf .. && ls')"
check block-dangerous-commands.sh 2 "rm -rf *"                   "$(bash_cmd 'rm -rf *')"
check block-dangerous-commands.sh 2 "rm -rf ./*" "$(bash_cmd 'rm -rf ./*')"
check block-dangerous-commands.sh 2 "rm -rf ../*" "$(bash_cmd 'rm -rf ../*')"
check block-dangerous-commands.sh 2 "rm -rf .*" "$(bash_cmd 'rm -rf .*')"
check block-dangerous-commands.sh 2 "rm -rf */" "$(bash_cmd 'rm -rf */')"
check block-dangerous-commands.sh 2 "rm -rf ../.." "$(bash_cmd 'rm -rf ../..')"
check block-dangerous-commands.sh 2 "rm -rf .git" "$(bash_cmd 'rm -rf .git')"
check block-dangerous-commands.sh 2 "rm -rf ~" "$(bash_cmd 'rm -rf ~')"
check block-dangerous-commands.sh 2 "rm -rf /" "$(bash_cmd 'rm -rf /')"
check block-dangerous-commands.sh 2 "rm -rf quoted dot" "$(bash_cmd 'rm -rf "."')"
check block-dangerous-commands.sh 0 "rm -rf sibling folder" "$(bash_cmd 'rm -rf ../release-desk')"
check block-dangerous-commands.sh 0 "rm -rf two dot folders" "$(bash_cmd 'rm -rf .data/e2e .data/e2e-files')"
check block-dangerous-commands.sh 0 "rm -rf glob in a subfolder" "$(bash_cmd 'rm -rf build/*')"
check block-dangerous-commands.sh 0 "rm -rf dot-named folder"    "$(bash_cmd 'rm -rf .pytest_cache')"
check block-dangerous-commands.sh 0 "rm -rf ./build"             "$(bash_cmd 'rm -rf ./build')"
check block-dangerous-commands.sh 0 "rm -rf .next then build"    "$(bash_cmd 'rm -rf .next && npx next build')"
check block-dangerous-commands.sh 2 "snakemake --reason"         "$(bash_cmd 'snakemake --reason -n')"

echo "=== block-raw-data-writes ==="
check block-raw-data-writes.sh 0 "write to processed"            "$(write_file 'data/processed/hg38/a.hg38.bed')"
check block-raw-data-writes.sh 2 "write into data/raw"           "$(write_file 'data/raw/sample.fastq')"

echo "=== enforce-genome-tag ==="
check enforce-genome-tag.sh 0 "tagged bam (dot convention)"       "$(write_file 'data/processed/hg38/p01.hg38.sorted.bam')"
check enforce-genome-tag.sh 0 "non-genomic file exempt"           "$(write_file 'src/01_align.py')"
check enforce-genome-tag.sh 0 "raw fastq exempt"                  "$(write_file 'data/raw/s.fastq')"
check enforce-genome-tag.sh 2 "untagged bam"                      "$(write_file 'results/aligned.bam')"
check enforce-genome-tag.sh 0 "untagged scratch file (Write)"     "$(write_file '/tmp/n.bed')"
check enforce-genome-tag.sh 0 "untagged scratch file (Bash -o)"   "$(bash_cmd 'curl -s https://example.org/y -o /tmp/genes.gtf')"
check enforce-genome-tag.sh 2 "untagged project file (Bash >)"    "$(bash_cmd 'bedtools merge -i a.bed > results/merged.bed')"

echo "=== validate-reference-genome: single build (allow) ==="
check validate-reference-genome.sh 0 "one build, dot form"        "$(bash_cmd 'samtools sort a.hg38.bam')"
check validate-reference-genome.sh 0 "one build, dir form"        "$(bash_cmd 'samtools sort data/processed/hg38/a.bam')"

echo "=== validate-reference-genome: CROSS-SPECIES (must block, all delimiters) ==="
check validate-reference-genome.sh 2 "cross-species, slash form"  "$(bash_cmd 'samtools merge o.bam data/processed/hg38/a.bam data/processed/mm10/b.bam')"
check validate-reference-genome.sh 2 "cross-species, underscore"  "$(bash_cmd 'samtools merge o.bam s_hg38_a.bam s_mm10_b.bam')"
check validate-reference-genome.sh 2 "cross-species, DOT form"    "$(bash_cmd 'samtools merge o.bam s.hg38.bam s.mm10.bam')"

echo "=== validate-reference-genome: same-species build mix (must block) ==="
check validate-reference-genome.sh 2 "mm10+mm39, dot form"        "$(bash_cmd 'bedtools intersect -a x.mm10.bed -b y.mm39.bed')"
check validate-reference-genome.sh 2 "mm10+mm39, underscore"      "$(bash_cmd 'bedtools intersect -a x_mm10_a.bed -b y_mm39_b.bed')"

echo "=== validate-reference-genome: liftOver must be ALLOWED (CLAUDE.md mandates it) ==="
check validate-reference-genome.sh 0 "liftOver invocation"        "$(bash_cmd 'liftOver in.mm39.bed mm39ToMm10.chain out.mm10.bed unmapped.bed')"
check validate-reference-genome.sh 0 "CrossMap invocation"        "$(bash_cmd 'CrossMap.py bed mm39ToMm10.chain in.mm39.bed out.mm10.bed')"
check validate-reference-genome.sh 0 "mandated _to_ filename"     "$(bash_cmd 'wc -l s.mm39_to_mm10.lifted.bed')"
check validate-reference-genome.sh 0 "explicit ALLOW_BUILD_MIX"   "$(bash_cmd 'ALLOW_BUILD_MIX=1 bedtools intersect -a x.mm10.bed -b y.mm39.bed')"
check validate-reference-genome.sh 2 "cross-species NOT exempt by liftOver" "$(bash_cmd 'liftOver in.hg38.bed hg38ToMm10.chain out.mm10.bed')"

echo "=== validate-reference-genome: config content (must judge the WRITE, not the disk) ==="
TMPD=$(mktemp -d)
printf 'fasta: /ref/hg38/g.fa\n' > "$TMPD/single.yaml"
printf 'fasta: /ref/hg38/g.fa\ngtf: /ref/mm10/a.gtf\n' > "$TMPD/mixed.yaml"
check validate-reference-genome.sh 2 "fresh Write of mixed-build config" \
  "$(printf '{"tool_name":"Write","tool_input":{"file_path":"%s/new.yaml","content":"fasta: /ref/hg38/g.fa\\ngtf: /ref/mm10/a.gtf\\n"}}' "$TMPD")"
check validate-reference-genome.sh 2 "Edit introducing a second build" \
  "$(printf '{"tool_name":"Edit","tool_input":{"file_path":"%s/single.yaml","old_string":"fasta: /ref/hg38/g.fa","new_string":"fasta: /ref/hg38/g.fa\\ngtf: /ref/mm10/a.gtf"}}' "$TMPD")"
check validate-reference-genome.sh 0 "Edit REMOVING a build (no false positive)" \
  "$(printf '{"tool_name":"Edit","tool_input":{"file_path":"%s/mixed.yaml","old_string":"gtf: /ref/mm10/a.gtf\\n","new_string":""}}' "$TMPD")"
check validate-reference-genome.sh 0 "single-build Write still allowed" \
  "$(printf '{"tool_name":"Write","tool_input":{"file_path":"%s/ok.yaml","content":"fasta: /ref/hg38/g.fa\\n"}}' "$TMPD")"
check validate-reference-genome.sh 0 "databases_config.yaml exempt" \
  "$(printf '{"tool_name":"Write","tool_input":{"file_path":"%s/databases_config.yaml","content":"hg38: x\\nmm10: y\\n"}}' "$TMPD")"
rm -rf "$TMPD"

echo "=== log-slurm-submission (logger: never blocks, must actually write) ==="
LOGD=$(mktemp -d)
PAYLOAD='{"tool_name":"mcp__slurm__slurm_submit_job","cwd":"/proj","tool_input":{},"tool_response":"{\"result\":\"{\\\"submitted\\\":true,\\\"job_id\\\":\\\"999\\\",\\\"job_name\\\":\\\"t\\\",\\\"dry_run\\\":false}\"}"}'
SLURM_JOB_LOG="$LOGD/s.md" check log-slurm-submission.sh 0 "logger never blocks" "$PAYLOAD"
printf '%s' "$PAYLOAD" | SLURM_JOB_LOG="$LOGD/s.md" "$HOOKS/log-slurm-submission.sh" >/dev/null 2>&1
if grep -q '999' "$LOGD/s.md" 2>/dev/null; then
  PASS=$((PASS+1)); printf '  \033[32mok\033[0m   %-58s\n' "logger writes the job id"
else
  FAIL=$((FAIL+1)); FAILED_NAMES+=("logger writes the job id")
  printf '  \033[31mFAIL\033[0m %-58s\n' "logger writes the job id"
fi
check log-slurm-submission.sh 0 "malformed payload does not crash" '{"tool_response":"not json"}'
rm -rf "$LOGD"

echo "=== suggest-project-init (SessionStart: speak only with evidence) ==="
SPD=$(mktemp -d); ORIG=$PWD
speaks() { ( cd "$1" && "$HOOKS/suggest-project-init.sh" ) | grep -qc . ; }
mkdir -p "$SPD/bare" "$SPD/proj" "$SPD/named"
touch "$SPD/proj/config.yaml"
touch "$SPD/named/config.yaml" "$SPD/named/CLAUDE.md"
for case in "bare:silent" "proj:speaks" "named:silent"; do
  d=${case%%:*}; want=${case##*:}
  out=$( cd "$SPD/$d" && "$HOOKS/suggest-project-init.sh" 2>&1 )
  got=$([ -n "$out" ] && echo speaks || echo silent)
  if [ "$got" = "$want" ]; then PASS=$((PASS+1)); printf '  \033[32mok\033[0m   %-58s (%s)\n' "SessionStart in $d/" "$got"
  else FAIL=$((FAIL+1)); FAILED_NAMES+=("SessionStart $d"); printf '  \033[31mFAIL\033[0m %-58s want %s got %s\n' "SessionStart in $d/" "$want" "$got"; fi
done
cd "$ORIG"; rm -rf "$SPD"

echo "=== mosdepth-scope-warning (warns, never blocks) ==="
# The hook always exits 0, so the exit code alone proves nothing: also assert
# whether it printed the warning.
MSD=$(mktemp -d)
printf 'chrHTLV1\t0\t9000\nchrEBV\t0\t171823\n' > "$MSD/viral.bed"
printf '#chrom\tstart\tend\nchr1\t0\t1000\nchrEBV\t0\t171823\n' > "$MSD/host.bed"
# mosdepth_case <name> <want: warns|silent> <command>
mosdepth_case() {
  local name="$1" want="$2" cmd="$3" out rc got
  out=$(bash_cmd "$cmd" | "$HOOKS/mosdepth-scope-warning.sh" 2>&1 >/dev/null); rc=$?
  got=$(printf '%s' "$out" | grep -q '\[mosdepth-scope-warning\]' && echo warns || echo silent)
  if [ "$rc" -eq 0 ] && [ "$got" = "$want" ]; then
    PASS=$((PASS+1)); printf '  \033[32mok\033[0m   %-58s (%s)\n' "$name" "$got"
  else
    FAIL=$((FAIL+1)); FAILED_NAMES+=("$name")
    printf '  \033[31mFAIL\033[0m %-58s want %s/exit 0, got %s/exit %d\n' "$name" "$want" "$got" "$rc"
  fi
}
mosdepth_case "viral-only --by BED warns"       warns  "mosdepth --by $MSD/viral.bed out s.bam"
mosdepth_case "BED with a host contig is silent" silent "mosdepth --by $MSD/host.bed out s.bam"
mosdepth_case "no --by is silent"                silent "mosdepth out s.bam"
mosdepth_case "shell-variable BED path skipped"  silent 'mosdepth --by $BED out s.bam'
mosdepth_case "missing BED file skipped"         silent "mosdepth --by $MSD/absent.bed out s.bam"
mosdepth_case "non-mosdepth command is silent"   silent "samtools depth $MSD/viral.bed"
rm -rf "$MSD"

echo "=== warn-only hooks (must never block) ==="
check warn-absolute-paths.sh    0 "absolute path warns only"      "$(write_file 'src/a.py' 'p = \"/data1/x\"')"
check block-hardcoded-contigs.sh 0 "hardcoded contigs warn only"  "$(write_file 'src/a.py' 'chroms = [\"chr1\",\"chr2\"]')"
check validate-yaml.sh          0 "bad yaml warns only"           "$(write_file 'config.yaml' 'a: [1')"

echo
echo "──────────────────────────────────────────────────────────────"
printf 'passed %d   failed %d\n' "$PASS" "$FAIL"
if [ "$FAIL" -gt 0 ]; then
  printf 'failing: %s\n' "${FAILED_NAMES[*]}"
  exit 1
fi
