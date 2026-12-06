#!/usr/bin/env bash
# Run the E2E suite across N pytest-xdist workers, each in a namespace of its own (4.9.0).
#
# usage: scripts/dev/e2e_parallel.sh [-n N] [pytest args ...]     (default N = $IVG_E2E_WORKERS or 4)
#
# What it sets, and why (tests/xdist_ivg.py):
#   IVG_XDIST_NAMESPACES=1  worker gw<k> runs in IVG470W<k+1>; the controller makes IVG470W1..N (IVG installed from this
#                           checkout) before the workers start, and the gate's per-group namespaces once, and drops them
#   --dist loadgroup        the only mode that keeps a file, a gate group, the FHIR namespace and the container-wide
#                           files each on one worker (the controller refuses any other)
#   IVG_GATE=1              a skip that gate_skips.txt does not allow fails, as in a release run
#   IVG_GATE_PARALLEL=1     the throughput floors skip (gate_skips.txt allows it): the workers share one instance
#
#   --crosstype-shards K    (default $IVG_E2E_CROSSTYPE_SHARDS or 4; 0 = off) test_460_r308_crosstype_e2e.py is six
#                           tests that each loop a family of 47 to 962 cases with a plan purge before every one, and xdist cannot
#                           split a test: it is run as K slices beside the workers (scripts/dev/crosstype_sharded.sh,
#                           namespaces IVG470X1..XK, checked to add up to every case) and ignored by the workers.
#                           pytest arguments you add (-k ...) reach the workers only.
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
shards=${IVG_E2E_CROSSTYPE_SHARDS:-4}
CT=tests/e2e/test_460_r308_crosstype_e2e.py
extra=()
while [ $# -gt 0 ]; do
  case "$1" in
    -n) [ $# -ge 2 ] || { echo "e2e_parallel.sh: -n takes a positive integer" >&2; exit 2; }; n=$2; shift 2 ;;
    --dist) [ "${2:-}" = loadgroup ] || { echo "e2e_parallel.sh: only --dist loadgroup keeps a group on one worker" >&2; exit 2; }
            shift 2 ;;
    --crosstype-shards) shards=${2:-}; [ $# -ge 2 ] || shards=x; shift $(( $# >= 2 ? 2 : 1 )) ;;
    *) extra+=("$1"); shift ;;
  esac
done
case "$n" in ''|*[!0-9]*|0) echo "e2e_parallel.sh: -n must be a positive integer, got '$n'" >&2; exit 2 ;; esac
case "$shards" in ''|*[!0-9]*) echo "e2e_parallel.sh: --crosstype-shards must be a whole number (0 = leave the file to the workers), got '$shards'" >&2; exit 2 ;; esac

py=${PYTHON:-}
if [ -z "$py" ]; then
  if [ -x "$repo/.venv/bin/python" ]; then py="$repo/.venv/bin/python"; else py=python3; fi
fi

export IVG_XDIST_NAMESPACES=1
export IVG_GATE=${IVG_GATE:-1}
# The workers share one instance: the throughput floors (test_stress_ingest, test_480_bulk_ingest_endpoint_id_cost)
# skip, as tests/e2e/gate_skips.txt allows for a parallel gate; their loads still run and must succeed.
export IVG_GATE_PARALLEL=${IVG_GATE_PARALLEL:-1}
# a path given (tests/e2e/test_x.py ...) narrows the run; none: the whole tests/e2e tree
target=(tests/e2e)
named=0
kept=()
for a in ${extra[@]+"${extra[@]}"}; do
  case "$a" in
    tests/*) target=(); named=1 ;;
  esac
  kept+=("$a")
done
# The crosstype file is one id per (graph mode, family), each looping its cases with a plan purge before every one: the
# longest single piece of the suite, and xdist cannot split it. It runs as slices beside the workers
# (crosstype_sharded.sh, namespaces IVG470X1..), not in them; --crosstype-shards 0 leaves it to the workers.
slices=0
xdist_needed=1
extra=()
if [ "$shards" -gt 0 ]; then
  if [ $named -eq 0 ]; then
    slices=1
    extra=(${kept[@]+"${kept[@]}"} "--ignore=$CT")
  else
    paths_left=0
    for a in ${kept[@]+"${kept[@]}"}; do
      if [ "$a" = "$CT" ]; then slices=1; continue; fi
      case "$a" in tests/*) paths_left=1 ;; esac
      extra+=("$a")
    done
    [ $paths_left -eq 0 ] && [ $slices -eq 1 ] && xdist_needed=0
  fi
else
  extra=(${kept[@]+"${kept[@]}"})
fi
cmd=("$py" -m pytest ${target[@]+"${target[@]}"} -n "$n" --dist loadgroup ${extra[@]+"${extra[@]}"})
sharded=("$here/crosstype_sharded.sh" -n "$shards")

if [ "${IVG_E2E_DRY_RUN:-0}" = 1 ]; then
  [ $xdist_needed -eq 1 ] && echo "IVG_XDIST_NAMESPACES=1 IVG_GATE=$IVG_GATE IVG_GATE_PARALLEL=$IVG_GATE_PARALLEL ${cmd[*]}"
  [ $slices -eq 1 ] && echo "${sharded[*]}"
  exit 0
fi
cd "$repo"
if [ $slices -eq 0 ]; then
  exec "${cmd[@]}"
fi
export PYTHON="$py"
slice_log=$(mktemp "${TMPDIR:-/tmp}/ivg-crosstype-slices.XXXXXX")
"${sharded[@]}" >"$slice_log" 2>&1 &
slice_pid=$!
rc=0
if [ $xdist_needed -eq 1 ]; then "${cmd[@]}" || rc=1; fi
wait "$slice_pid" || rc=1
echo "=== crosstype slices (-n $shards) ==="
cat "$slice_log"
rm -f "$slice_log"
exit $rc
