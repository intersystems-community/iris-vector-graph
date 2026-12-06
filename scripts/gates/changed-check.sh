#!/bin/bash
# changed-check.sh <python|markdown|shell> -- a spec-gates project gate
# (policy.json, hooks.verify-quality.gates) that holds changed files to the
# linters: ruff check (python), prettier + markdownlint-cli2 (markdown) and,
# for shell scripts, ShellCheck.
#
# Why not the built-in prettier / markdownlint / shellcheck gates, or a plain
# `ruff check .`: they judge the whole tree, and existing files fail them
# today (the counts are in the commit that adopted the gates). This script
# checks each changed file on its own and writes nothing.
#
# A ratchet against the merge base of HEAD and the base branch:
#   - a new file, or a file that was clean at the base, must be clean now;
#   - a file that was already dirty may stay as dirty, never get dirtier (a
#     note names it);
#   - a file nobody changed is not looked at.
# "Changed" = differs from the merge base in the working tree (committed,
# staged or not) plus untracked files git does not ignore.
#
# Environment: GATES_BASE_REF (default: origin/main, else main),
# GATES_GATE_ROOT (set by verify.sh; default: the git top level),
# GATES_BOUNDARY (set by verify.sh: agent, git or ci).
# Exit: 0 pass, 1 a changed file got worse, 2 the check could not run (a
# missing linter exits 0 with a note at the agent boundary).
# Skipped paths: .specify/ and .claude/ (the projected runtime), specs/
# (gitignored), scratch/ and .scratch/ (run data), vendor/ (submodule),
# node_modules/, .venv/, .sisyphus/.
# Written for bash 3.2 (no associative arrays), like the spec-gates runtime.
set -uo pipefail

KIND="${1:-}"
case "$KIND" in
    python | markdown | shell) ;;
    *) echo "usage: changed-check.sh python|markdown|shell" >&2; exit 2 ;;
esac

ROOT="${GATES_GATE_ROOT:-$(git rev-parse --show-toplevel 2>/dev/null)}"
[[ -n "$ROOT" && -d "$ROOT" ]] || { echo "changed-check: not in a git work tree" >&2; exit 2; }
cd "$ROOT" || exit 2
# A hook runs with git's own variables set; the repository this script checks
# is the one it is in.
unset GIT_DIR GIT_INDEX_FILE GIT_WORK_TREE

# A missing tool is skipped at the agent boundary (it must never lock an agent
# in, as for the built-in gates) and fails at git and ci, where a gate that
# cannot run is not a pass.
need() {
    command -v "$1" >/dev/null 2>&1 && return 0
    if [[ "${GATES_BOUNDARY:-}" == agent ]]; then
        echo "changed-check: $1 is not installed; the $KIND check is skipped at the agent boundary (git and ci refuse)"
        exit 0
    fi
    echo "changed-check: $1 is not installed; the $KIND check cannot run" >&2
    exit 2
}
case "$KIND" in
    python) need ruff ;;
    markdown) need prettier; need markdownlint-cli2 ;;
    shell) need shellcheck ;;
esac

# --- base ---
BASE=""
for ref in ${GATES_BASE_REF:-} origin/main main; do
    [[ -n "$ref" ]] && git rev-parse -q --verify "$ref^{commit}" >/dev/null 2>&1 && { BASE="$ref"; break; }
done
MB=""
[[ -n "$BASE" ]] && MB="$(git merge-base HEAD "$BASE" 2>/dev/null || true)"
if [[ -z "$MB" ]]; then
    MB="$(git rev-parse -q --verify HEAD 2>/dev/null || true)"
    echo "changed-check: no merge base with ${BASE:-main}; judging the working tree against HEAD only" >&2
fi
[[ -n "$MB" ]] || { echo "changed-check: no commit to compare with" >&2; exit 2; }

# --- changed files ---
case "$KIND" in
    python) PATTERN='\.py$' ;;
    markdown) PATTERN='\.md$' ;;
    shell) PATTERN='\.sh$' ;;
esac
SKIP='^(\.specify/|\.claude/|specs/|scratch/|\.scratch/|vendor/|\.sisyphus/|\.venv/|node_modules/|.*/node_modules/|.*/\.venv/)'
FILES=()
while IFS= read -r -d '' f; do
    [[ "$f" =~ $PATTERN ]] || continue
    [[ "$f" =~ $SKIP ]] && continue
    [[ -f "$f" && ! -L "$f" ]] || continue
    FILES+=("$f")
done < <({ git diff --name-only -z --no-renames --diff-filter=ACMR "$MB" --; git ls-files -o --exclude-standard -z; } | sort -zu)
[[ "${#FILES[@]}" -gt 0 ]] || { echo "changed-check: no changed $KIND files"; exit 0; }

WORK="$(mktemp -d "${TMPDIR:-/var/tmp}/changed-check.XXXXXX")" || exit 2
trap 'rm -rf "$WORK"' EXIT

# --- measuring: the number of problems in a file (0 = clean) ---
# Each counter reads the file from stdin, so the base version (from git show)
# and the working copy are measured the same way, from ROOT, where the
# project's config is found.

# py_count <display path>: ruff findings (a file that does not parse is a finding).
py_count() {
    local out rc=0
    out="$(ruff check --no-cache --quiet --output-format concise --stdin-filename "$1" - 2>&1)" || rc=$?
    if [[ "$rc" -ge 2 ]]; then
        echo "changed-check: ruff failed on $1 (exit $rc): $out" >&2
        echo ERR
        return
    fi
    grep -cE '^[^:]+:[0-9]+:[0-9]+: ' <<<"$out" || true
}

# sh_count: shellcheck findings, every severity.
sh_count() {
    local out rc=0
    out="$(shellcheck -f gcc - 2>&1)" || rc=$?
    if [[ "$rc" -ge 2 ]]; then
        echo "changed-check: shellcheck failed (exit $rc): $out" >&2
        echo ERR
        return
    fi
    grep -cE '^-:[0-9]+:[0-9]+: ' <<<"$out" || true
}

# md_counts <dir> <files...>: "<count> <file>" lines. One prettier run and one
# markdownlint-cli2 run for the whole batch, from <dir> so its config applies.
md_counts() {
    local dir="$1"; shift
    local f
    (cd "$dir" || exit 2
        for f in "$@"; do echo "0 $f"; done
        prettier --config "$ROOT/.prettierrc" --list-different "$@" 2>/dev/null | sed 's/^/1 /'
        markdownlint-cli2 "$@" 2>&1 | sed -n 's/^\(.*\.md\):[0-9][0-9]*.* error MD.*/1 \1/p'
    ) | awk '{ n = $1; $1 = ""; sub(/^ /, ""); c[$0] += n } END { for (f in c) print c[f], f }'
}

# RESULTS: one "<before> <now> <file>" line per changed file.
RESULTS="$WORK/results"
: >"$RESULTS"
case "$KIND" in
    python | shell)
        for f in "${FILES[@]}"; do
            cp "$f" "$WORK/now"
            if [[ "$KIND" == python ]]; then now="$(py_count "$f" <"$WORK/now")"; else now="$(sh_count <"$WORK/now")"; fi
            [[ "$now" == ERR ]] && exit 2
            before=0
            if git cat-file -e "$MB:$f" 2>/dev/null; then
                git show "$MB:$f" >"$WORK/base" 2>/dev/null
                if [[ "$KIND" == python ]]; then before="$(py_count "$f" <"$WORK/base")"; else before="$(sh_count <"$WORK/base")"; fi
                # A base copy the tool cannot read is no excuse for the new one.
                [[ "$before" == ERR ]] && before=0
            fi
            echo "$before $now $f" >>"$RESULTS"
        done
        ;;
    markdown)
        mkdir -p "$WORK/base"
        for cfg in .markdownlint-cli2.jsonc .markdownlint-cli2.yaml .markdownlint.jsonc .markdownlint.json .prettierrc; do
            [[ -f "$cfg" ]] && cp "$cfg" "$WORK/base/$cfg"
        done
        BASED=()
        for f in "${FILES[@]}"; do
            if git cat-file -e "$MB:$f" 2>/dev/null; then
                mkdir -p "$WORK/base/$(dirname "$f")"
                git show "$MB:$f" >"$WORK/base/$f" 2>/dev/null
                BASED+=("$f")
            fi
        done
        md_counts "$ROOT" "${FILES[@]}" >"$WORK/now"
        : >"$WORK/before"
        if [[ "${#BASED[@]}" -gt 0 ]]; then
            md_counts "$WORK/base" "${BASED[@]}" >"$WORK/before"
        fi
        for f in "${FILES[@]}"; do
            now="$(awk -v f="$f" '{ n = $1; $1 = ""; sub(/^ /, ""); if ($0 == f) print n }' "$WORK/now")"
            before="$(awk -v f="$f" '{ n = $1; $1 = ""; sub(/^ /, ""); if ($0 == f) print n }' "$WORK/before")"
            echo "${before:-0} ${now:-0} $f" >>"$RESULTS"
        done
        ;;
esac

# --- judging ---
BAD=0
while read -r before now f; do
    [[ "$now" -gt 0 ]] || continue
    if [[ "$now" -gt "$before" ]]; then
        BAD=$((BAD + 1))
        echo "changed-check: $f: $now problem(s), $before at the merge base" >&2
    else
        echo "changed-check: note: $f was already dirty at the merge base ($before) and is not worse ($now); not enforced"
    fi
done <"$RESULTS"

if [[ "$BAD" -gt 0 ]]; then
    case "$KIND" in
        python)
            echo "changed-check: ${BAD} changed Python file(s) have more ruff findings than at the merge base. See them with:" >&2
            echo "  ruff check FILE     (fix one file; never ruff check --fix . or ruff format .: they rewrite the tree)" >&2
            ;;
        markdown)
            echo "changed-check: ${BAD} changed markdown file(s) fail prettier or markdownlint-cli2. Fix one file with:" >&2
            echo "  markdownlint-cli2 --fix FILE && prettier --write FILE" >&2
            ;;
        shell)
            echo "changed-check: ${BAD} changed shell file(s) have more shellcheck findings than at the merge base. See them with:" >&2
            echo "  shellcheck FILE" >&2
            ;;
    esac
    exit 1
fi
echo "changed-check: ${#FILES[@]} changed $KIND file(s) checked, none worse than at the merge base"
exit 0
