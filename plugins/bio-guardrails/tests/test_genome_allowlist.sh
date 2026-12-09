#!/usr/bin/env bash
# Tests for the mention-only allowlist in validate-reference-genome.sh.
# Author: Samuel Ahuno
# Date: 2026-12-08
#
# Purpose: the hook reads command TEXT, so read-only commands that merely name
# a mouse and a human build (git commit message, ls, grep, [ -e ]) used to be
# blocked. is_mention_only() exempts a short allowlist. This file pins both
# sides: what is now allowed, and the commands that MUST stay blocked.
#
# Usage: ./tests/test_genome_allowlist.sh   (exit 0 = all pass, 1 = any failure)
# Exit codes under test: 0 = allow, 2 = block.
# JSON note: a literal \n in a command string is a newline once decoded; a
# literal \\ is one backslash.

set -uo pipefail

# Run the whole file once per JSON backend: auto (jq, with python3 fallback),
# jq forced, python3 forced. hooks/lib/json.sh reads JSON_BACKEND.
if [ -z "${_ALLOWLIST_INNER:-}" ]; then
  rc=0
  for b in auto jq python3; do
    case "$b" in
      jq)      command -v jq >/dev/null 2>&1      || { echo "(skip backend jq: not installed)"; continue; } ;;
      python3) command -v python3 >/dev/null 2>&1 || { echo "(skip backend python3: not installed)"; continue; } ;;
    esac
    echo "################ JSON backend: $b ################"
    if [ "$b" = auto ]; then _ALLOWLIST_INNER=1 env -u JSON_BACKEND bash "$0"
    else _ALLOWLIST_INNER=1 JSON_BACKEND="$b" bash "$0"; fi || rc=1
  done
  exit $rc
fi
BACKEND="${JSON_BACKEND:-auto}"
HOOKS="$(cd "$(dirname "${BASH_SOURCE[0]}")/../hooks" && pwd)"
HOOK=validate-reference-genome.sh
PASS=0; FAIL=0; FAILED_NAMES=()

check() {
  local want="$1" name="$2" json="$3" got out
  out=$(printf '%s' "$json" | "$HOOKS/$HOOK" 2>&1); got=$?
  if [ "$got" -eq "$want" ]; then
    PASS=$((PASS+1)); printf '  \033[32mok\033[0m   %-62s (exit %d)\n' "$name" "$got"
  else
    FAIL=$((FAIL+1)); FAILED_NAMES+=("$name")
    printf '  \033[31mFAIL\033[0m %-62s want %d got %d\n' "$name" "$want" "$got"
    [ -n "$out" ] && printf '       └─ %s\n' "$(echo "$out" | head -1 | cut -c1-100)"
  fi
}
bash_cmd() { printf '{"tool_name":"Bash","tool_input":{"command":"%s"}}' "$1"; }

echo "=== ALLOWED: read-only / metadata commands that only name builds ==="
check 0 "git commit -m naming mouse + human builds" "$(bash_cmd 'git commit -m update db/mm10/a.fa and db/hg38/a.fa')"
check 0 "git commit -F message file"                "$(bash_cmd 'git commit -F notes_mm10_hg38.txt')"
check 0 "git -C <dir> log"                          "$(bash_cmd 'git -C /data1/db log -- ref/mm10/a.fa ref/hg38/b.fa')"
check 0 "git add mouse + human paths"               "$(bash_cmd 'git add logs/mm10_a.txt logs/hg38_b.txt')"
check 0 "git diff mouse + human paths"              "$(bash_cmd 'git diff -- ref/mm39/x ref/hg38/x')"
check 0 "ls mouse + human dirs"                     "$(bash_cmd 'ls -l db/mm10/ db/hg38/')"
check 0 "grep for mouse + human names in a file"    "$(bash_cmd 'grep -n x a.mm10.bed b.hg38.bed')"
check 0 "[ -e ] existence check, two builds"        "$(bash_cmd '[ -e db/mm39/a.fa -a -e db/hg38/a.fa ]')"
check 0 "test -f existence check, two builds"                   "$(bash_cmd 'test -f db/mm10/a.fa db/hg38/a.fa')"

echo "=== MUST STAY BLOCKED: data processing across species ==="
check 2 "samtools merge mouse + human BAMs"         "$(bash_cmd 'samtools merge o.bam s.mm10.bam s.hg38.bam')"
check 2 "samtools merge, dir form"                  "$(bash_cmd 'samtools merge o.bam data/processed/mm39/a.bam data/processed/hg38/b.bam')"
check 2 "bedtools intersect mouse x human"          "$(bash_cmd 'bedtools intersect -a a.mm10.bed -b b.hg38.bed')"
check 2 "cp (not on allowlist) mouse + human"       "$(bash_cmd 'cp db/mm10/a.fa db/hg38/a.fa')"
check 2 "cat (not on allowlist) mouse + human"      "$(bash_cmd 'cat a.mm10.bed b.hg38.bed')"

echo "=== MUST STAY BLOCKED: allowlisted verb chained to a real command ==="
check 2 "ls && samtools merge"                      "$(bash_cmd 'ls && samtools merge o.bam s.mm10.bam s.hg38.bam')"
check 2 "ls ; samtools merge"                       "$(bash_cmd 'ls ; samtools merge o.bam s.mm10.bam s.hg38.bam')"
check 2 "ls | xargs samtools merge"                 "$(bash_cmd 'ls s.mm10.bam s.hg38.bam | xargs samtools merge o.bam')"
check 2 "ls || samtools merge"                      "$(bash_cmd 'ls || samtools merge o.bam s.mm10.bam s.hg38.bam')"
check 2 "ls & background samtools merge"            "$(bash_cmd 'ls & samtools merge o.bam s.mm10.bam s.hg38.bam')"
check 2 "newline-separated second command"          "$(bash_cmd 'ls\nsamtools merge o.bam s.mm10.bam s.hg38.bam')"
check 2 "git log then samtools merge (newline)"     "$(bash_cmd 'git log\nsamtools merge o.bam s.mm10.bam s.hg38.bam')"
check 2 "[ -e ] && samtools merge"                  "$(bash_cmd '[ -e a.mm10.bam ] && samtools merge o.bam a.mm10.bam b.hg38.bam')"
check 2 "test -e || samtools merge"                 "$(bash_cmd 'test -e a.mm10.bam || samtools merge o.bam a.mm10.bam b.hg38.bam')"
check 2 "grep ; samtools merge"                     "$(bash_cmd 'grep x f ; samtools merge o.bam s.mm10.bam s.hg38.bam')"
check 2 "command substitution \$(...)"              "$(bash_cmd 'ls $(samtools merge o.bam s.mm10.bam s.hg38.bam)')"
check 2 "backtick substitution"                     "$(bash_cmd 'ls `samtools merge o.bam s.mm10.bam s.hg38.bam`')"
check 2 "redirect to a build-named output"          "$(bash_cmd 'grep chr1 a.mm10.bed b.hg38.bed > merged.bed')"
check 2 "input redirect / process substitution"     "$(bash_cmd 'grep x < a.mm10.bed b.hg38.bed')"
check 2 "git with -c (can run other programs)"      "$(bash_cmd 'git -c core.pager=samtools log a.mm10.bam b.hg38.bam')"
check 2 "git rebase --exec (not allowlisted)"       "$(bash_cmd 'git rebase --exec samtools a.mm10.bam b.hg38.bam')"
check 2 "git grep (can open a pager, not allowlisted)" "$(bash_cmd 'git grep -O samtools a.mm10.bam b.hg38.bam')"
check 2 "env-prefixed command"                      "$(bash_cmd 'FOO=1 samtools merge o.bam s.mm10.bam s.hg38.bam')"
check 2 "verb only as a substring (lsof)"           "$(bash_cmd 'lsof a.mm10.bam b.hg38.bam')"

check 2 "backslash alone (no newline)"             "$(bash_cmd 'ls a.mm10.bam\\ b.hg38.bam')"
check 2 "carriage return alone"                     "$(bash_cmd 'ls a.mm10.bam\rsamtools merge b.hg38.bam')"
check 2 "dollar alone (variable)"                   "$(bash_cmd 'ls $HOME/a.mm10.bam b.hg38.bam')"
check 2 "open paren alone"                          "$(bash_cmd 'ls (a.mm10.bam b.hg38.bam')"
check 2 "close paren alone"                         "$(bash_cmd 'ls a.mm10.bam) b.hg38.bam')"
check 2 "open brace alone"                          "$(bash_cmd 'ls {a.mm10.bam b.hg38.bam')"
check 2 "close brace alone"                         "$(bash_cmd 'ls a.mm10.bam} b.hg38.bam')"
check 2 "env prefix on an allowlisted verb"         "$(bash_cmd 'GIT_EXTERNAL_DIFF=samtools git diff a.mm10.bam b.hg38.bam')"

echo "=== MUST STAY BLOCKED: git options that run a program or write a file ==="
check 2 "git fetch --upload-pack runs a program"    "$(bash_cmd 'git fetch --upload-pack=samtools a.mm10.bam b.hg38.bam')"
check 2 "git fetch (removed from allowlist)"        "$(bash_cmd 'git fetch origin a.mm10.bam b.hg38.bam')"
check 2 "git push --exec (removed from allowlist)"  "$(bash_cmd 'git push --exec=samtools . a.mm10.bam b.hg38.bam')"
check 2 "git push --receive-pack"                   "$(bash_cmd 'git push --receive-pack=samtools . a.mm10.bam b.hg38.bam')"
check 2 "git remote (removed from allowlist)"       "$(bash_cmd 'git remote add a.mm10.bam b.hg38.bam')"
check 2 "git diff --no-index --output writes a file" "$(bash_cmd 'git diff --no-index --output=merged.mm10.bed a.mm10.bed b.hg38.bed')"
check 2 "git log --output writes a file"            "$(bash_cmd 'git log -p --output=out.mm10.txt -- b.hg38.bed')"
check 2 "git diff --no-index alone"                 "$(bash_cmd 'git diff --no-index a.mm10.bed b.hg38.bed')"
check 2 "git diff --ext-diff"                      "$(bash_cmd 'git diff --ext-diff a.mm10.bam b.hg38.bam')"
check 2 "git show --textconv"                       "$(bash_cmd 'git show --textconv a.mm10.bam b.hg38.bam')"

echo "=== MUST STAY BLOCKED: chr-naming check (CHECK 4) still runs on exempted commands ==="
T=$(mktemp -d)
printf 'chr1\t1\t2\n' > "$T/a.mm10.bed"
printf '1\t1\t2\n'    > "$T/b.mm10.bed"
check 2 "grep over bed files with mixed chr styles" "$(bash_cmd "grep -c x $T/a.mm10.bed $T/b.mm10.bed")"
rm -rf "$T"

echo "=== DOCUMENTED: same-species mix under an allowlisted verb is skipped ==="
check 0 "grep over same-species builds"             "$(bash_cmd 'grep -c x a.mm10.bed b.mm39.bed')"

echo "=== INPUT ROBUSTNESS: a lone surrogate must not make the hook fail open ==="
# \ud800 is legal JSON that jq 1.8 rejects. Before the fix the command came out
# empty and the hook exited 0 even for a cross-species merge.
check 2 "cross-species merge + lone surrogate"      "$(bash_cmd 'samtools merge o.bam a.mm10.bam b.hg38.bam # \ud800')"
check 2 "same-species mix + lone surrogate"         "$(bash_cmd 'samtools merge o.bam a.hg38.bam b.hg19.bam # \ud800')"
# A harmless command with a surrogate: backends that can parse it allow it. jq
# forced cannot parse it, so it fails CLOSED (blocked), never open.
if [ "$BACKEND" = jq ]; then want_benign=2; else want_benign=0; fi
check "$want_benign" "benign command + lone surrogate ($BACKEND)" "$(bash_cmd 'samtools sort a.hg38.bam # \ud800')"
check 2 "unparseable input is blocked, not passed"  'this is not json'
check 2 "truncated JSON is blocked, not passed"     '{"tool_name":"Bash","tool_input":{"command":"samtools merge a.mm10.bam b.hg38.bam"'
check 0 "empty input still exits 0"                 ''

echo "=== DOCUMENTED LIMIT: a build name not followed by / _ . is not detected ==="
# extract_builds needs a delimiter on both sides. A second opinion replayed 12,587
# real commands: widening this added 4 matches, all false positives (inspection
# commands and heredocs), and caught no real cross-build operation. The lab's
# {sample}.{build}.{desc}.{ext} and .../{build}/ conventions always leave a
# delimiter, so they are covered. If someone widens the regex, these two flip
# on purpose: update them together with a corpus check.
check 0 "bare dir names, no trailing slash (known limit)"  "$(bash_cmd 'find db/mm10 db/hg38 -name x')"
check 0 "build as a bare token before a space (known limit)" "$(bash_cmd 'samtools merge o.bam a.mm10 b.hg38')"

echo "=== UNCHANGED: single build / same-species conversions still behave ==="
check 0 "single build, normal command"              "$(bash_cmd 'samtools sort a.hg38.bam')"
check 2 "same-species mix, no conversion marker"    "$(bash_cmd 'samtools merge o.bam s.hg38.bam s.hg19.bam')"
check 0 "same-species liftOver still allowed"       "$(bash_cmd 'liftOver a.mm39.bed mm39ToMm10.over.chain b.mm10.bed u.bed')"

echo
echo "passed: $PASS  failed: $FAIL"
[ "$FAIL" -eq 0 ] || { printf 'FAILED: %s\n' "${FAILED_NAMES[@]}"; exit 1; }
