#!/bin/bash
# Portable JSON field extraction for hook scripts.
# Author: Samuel Ahuno
#
# Why this exists: every guardrail used to start with `jq -r ...`. On a machine
# without jq the hooks produced empty fields, took the `[ -z "$X" ] && exit 0`
# early-out, and passed everything through — silently. A guardrail that
# silently stops guarding is worse than no guardrail, because it buys false
# confidence. This prefers jq, falls back to python3, and if neither exists
# says so loudly instead of pretending to work.

# Backend choice. JSON_BACKEND=jq|python3 forces one (used by the tests to
# exercise both paths); a forced backend that is not installed, or an unknown
# value, leaves no backend, and json_backend_check then says so loudly. Unset =
# auto: jq if present, else python3.
case "${JSON_BACKEND:-}" in
  "")
    if command -v jq >/dev/null 2>&1; then
      _JSON_BACKEND="jq"
    elif command -v python3 >/dev/null 2>&1; then
      _JSON_BACKEND="python3"
    else
      _JSON_BACKEND=""
    fi ;;
  jq)      command -v jq >/dev/null 2>&1      && _JSON_BACKEND="jq"      || _JSON_BACKEND="" ;;
  python3) command -v python3 >/dev/null 2>&1 && _JSON_BACKEND="python3" || _JSON_BACKEND="" ;;
  *)       echo "bio-guardrails: unknown JSON_BACKEND='${JSON_BACKEND}' (use jq or python3)." >&2
           _JSON_BACKEND="" ;;
esac

# Emit a loud warning when no JSON backend is available. Call once per hook,
# before any json_get. Returns 1 so callers can exit 0 without pretending the
# check succeeded.
json_backend_check() {
  if [ -z "$_JSON_BACKEND" ]; then
    echo "bio-guardrails: neither jq nor python3 found on PATH. Safety hooks CANNOT parse tool input and are passing everything through unchecked. Install jq or python3 to restore protection." >&2
    return 1
  fi
  return 0
}

# json_get <json-text> <dotted.path> [<fallback.path> ...]
# Prints the first path that resolves to a non-empty value; prints nothing
# otherwise. Paths use dots, without a leading dot: "tool_input.command".
json_get() {
  local json="$1"; shift
  [ -z "$_JSON_BACKEND" ] && return 0
  [ $# -eq 0 ] && return 0

  if [ "$_JSON_BACKEND" = "jq" ]; then
    local expr="" p out rc
    for p in "$@"; do expr="${expr}.${p} // "; done
    expr="${expr}empty"
    out=$(printf '%s' "$json" | jq -r "$expr" 2>/dev/null); rc=$?
    # jq 1.8 rejects a lone surrogate escape (e.g. "\ud800"), which is legal
    # JSON. It used to leave the field empty, and every hook then took its
    # `[ -z "$X" ] && exit 0` early-out: the command went unchecked. On a jq
    # failure, retry with python3 (tolerant below) unless jq was forced.
    if [ "$rc" -ne 0 ] && [ -z "${JSON_BACKEND:-}" ] && command -v python3 >/dev/null 2>&1; then
      _json_get_python "$json" "$@"
      return 0
    fi
    [ -n "$out" ] && printf '%s\n' "$out"
    return 0
  else
    _json_get_python "$json" "$@"
  fi
}

# python3 implementation of json_get. Output is written as UTF-8 with
# errors="replace", so a lone surrogate prints as "?" instead of raising
# UnicodeEncodeError (which, with stderr discarded, also meant an empty field).
_json_get_python() {
  local json="$1"; shift
  printf '%s' "$json" | python3 -c '
import json, sys
try:
    doc = json.load(sys.stdin)
except Exception:
    sys.exit(0)
for path in sys.argv[1:]:
    cur = doc
    for key in path.split("."):
        cur = cur.get(key) if isinstance(cur, dict) else None
        if cur is None:
            break
    if cur is None or cur == "":
        continue
    text = cur if isinstance(cur, str) else json.dumps(cur)
    sys.stdout.buffer.write((text + "\n").encode("utf-8", "replace"))
    break
' "$@" 2>/dev/null
}

# json_require_input <json-text> <hook-name>
# Fail-closed guard for BLOCKING PreToolUse hooks. Returns 0 when the input is
# empty (nothing to check) or parses as a JSON object; otherwise prints why and
# returns 1 so the caller can `|| exit 2`. Tests that the document PARSES, not
# that a particular field is present. BIO_GUARDRAILS_FAIL_OPEN=1 is the escape
# hatch for a machine whose JSON backend is broken.
json_require_input() {
  local json="$1" hook="${2:-bio-guardrails}" ok=1
  [ -z "$json" ] && return 0
  if [ "$_JSON_BACKEND" = "jq" ]; then
    printf '%s' "$json" | jq -e 'type == "object"' >/dev/null 2>&1 && ok=0
    if [ "$ok" -ne 0 ] && [ -z "${JSON_BACKEND:-}" ] && command -v python3 >/dev/null 2>&1; then
      printf '%s' "$json" | python3 -c 'import json,sys; sys.exit(0 if isinstance(json.load(sys.stdin), dict) else 1)' 2>/dev/null && ok=0
    fi
  elif [ "$_JSON_BACKEND" = "python3" ]; then
    printf '%s' "$json" | python3 -c 'import json,sys; sys.exit(0 if isinstance(json.load(sys.stdin), dict) else 1)' 2>/dev/null && ok=0
  fi
  [ "$ok" -eq 0 ] && return 0
  if [ "${BIO_GUARDRAILS_FAIL_OPEN:-}" = "1" ]; then
    echo "bio-guardrails: $hook could not parse the hook input; BIO_GUARDRAILS_FAIL_OPEN=1, passing it through UNCHECKED." >&2
    return 0
  fi
  echo "BLOCKED: $hook could not parse the hook input, so this call cannot be checked. Check that jq or python3 works (JSON_BACKEND forces one); set BIO_GUARDRAILS_FAIL_OPEN=1 in the environment to pass unchecked." >&2
  return 1
}
