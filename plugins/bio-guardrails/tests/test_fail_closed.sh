#!/usr/bin/env bash
# Tests for json_require_input (hooks/lib/json.sh): the blocking PreToolUse hooks
# must fail CLOSED on input no JSON backend can parse, and must not false-block
# input that parses.
# Author: Samuel Ahuno
# Date: 2026-12-08
#
# Hooks covered: block-dangerous-commands, block-raw-data-writes,
# enforce-genome-tag, validate-reference-genome. The five PostToolUse hooks and
# mosdepth-scope-warning are advisory and deliberately stay fail-open (a
# PostToolUse exit 2 cannot undo a tool that already ran).
#
# Runs once per JSON backend (auto, jq forced, python3 forced).
# Usage: ./tests/test_fail_closed.sh   (exit 0 = all pass, 1 = any failure)
# Exit codes under test: 0 = allow, 2 = block.

set -uo pipefail

if [ -z "${_FAILCLOSED_INNER:-}" ]; then
  rc=0
  for b in auto jq python3; do
    case "$b" in
      jq)      command -v jq >/dev/null 2>&1      || { echo "(skip backend jq: not installed)"; continue; } ;;
      python3) command -v python3 >/dev/null 2>&1 || { echo "(skip backend python3: not installed)"; continue; } ;;
    esac
    echo "################ JSON backend: $b ################"
    if [ "$b" = auto ]; then _FAILCLOSED_INNER=1 env -u JSON_BACKEND bash "$0"
    else _FAILCLOSED_INNER=1 JSON_BACKEND="$b" bash "$0"; fi || rc=1
  done
  exit $rc
fi
BACKEND="${JSON_BACKEND:-auto}"
HOOKS="$(cd "$(dirname "${BASH_SOURCE[0]}")/../hooks" && pwd)"
PASS=0; FAIL=0; FAILED_NAMES=()

# check <hook> <expected-exit> <name> <stdin> [VAR=value ...]
check() {
  local hook="$1" want="$2" name="$3" json="$4"; shift 4
  local got out
  out=$(printf '%s' "$json" | env "$@" "$HOOKS/$hook" 2>&1); got=$?
  if [ "$got" -eq "$want" ]; then
    PASS=$((PASS+1)); printf '  \033[32mok\033[0m   %-66s (exit %d)\n' "$name" "$got"
  else
    FAIL=$((FAIL+1)); FAILED_NAMES+=("$name")
    printf '  \033[31mFAIL\033[0m %-66s want %d got %d\n' "$name" "$want" "$got"
    [ -n "$out" ] && printf '       └─ %s\n' "$(echo "$out" | head -1 | cut -c1-100)"
  fi
}

BLOCKERS="block-dangerous-commands block-raw-data-writes enforce-genome-tag validate-reference-genome"

for h in $BLOCKERS; do
  echo "=== $h ==="
  check "$h.sh" 2 "not JSON at all"                   'this is not json'
  check "$h.sh" 2 "truncated JSON"                    '{"tool_name":"Bash","tool_input":{"command":"ls"'
  check "$h.sh" 2 "JSON array, not an object"         '[1,2,3]'
  check "$h.sh" 2 "JSON string, not an object"        '"just a string"'
  check "$h.sh" 0 "valid object without tool_name is not false-blocked" '{}'
  check "$h.sh" 0 "empty input exits 0"               ''
  check "$h.sh" 0 "valid benign Bash call"            '{"tool_name":"Bash","tool_input":{"command":"echo hello"}}'
  check "$h.sh" 0 "unparseable + BIO_GUARDRAILS_FAIL_OPEN=1 passes through" 'not json' BIO_GUARDRAILS_FAIL_OPEN=1
  check "$h.sh" 2 "FAIL_OPEN=0 does not open the gate"  'not json' BIO_GUARDRAILS_FAIL_OPEN=0
done

echo "=== the original fail-open repros now block ==="
check block-dangerous-commands.sh 2 "truncated JSON hiding rm -rf on raw data" '{"tool_name":"Bash","tool_input":{"command":"rm -rf data/raw/x"'
check block-raw-data-writes.sh    2 "truncated JSON hiding a write into data/raw" '{"tool_name":"Write","tool_input":{"file_path":"data/raw/s.fastq","content":"x"'
check enforce-genome-tag.sh       2 "truncated JSON hiding an untagged BAM write"  '{"tool_name":"Write","tool_input":{"file_path":"results/aligned.bam","content":"x"'
# A lone surrogate is legal JSON that jq 1.8 rejects: parsed via python3 on auto
# and python3, so the real rule still fires; jq forced fails closed.
check block-dangerous-commands.sh 2 "lone surrogate + rm -rf data/raw (never passes)" '{"tool_name":"Bash","tool_input":{"command":"rm -rf data/raw/x # \ud800"}}'
if [ "$BACKEND" = jq ]; then want=2; else want=0; fi
check block-dangerous-commands.sh "$want" "lone surrogate + harmless command ($BACKEND)"   '{"tool_name":"Bash","tool_input":{"command":"echo hi # \ud800"}}'

echo "=== DOCUMENTED LIMIT: no usable JSON backend ==="
# json_backend_check warns loudly and the hooks exit 0. Blocking here would stop
# all work on a machine with neither jq nor python3; the warning is the signal.
for h in $BLOCKERS; do
  out=$(printf '%s' 'not json' | JSON_BACKEND=bogus "$HOOKS/$h.sh" 2>&1); got=$?
  if [ "$got" -eq 0 ] && printf '%s' "$out" | grep -q 'JSON_BACKEND'; then
    PASS=$((PASS+1)); printf '  \033[32mok\033[0m   %-66s (exit 0 + warning)\n' "$h: unknown backend warns and passes"
  else
    FAIL=$((FAIL+1)); FAILED_NAMES+=("$h: unknown backend"); printf '  \033[31mFAIL\033[0m %s: unknown backend, got exit %d\n' "$h" "$got"
  fi
done

echo
echo "passed: $PASS  failed: $FAIL"
[ "$FAIL" -eq 0 ] || { printf 'FAILED: %s\n' "${FAILED_NAMES[@]}"; exit 1; }
