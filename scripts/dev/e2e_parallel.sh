#!/usr/bin/env bash
# Run the E2E suite across N pytest-xdist workers, each in a namespace of its own (4.8.0).
#
# usage: scripts/dev/e2e_parallel.sh [-n N] [pytest args ...]     (default N = $IVG_E2E_WORKERS or 4)
#
# What it sets, and why (tests/xdist_ivg.py):
#   IVG_XDIST_NAMESPACES=1  worker gw<k> runs in IVG470W<k+1>; the controller makes IVG470W1..N (IVG installed from this
#                           checkout) before the workers start, and the gate's per-group namespaces once, and drops them
#   --dist loadgroup        the only mode that keeps a file, a gate group, the FHIR namespace and the container-wide
#                           files each on one worker (the controller refuses any other)
#   IVG_GATE=1              a skip that gate_skips.txt does not allow fails, as in a release run
#
# Environment: IVG_TEST_CONTAINER / IVG_PORT as for any E2E run (ivg-iris-enterprise on 31972); PYTHON picks the
# interpreter (default: python3 on PATH, or the repo's .venv); IVG_E2E_DRY_RUN=1 prints the command and exits.
# Extra arguments go to pytest after the options above (-k, --durations=0, --junitxml=..., paths to narrow the run).
#
# The container is shared by the workers: one run at a time on it, and not beside another suite (IRIS's write daemon
# stalled under heavy journaling in 4.x; tests/TESTING.md).
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
n=${IVG_E2E_WORKERS:-4}
extra=()
while [ $# -gt 0 ]; do
  case "$1" in
    -n) [ $# -ge 2 ] || { echo "e2e_parallel.sh: -n takes a positive integer" >&2; exit 2; }; n=$2; shift 2 ;;
    --dist) [ "${2:-}" = loadgroup ] || { echo "e2e_parallel.sh: only --dist loadgroup keeps a group on one worker" >&2; exit 2; }
            shift 2 ;;
    *) extra+=("$1"); shift ;;
  esac
done
case "$n" in ''|*[!0-9]*|0) echo "e2e_parallel.sh: -n must be a positive integer, got '$n'" >&2; exit 2 ;; esac

py=${PYTHON:-}
if [ -z "$py" ]; then
  if [ -x "$repo/.venv/bin/python" ]; then py="$repo/.venv/bin/python"; else py=python3; fi
fi

export IVG_XDIST_NAMESPACES=1
export IVG_GATE=${IVG_GATE:-1}
# a path given (tests/e2e/test_x.py ...) narrows the run; none: the whole tests/e2e tree
target=(tests/e2e)
for a in ${extra[@]+"${extra[@]}"}; do
  case "$a" in tests/*) target=() ; break ;; esac
done
cmd=("$py" -m pytest ${target[@]+"${target[@]}"} -n "$n" --dist loadgroup ${extra[@]+"${extra[@]}"})

if [ "${IVG_E2E_DRY_RUN:-0}" = 1 ]; then
  echo "IVG_XDIST_NAMESPACES=1 IVG_GATE=$IVG_GATE ${cmd[*]}"
  exit 0
fi
cd "$repo"
exec "${cmd[@]}"
