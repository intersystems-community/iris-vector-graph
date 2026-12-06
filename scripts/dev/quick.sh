#!/usr/bin/env bash
# The quick tier (4.9.0): run it on every commit. Minutes, not hours.
#
# usage: scripts/dev/quick.sh [--base REV] [-n N]       (--base: diff for the E2E selection, default HEAD)
#
#   1. the whole unit suite under pytest-xdist, with the Docker daemon hidden and SKIP_IRIS_TESTS=true, as CI and
#      scripts/ci-parity.sh run it (IVG_UNIT_WORKERS sets the worker count, default auto);
#   2. the E2E files the change can reach (scripts/dev/quick_tier.py: files that import a changed module or name a
#      changed class, plus a fixed smoke set), across N workers (default 4) in namespaces of their own
#      (scripts/dev/e2e_parallel.sh). It needs ivg-iris-enterprise running; without it the E2E half is NOT RUN and
#      the exit status is 3, never 0.
#
# It is a heuristic, not a gate. A file that reaches a changed helper only through the engine is not selected, so
# before a push run scripts/ci-parity.sh, and before a release the full E2E (docs/dev/TESTING_POLICY.md, "Tiers").
#
# exit: 0 both halves passed (or no E2E file was selected); 1 a test failed; 3 the E2E half could not run.
# IVG_QUICK_DRY_RUN=1 prints the commands; IVG_QUICK_FILES="a b" replaces the selection (for tests).
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
base=HEAD
n=4
while [ $# -gt 0 ]; do
  case "$1" in
    --base) base=${2:?--base needs a revision}; shift 2 ;;
    -n) n=${2:?-n needs a number}; shift 2 ;;
    *) echo "quick.sh: unknown argument $1" >&2; exit 2 ;;
  esac
done

py=${PYTHON:-}
if [ -z "$py" ]; then
  if [ -x "$repo/.venv/bin/python" ]; then py="$repo/.venv/bin/python"; else py=python3; fi
fi
dry=${IVG_QUICK_DRY_RUN:-0}
cd "$repo" || exit 1

unit=(env SKIP_IRIS_TESTS=true DOCKER_HOST=unix:///nonexistent/quick.sock
      "$py" -m pytest tests/unit -q --no-header --tb=short -p no:cacheprovider -rfE -n "${IVG_UNIT_WORKERS:-auto}")
if [ "$dry" = 1 ]; then echo "${unit[*]}"; else "${unit[@]}" || unit_rc=$?; fi
unit_rc=${unit_rc:-0}

if [ -n "${IVG_QUICK_FILES+x}" ]; then files=${IVG_QUICK_FILES}; else files=$("$py" "$here/quick_tier.py" --base "$base" | tr '\n' ' '); fi
files=${files% }
if [ -z "$files" ]; then
  echo "quick.sh: no E2E files selected: the change reaches none, and the unit suite is its check" >&2
  exit "$unit_rc"
fi

container=${IVG_TEST_CONTAINER:-ivg-iris-enterprise}
if [ "${IVG_QUICK_NO_CONTAINER:-0}" = 1 ] || { [ "$dry" != 1 ] && [ "$(docker inspect -f '{{.State.Status}}' "$container" 2>/dev/null)" != running ]; }; then
  echo "quick.sh: NOT RUN: $container is not running, so the E2E half (${files// /, }) was not run; exit 3, not a pass" >&2
  [ "$unit_rc" -ne 0 ] && exit 1
  exit 3
fi
# shellcheck disable=SC2086,SC2206 # $files is a list of paths, split on purpose
e2e=("$here/e2e_parallel.sh" -n "$n" $files)
if [ "$dry" = 1 ]; then echo "${e2e[*]}"; exit "$unit_rc"; fi
"${e2e[@]}" || exit 1
exit "$unit_rc"
