#!/bin/bash
# The project owner's rule for the agent boundary (2026-12-04): a gates hook either allows a call or
# denies it with a message the agent can act on. It never asks: a PreToolUse
# permissionDecision "ask" opens a permission dialog for the human.
#
# The shipped spec-gates 0.7.0 hooks (protect-files, validate-bash, validate-pr) answer
# "ask" in their ask() function whenever they cannot judge a call: input that is not
# JSON, a `gh api` endpoint that is not literal text, a symlink loop, an internal
# error. No policy option turns that off. ask() is patched in the three projected
# scripts to deny (exit 2, reason on stderr), and the three files are held in
# .specify/gates/.upgrade-holds so an upgrade stops on them instead of overwriting.
#
# This test fails if any projected hook can still print an "ask" decision, if the
# hold is gone, or if a call the shipped hooks asked about is not denied with a
# message. It runs the commands exactly as .claude/settings.json wires them.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT" || exit 1
export CLAUDE_PROJECT_DIR="$ROOT"
SETTINGS="$ROOT/.claude/settings.json"
FAILS=0
fail() { echo "FAIL: $*" >&2; FAILS=$((FAILS + 1)); }
pass() { echo "ok:   $*"; }

command -v jq >/dev/null || { echo "FAIL: jq is required" >&2; exit 1; }
[[ -f "$SETTINGS" ]] || { echo "FAIL: $SETTINGS missing" >&2; exit 1; }

# 1a. No projected script can print an "ask" decision.
HITS="$(grep -rEn "permissionDecision[\"'[:space:]]*:[[:space:]]*[\\\"']*ask" .claude/hooks .specify/gates 2>/dev/null | grep -v '^\.specify/gates/output/' || true)"
if [[ -z "$HITS" ]]; then pass "no projected script prints a permissionDecision of ask"; else fail "a script can print an ask decision:"$'\n'"$HITS"; fi

# 1b. The three patched hooks are held, so an upgrade cannot silently restore the ask.
for f in protect-files validate-bash validate-pr; do
    if grep -qxF ".claude/hooks/gates/$f.sh" .specify/gates/.upgrade-holds 2>/dev/null; then
        pass "$f.sh is held in .upgrade-holds"
    else
        fail "$f.sh is not in .specify/gates/.upgrade-holds; an upgrade would restore the shipped ask()"
    fi
done

# 1c. The hooks are still wired.
for f in protect-files validate-bash validate-pr; do
    if jq -e --arg f "$f.sh" '[.hooks.PreToolUse[].hooks[].command | select(contains($f))] | length > 0' "$SETTINGS" >/dev/null; then
        pass "$f.sh is wired in settings.json"
    else
        fail "$f.sh is not wired in settings.json"
    fi
done

# 2. Calls the shipped hooks answer with "ask" must now deny.
TMP="$(mktemp -d "${TMPDIR:-/var/tmp}/ivg-no-ask.XXXXXX")" || exit 1
trap 'rm -rf "$TMP"' EXIT
ln -s "$TMP/loopb" "$TMP/loopa"
ln -s "$TMP/loopa" "$TMP/loopb"

probe() { # <label> <hook-script> <stdin>
    local label="$1" script="$2" input="$3" cmd out err rc=0
    cmd="$(jq -r --arg s "$script" '[.hooks[][].hooks[].command | select(contains($s))][0] // empty' "$SETTINGS")"
    [[ -n "$cmd" ]] || { fail "$label: $script is not wired in settings.json"; return; }
    out="$(printf '%s' "$input" | sh -c "$cmd" 2>"$TMP/err")" || rc=$?
    err="$(cat "$TMP/err")"
    if grep -q '"permissionDecision"[[:space:]]*:[[:space:]]*"ask"' <<<"$out"; then
        fail "$label: the hook still asks: $out"
    elif [[ "$rc" -ne 2 ]]; then
        fail "$label: expected a deny (exit 2), got exit $rc, stdout: $out"
    elif [[ -z "$err" ]]; then
        fail "$label: denied with no message on stderr"
    else
        pass "$label: denied with a message ($(printf '%s' "$err" | head -c 80))"
    fi
}

# shellcheck disable=SC2016  # $ENDPOINT stays literal: the hook must judge unexpanded text
probe "validate-pr, gh api with a non-literal endpoint" validate-pr.sh \
    '{"tool_name":"Bash","tool_input":{"command":"gh api $ENDPOINT -X POST"}}'
probe "validate-bash, input that is not JSON" validate-bash.sh 'garbage'
probe "protect-files, input that is not JSON" protect-files.sh 'garbage'
probe "protect-files, symlink loop in the path" protect-files.sh \
    "{\"tool_name\":\"Edit\",\"tool_input\":{\"file_path\":\"$TMP/loopa/x.txt\"}}"

# 3. The wrapper must not turn a clean call into a deny.
cmd="$(jq -r '[.hooks[][].hooks[].command | select(contains("validate-bash.sh"))][0]' "$SETTINGS")"
rc=0
printf '%s' '{"tool_name":"Bash","tool_input":{"command":"ls -la"}}' | sh -c "$cmd" >/dev/null 2>&1 || rc=$?
if [[ "$rc" -eq 0 ]]; then pass "a plain ls is allowed"; else fail "a plain ls was refused (exit $rc)"; fi

# 4. A hard block is still a block.
cmd="$(jq -r '[.hooks[][].hooks[].command | select(contains("validate-bash.sh"))][0]' "$SETTINGS")"
rc=0
printf '%s' '{"tool_name":"Bash","tool_input":{"command":"rm -rf /"}}' | sh -c "$cmd" >/dev/null 2>&1 || rc=$?
if [[ "$rc" -eq 2 ]]; then pass "rm -rf / is still blocked"; else fail "rm -rf / was not blocked (exit $rc)"; fi

echo "no_ask_test: $FAILS failure(s)"
[[ "$FAILS" -eq 0 ]]
