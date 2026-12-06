#!/bin/bash
# The git boundary, in a throwaway repository wired the way IVG's checkouts are:
# core.hooksPath names one hooks directory outside the repository, shared by
# every repository and worktree, and its pre-commit, pre-merge-commit and
# commit-msg hooks call the checkout's own .specify/gates/hooks/<name> when it
# exists (`if [ -f X ]; then bash X "$@" || exit $?; fi`), so a checkout
# without gates is unaffected. Nothing is installed into the repository.
#
# Proves: a branch without gates still commits; a gated branch refuses changed
# files that are worse than at the merge base, agent attribution in the message,
# secrets and protected files; a Protected-Change declaration lets a protected
# file through; `git merge --ff-only` into main works and a commit on main is
# refused.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
FAILS=0 CASES=0
fail() { echo "FAIL: $*" >&2; FAILS=$((FAILS + 1)); }
pass() { echo "ok:   $*"; }

for t in git jq ruff prettier markdownlint-cli2 shellcheck; do
    command -v "$t" >/dev/null 2>&1 && continue
    if [[ "${IVG_REQUIRE_GATE_TOOLS:-}" == 1 ]]; then echo "FAIL: $t missing (IVG_REQUIRE_GATE_TOOLS=1)" >&2; exit 1; fi
    echo "SKIP: $t missing (set IVG_REQUIRE_GATE_TOOLS=1 to fail instead)"; exit 0
done
[[ -d "$ROOT/.specify/gates/hooks" ]] || { echo "FAIL: the gates runtime is not projected in $ROOT" >&2; exit 1; }

SB="$(mktemp -d "${TMPDIR:-/var/tmp}/ivg-git-boundary.XXXXXX")" || exit 1
SHARED="$(mktemp -d "${TMPDIR:-/var/tmp}/ivg-shared-hooks.XXXXXX")" || exit 1
trap 'rm -rf "$SB" "$SB.err" "$SHARED"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null GIT_EDITOR=true
unset GIT_DIR GIT_INDEX_FILE GIT_WORK_TREE CLAUDE_PROJECT_DIR GATES_ALLOW_MAIN_COMMIT GATES_SKIP GATES_POLICY_FILE

g() { git -C "$SB" "$@"; }
# commit <message> -> exit status of git commit; stderr kept in $SB.err
commit() { g commit -q -m "$1" 2>"$SB.err"; }
# A message check on its own: an empty commit, so a refusal can only be the
# message, and the refusal must say so (a bare exit 1 would also be "nothing
# to commit").
msgcommit() { g commit -q --allow-empty -m "$1" 2>"$SB.err"; }
expect_msg() { # expect_msg <label> <want 0|1> <rc>
    CASES=$((CASES + 1))
    if [[ "$2" -eq 0 ]]; then
        if [[ "$3" -eq 0 ]]; then pass "$1"; else fail "$1: exit $3, wanted 0: $(head -c 400 "$SB.err")"; fi
    elif [[ "$3" -ne 0 ]] && grep -qiE 'ERROR|attribution|refus|BLOCKED' "$SB.err"; then pass "$1"
    else fail "$1: exit $3 and no refusal text: $(head -c 400 "$SB.err")"; fi
}
expect() { # expect <label> <want 0|1> <rc>
    CASES=$((CASES + 1))
    if [[ "$3" -eq "$2" ]]; then pass "$1"; else fail "$1: exit $3, wanted $2: $(head -c 400 "$SB.err")"; fi
}

# The shared hooks directory: call-through hooks of the shape IVG's checkouts use.
for h in pre-commit pre-merge-commit commit-msg; do
    cat >"$SHARED/$h" <<EOF
#!/usr/bin/env bash
repo_root=\$(git rev-parse --show-toplevel 2>/dev/null) || exit 0
if [ -n "\$repo_root" ] && [ -f "\$repo_root/.specify/gates/hooks/$h" ]; then
  bash "\$repo_root/.specify/gates/hooks/$h" "\$@" || exit \$?
fi
exit 0
EOF
    chmod +x "$SHARED/$h"
done

git init -q -b main "$SB"
g config user.email t@example.invalid; g config user.name t; g config commit.gpgsign false
g config core.hooksPath "$SHARED"
echo base >"$SB/base.txt"; g add -A; g commit -q -m "base"
g branch old                                       # a teammate's branch from before the gates

# The gates arrive on a branch, as they will in IVG.
g checkout -q -b gated
mkdir -p "$SB/.specify" "$SB/.claude" "$SB/scripts"
cp -R "$ROOT/.specify/gates" "$SB/.specify/gates"
rm -rf "$SB/.specify/gates/output" "$SB/.specify/gates/.lock" "$SB/.specify/gates/attestations.jsonl"
cp -R "$ROOT/.claude/hooks" "$SB/.claude/hooks"; cp "$ROOT/.claude/settings.json" "$SB/.claude/"
cp -R "$ROOT/scripts/gates" "$SB/scripts/gates"
cp "$ROOT/.markdownlint-cli2.jsonc" "$ROOT/.prettierrc" "$SB/"
g add -A
rc=0; commit $'Adopt the gates\n\nProtected-Change: .specify/gates/policy.json\nProtected-Change: .claude/settings.json\nProtected-Change: scripts/gates/changed-check.sh\nProtected-Change: .specify/gates/hooks.local.d/commit-msg/10-no-agent-attribution.sh\nApproved-By: test' || rc=$?
expect "the adopting commit passes its own gates with its declarations" 0 "$rc"

# 1. A branch without gates still commits.
g checkout -q old
echo work >"$SB/work.txt"; g add work.txt; rc=0; commit "anything goes here, no gates on this branch" || rc=$?
expect "a branch without gates commits" 0 "$rc"

# 2. A gated branch commits a clean change and refuses a worse one.
g checkout -q gated
printf 'import os\n\nprint(os.sep)\n' >"$SB/ok.py"; g add ok.py; rc=0; commit "A clean Python file" || rc=$?
expect "a clean commit on a gated branch" 0 "$rc"

printf 'import os, sys\nx = 1; y = 2\n' >"$SB/bad.py"; g add bad.py; rc=0; commit "A Python file with ruff findings" || rc=$?
expect "a new .py file with ruff findings is refused" 1 "$rc"
g reset -q; rm -f "$SB/bad.py"

# shellcheck disable=SC2016  # the unquoted $1 is the finding the gate must refuse
printf '#!/bin/bash\necho $1\n' >"$SB/bad.sh"; g add bad.sh; rc=0; commit "A shell script with shellcheck findings" || rc=$?
expect "a new .sh file with shellcheck findings is refused" 1 "$rc"
g reset -q; rm -f "$SB/bad.sh"

printf '#Title\n\n\n* one\n' >"$SB/bad.md"; g add bad.md; rc=0; commit "A markdown file that fails the linters" || rc=$?
expect "a new .md file that fails markdownlint or prettier is refused" 1 "$rc"
g reset -q; rm -f "$SB/bad.md"

# 3. Commit messages: IVG subjects are plain sentences; attribution is refused.
rc=0; msgcommit "4.9.0 plan: the two silent bugs first; scope fixed (owner, 2026-12-06)" || rc=$?
expect_msg "a plain IVG subject passes (conventional_commits is off)" 0 "$rc"
rc=0; msgcommit $'Snapshot fixtures\n\nThe rows were generated by scripts/fixtures/generate_old_snapshot.py.' || rc=$?
expect_msg "'generated by <a script>' in prose passes" 0 "$rc"
rc=0; msgcommit $'Point CLAUDE.md at AGENTS.md' || rc=$?
expect_msg "a mention of CLAUDE.md passes" 0 "$rc"
rc=0; msgcommit $'Note that Claude Sonnet 5.5 is the model the quota is counted for' || rc=$?
expect_msg "the model name in prose passes" 0 "$rc"
rc=0; msgcommit $'A trailer\n\nCo-Authored-By: Claude <noreply@anthropic.com>' || rc=$?
expect_msg "Co-Authored-By: Claude is refused" 1 "$rc"
rc=0; msgcommit $'A trailer\n\nCo-authored-by: Claude Opus <noreply@example.invalid>' || rc=$?
expect_msg "Co-authored-by: Claude (any case, any address) is refused" 1 "$rc"
rc=0; msgcommit $'A footer\n\nGenerated with Claude Code' || rc=$?
expect_msg "'Generated with Claude Code' is refused" 1 "$rc"
rc=0; msgcommit $'A footer\n\n\xf0\x9f\xa4\x96 Generated with [Claude Code](https://claude.com/claude-code)' || rc=$?
expect_msg "the robot 'Generated with [Claude Code](...)' footer is refused" 1 "$rc"
rc=0; msgcommit $'A footer\n\nGenerated with some-tool 1.2' || rc=$?
expect_msg "a plain 'Generated with' line is refused, whatever follows" 1 "$rc"
rc=0; msgcommit $'A footer\n\nWritten by an AI assistant' || rc=$?
expect_msg "'Written by an AI assistant' is refused" 1 "$rc"
rc=0; msgcommit $'A link\n\nsee https://anthropic.com/claude' || rc=$?
expect_msg "anthropic.com is refused" 1 "$rc"
rc=0; msgcommit $'A trailer\n\nCo-authored-by: GPT-4 <ai@example.invalid>' || rc=$?
expect_msg "a Co-authored-by naming another AI is refused" 1 "$rc"

# 4. Secrets and credentials.
printf 'x\n' >"$SB/iris.key"; g add -f iris.key
rc=0; commit "Add a key" || rc=$?
expect "a staged *.key is refused" 1 "$rc"
g reset -q; rm -f "$SB/iris.key"
printf 'IRIS_PASSWORD=x\n' >"$SB/.env"; g add -f .env
rc=0; commit "Add an env file" || rc=$?
expect "a staged .env is refused" 1 "$rc"
g reset -q; rm -f "$SB/.env"
printf 'aws = "%s%s"\n' "AKIA" "IOSFODNN7EXAMPLE" >"$SB/cfg.txt"; g add cfg.txt
rc=0; commit "Add a config" || rc=$?
expect "a staged AWS-key-shaped string is refused" 1 "$rc"
g reset -q; rm -f "$SB/cfg.txt"

# 5. Protected files: the frozen legacy releases and the e2e gate's skip list.
mkdir -p "$SB/tests/fixtures/snapshots" "$SB/tests/e2e"
echo '{"statements": []}' >"$SB/tests/fixtures/snapshots/ivg-2.16.0.ddl.json"; g add tests/fixtures
rc=0; commit "Change the frozen 2.16.0 DDL" || rc=$?
expect "a frozen snapshot without a declaration is refused" 1 "$rc"
rc=0; commit $'Change the frozen 2.16.0 DDL\n\nProtected-Change: tests/fixtures/snapshots/ivg-2.16.0.ddl.json\nApproved-By: test' || rc=$?
expect "the same with Protected-Change and Approved-By passes" 0 "$rc"
echo 'tests/e2e/test_x.py::test_y' >"$SB/tests/e2e/gate_skips.txt"; g add tests/e2e/gate_skips.txt
rc=0; commit "Skip one more e2e test" || rc=$?
expect "tests/e2e/gate_skips.txt without a declaration is refused" 1 "$rc"
g reset -q; rm -f "$SB/tests/e2e/gate_skips.txt"

# 6. Main: fast-forward in, no commits on it.
g checkout -q main
rc=0; g merge -q --ff-only gated 2>"$SB.err" || rc=$?
expect "git merge --ff-only gated, into main, with the shared hooks" 0 "$rc"
if [[ "$(g rev-parse main)" == "$(g rev-parse gated)" ]]; then pass "main is at gated"; else fail "main did not move"; fi
echo more >"$SB/more.txt"; g add more.txt; rc=0; commit "Straight onto main" || rc=$?
expect "a commit on main is refused" 1 "$rc"
rc=0; GATES_ALLOW_MAIN_COMMIT=1 g commit -q -m "Straight onto main, overridden by a human" 2>"$SB.err" || rc=$?
expect "GATES_ALLOW_MAIN_COMMIT=1 lets a human commit on main" 0 "$rc"
g checkout -q old; echo again >"$SB/again.txt"; g add again.txt; rc=0; commit "a gate-less branch still commits after main has the gates" || rc=$?
expect "the old branch still commits after main has the gates" 0 "$rc"
g checkout -q main
rc=0; g merge -q --no-ff -m "Merge old" old 2>"$SB.err" || rc=$?
expect "a merge commit on main is refused" 1 "$rc"
g merge --abort >/dev/null 2>&1 || true

echo "git_boundary_test: $CASES case(s), $FAILS failure(s)"
[[ "$FAILS" -eq 0 ]]
