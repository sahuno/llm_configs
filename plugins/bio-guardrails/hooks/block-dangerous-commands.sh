#!/bin/bash
# Block dangerous commands that could destroy raw data or project directories
# Exit 2 = block action, Exit 0 = allow
# Author: Samuel Ahuno
# Date: 2026-02-17

# Portable JSON parsing (prefers jq, falls back to python3, warns loudly
# if neither exists rather than silently passing everything through).
. "${BASH_SOURCE[0]%/*}/lib/json.sh"
json_backend_check || exit 0

INPUT=$(cat)
json_require_input "$INPUT" block-dangerous-commands || exit 2
COMMAND=$(json_get "$INPUT" tool_input.command)

if [ -z "$COMMAND" ]; then
  exit 0
fi

# Block rm -rf on data/raw directories
if echo "$COMMAND" | grep -qE 'rm\s+(-[a-zA-Z]*f[a-zA-Z]*\s+|.*)(data/raw|data/inbox)'; then
  echo "BLOCKED: Cannot delete files in data/raw/ or data/inbox/. Raw data is immutable." >&2
  exit 2
fi

# Block broad rm -rf that could wipe project dirs. Refused targets:
#   - anything spelled only with . / * ~   (. .. ./ ../ * ./* ../* .* */ ../.. / ~ ~/)
#   - $HOME, .git, and anything under /data1
# The target must be a whole word. Until 2026-12-18 the pattern was
# (\.|\.\.|\*|/data1) with nothing after it, so any name that merely began
# with a dot was refused: ./build, .pytest_cache, .next.
if echo "$COMMAND" | grep -qE "rm\s+-rf\s+[\"']?([./*~]+|\\\$HOME/?|\\\$\{HOME\}/?|\.git/?|/data1\S*)(\s|\$|[;&|)'\"])"; then
  echo "BLOCKED: Refusing broad rm -rf that could destroy project data. Be more specific." >&2
  exit 2
fi

# Block snakemake --reason (does not exist)
if echo "$COMMAND" | grep -qE 'snakemake.*--reason'; then
  echo "BLOCKED: snakemake has no --reason argument. Did you mean --summary or --list-rules?" >&2
  exit 2
fi

exit 0
