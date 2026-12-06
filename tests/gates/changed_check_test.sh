#!/bin/bash
# scripts/gates/changed-check.sh holds changed files to ruff (python), to
# prettier + markdownlint-cli2 (markdown) and to shellcheck (shell), as a
# ratchet against the merge base:
#   - a new file, or a file clean at the base, must be clean now;
#   - a file already dirty at the base may stay as dirty, never get dirtier;
#   - a file nobody changed is not looked at.
# It never formats anything and never touches the repository it checks.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CHECK="$ROOT/scripts/gates/changed-check.sh"
FAILS=0 CASES=0
fail() { echo "FAIL: $*" >&2; FAILS=$((FAILS + 1)); }
pass() { echo "ok:   $*"; }

TOOLS="ruff prettier markdownlint-cli2 shellcheck node git"
missing=""
for t in $TOOLS; do
    command -v "$t" >/dev/null 2>&1 || missing="$missing $t"
done
if [[ -n "$missing" ]]; then
    if [[ "${IVG_REQUIRE_GATE_TOOLS:-}" == 1 ]]; then
        echo "FAIL: tools missing:$missing (IVG_REQUIRE_GATE_TOOLS=1)" >&2
        exit 1
    fi
    echo "SKIP: tools missing:$missing (set IVG_REQUIRE_GATE_TOOLS=1 to fail instead)"
    exit 0
fi

SB="$(mktemp -d "${TMPDIR:-/var/tmp}/ivg-changed-check.XXXXXX")" || exit 1
trap 'rm -rf "$SB"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null
unset GIT_DIR GIT_INDEX_FILE GIT_WORK_TREE

GOOD_PY=$'import os\n\nprint(os.sep)\n'
BAD_PY=$'import os, sys\nx = 1; y = 2\n'
DIRTIER_PY=$'import os, sys\nx = 1; y = 2\nz = 3; w = 4\nimport json\n'
GOOD_MD=$'# Title\n\nA paragraph.\n\n- one\n- two\n'
BAD_MD=$'#Title\n\n\n* one\n* two\n'
DIRTIER_MD=$'#Title\n\n\n* one\n* two\n\n#Another\n\n\n* three\n'
GOOD_SH=$'#!/bin/bash\necho "$1"\n'
BAD_SH=$'#!/bin/bash\necho $1\n'
DIRTIER_SH=$'#!/bin/bash\necho $1\necho $2\nls $3\n'

sh() { git -C "$SB" "$@" >/dev/null 2>&1; }
write() { mkdir -p "$(dirname "$SB/$1")"; printf '%s' "$2" >"$SB/$1"; }

cp "$ROOT/.markdownlint-cli2.jsonc" "$ROOT/.prettierrc" "$SB/" 2>/dev/null
git init -q -b main "$SB"
git -C "$SB" config user.email t@example.invalid
git -C "$SB" config user.name t
git -C "$SB" config commit.gpgsign false
git -C "$SB" config core.hooksPath "$SB/.git/no-hooks"
write clean.py "$GOOD_PY"
write dirty.py "$BAD_PY"
write untouched-dirty.py "$BAD_PY"
write clean.md "$GOOD_MD"
write dirty.md "$BAD_MD"
write clean.sh "$GOOD_SH"
write dirty.sh "$BAD_SH"
sh add -A
sh commit -q -m base
sh checkout -q -b feature

run() { # run <label> <python|markdown|shell> <expect: 0|1> [text the output must contain]
    local label="$1" kind="$2" want="$3" needle="${4:-}" out rc=0
    CASES=$((CASES + 1))
    out="$(cd "$SB" && GATES_BASE_REF=main GATES_GATE_ROOT="$SB" bash "$CHECK" "$kind" 2>&1)" || rc=$?
    if [[ "$rc" -ne "$want" ]]; then
        fail "$label: exit $rc, wanted $want. Output: $out"
    elif [[ -n "$needle" && "$out" != *"$needle"* ]]; then
        fail "$label: output lacks '$needle'. Output: $out"
    else
        pass "$label"
    fi
}
reset() { sh checkout -q -- . ; sh clean -qfd; sh reset -q --hard main; }

# --- python (ruff check) ---
run "python: nothing changed" python 0
write new-bad.py "$BAD_PY";                     run "python: a new file with ruff findings fails" python 1 "new-bad.py"; reset
write new-good.py "$GOOD_PY";                   run "python: a new clean file passes" python 0; reset
write clean.py "$BAD_PY";                       run "python: a clean file made dirty fails" python 1 "clean.py"; reset
write clean.py "$BAD_PY"; sh commit -qam x;     run "python: the same, committed on the branch" python 1 "clean.py"; reset
printf '# note\n' >>"$SB/dirty.py";             run "python: a dirty file stays as dirty" python 0 "dirty.py"; reset
write dirty.py "$DIRTIER_PY";                   run "python: a dirty file made dirtier fails" python 1 "dirty.py"; reset
write dirty.py "$GOOD_PY";                      run "python: a dirty file made clean passes" python 0; reset
write untouched-dirty.py "$BAD_PY"; sh checkout -q main -- untouched-dirty.py
                                                run "python: an untouched dirty file is not looked at" python 0; reset
write syntax.py $'x = (\n';                     run "python: a new file that does not parse fails" python 1 "syntax.py"; reset
write notes.txt "not python";                   run "python: a non-python change is ignored" python 0; reset

# --- markdown (prettier + markdownlint-cli2) ---
run "markdown: nothing changed" markdown 0
write new-bad.md "$BAD_MD";                     run "markdown: a new dirty file fails" markdown 1 "new-bad.md"; reset
write new-good.md "$GOOD_MD";                   run "markdown: a new clean file passes" markdown 0; reset
write clean.md "$BAD_MD";                       run "markdown: a clean file made dirty fails" markdown 1 "clean.md"; reset
write dirty.md $'#Title\n\n\n* one\n* three\n'
                                                run "markdown: a dirty file stays as dirty" markdown 0 "dirty.md"; reset
write dirty.md "$DIRTIER_MD";                   run "markdown: a dirty file made dirtier fails" markdown 1 "dirty.md"; reset
write dirty.md "$GOOD_MD";                      run "markdown: a dirty file made clean passes" markdown 0; reset

# --- shell (shellcheck) ---
run "shell: nothing changed" shell 0
write new-bad.sh "$BAD_SH";                     run "shell: a new file with shellcheck findings fails" shell 1 "new-bad.sh"; reset
write new-good.sh "$GOOD_SH";                   run "shell: a new clean file passes" shell 0; reset
write clean.sh "$BAD_SH";                       run "shell: a clean file made dirty fails" shell 1 "clean.sh"; reset
printf '# note\n' >>"$SB/dirty.sh";             run "shell: a dirty file stays as dirty" shell 0 "dirty.sh"; reset
write dirty.sh "$DIRTIER_SH";                   run "shell: a dirty file made dirtier fails" shell 1 "dirty.sh"; reset
write dirty.sh "$GOOD_SH";                      run "shell: a dirty file made clean passes" shell 0; reset

# --- paths the gates do not judge ---
# .specify/ and .claude/ are the projected runtime; specs/ is gitignored (a
# checkout in CI does not see what a local tree holds there); scratch/ and
# .scratch/ are run data; vendor/ is the openCypher submodule.
for d in .specify/gates .claude/hooks/gates specs/999-x scratch/run1 .scratch/run1 vendor/opencypher; do
    write "$d/x.md" "$BAD_MD"; write "$d/x.py" "$BAD_PY"; write "$d/x.sh" "$BAD_SH"
    run "markdown: $d is skipped" markdown 0
    run "python: $d is skipped" python 0
    run "shell: $d is skipped" shell 0
    reset
done

# --- a tool that is not installed ---
# Skipped at the agent boundary (a missing tool must never lock an agent in),
# refused at the git and ci boundaries (a gate that cannot run is not a pass).
for drop in ruff:python:ok.py prettier:markdown:ok.md shellcheck:shell:ok.sh; do
    tool="${drop%%:*}" rest="${drop#*:}"; kind="${rest%%:*}" file="${rest#*:}"
    bin="$SB/bin-no-$tool"; mkdir -p "$bin"
    for t in $TOOLS bash jq; do
        [[ "$t" == "$tool" ]] && continue
        p="$(command -v "$t" 2>/dev/null)" && ln -sf "$p" "$bin/$t"
    done
    case "$kind" in python) write "$file" "$GOOD_PY" ;; markdown) write "$file" "$GOOD_MD" ;; shell) write "$file" "$GOOD_SH" ;; esac
    for b in agent git ci; do
        CASES=$((CASES + 1)); rc=0
        out="$(cd "$SB" && PATH="$bin:/usr/bin:/bin" GATES_BOUNDARY=$b GATES_BASE_REF=main GATES_GATE_ROOT="$SB" bash "$CHECK" "$kind" 2>&1)" || rc=$?
        if [[ "$b" == agent ]]; then want=0; else want=2; fi
        if [[ "$rc" -eq "$want" && "$out" == *"$tool"* ]]; then pass "$kind: $tool not installed, boundary $b: exit $want and it says so"
        else fail "$kind: $tool not installed, boundary $b: exit $rc, wanted $want. Output: $out"; fi
    done
    reset
done

# --- usage ---
CASES=$((CASES + 1)); rc=0
out="$(cd "$SB" && GATES_GATE_ROOT="$SB" bash "$CHECK" rust 2>&1)" || rc=$?
if [[ "$rc" -eq 2 && "$out" == *usage* ]]; then pass "an unknown kind is a usage error (exit 2)"
else fail "an unknown kind: exit $rc. Output: $out"; fi

echo "changed_check_test: $CASES case(s), $FAILS failure(s)"
[[ "$FAILS" -eq 0 ]]
