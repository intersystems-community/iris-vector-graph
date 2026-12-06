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
# The order (creating or deleting a namespace closes other processes' connections to the instance):
#   make      the crosstype slice namespaces IVG470X1..XK
#   phase A   the workers; their controller makes IVG470W1..N (where the ungrouped files run, as in USER serially),
#             one primary namespace IVG460FXG<run>W<k>P per worker and the gate's other namespaces (named as the
#             serial gate names them; a group's files share one worker, in their serial order), all before the
#             first test, then writes IVG_XDIST_READY_FILE; the slices start after that file. Namespaces are kept
#             (IVG_GATE_KEEP_NAMESPACES=1) until both end.
#   drop      every namespace of phase A (python -m tests.xdist_ivg drop-run) and the slice namespaces
#   phase B   the files python -m tests.xdist_ivg serial-files lists (they make or drop namespaces, run only in USER,
#             or depend on what the files before them left), serially, with nothing else running, as the serial
#             gate runs them (throughput floors measured)
# IVG_E2E_OUT: where the slice log goes (default a new directory under $TMPDIR). IVG_GATE_RUN_ID may be given.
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

caller_parallel=${IVG_GATE_PARALLEL-}
caller_keep=${IVG_GATE_KEEP_NAMESPACES-}
export IVG_GATE=${IVG_GATE:-1}
dry=${IVG_E2E_DRY_RUN:-0}
run_id=${IVG_GATE_RUN_ID:-$(printf '%04X' $(( (RANDOM << 1 ^ RANDOM) & 0xFFFF )))}
if [ -n "${IVG_E2E_OUT:-}" ]; then
  out=$IVG_E2E_OUT
  [ "$dry" = 1 ] || mkdir -p "$out"
elif [ "$dry" = 1 ]; then
  out="${TMPDIR:-/tmp}/ivg-e2e-parallel.DRY"
else
  out=$(mktemp -d "${TMPDIR:-/tmp}/ivg-e2e-parallel.XXXXXX")
fi
ready="$out/xdist-ready"
msn="$here/make_scratch_namespace.py"
cd "$repo"

# A path given (tests/e2e/test_x.py ...) narrows the run; none: the whole tests/e2e tree.
named=0
paths=()
for a in ${extra[@]+"${extra[@]}"}; do
  case "$a" in tests/*) named=1; [ "${a%%::*}" = "$CT" ] || paths+=("${a%%::*}") ;; esac
done
[ $named -eq 1 ] || paths=(tests/e2e)

# Creating or deleting a namespace closes other processes' connections to the instance (the first parallel gate on the
# release host, 2026-12-06: every worker's first "Connection closed" fell inside another worker's namespace change). So the
# files that make or drop namespaces (tests/xdist_ivg.py `serial_files`) run alone, after the workers and the slices,
# and every namespace the parallel phase uses is made before its first test and dropped after its last.
serial=()
if [ ${#paths[@]} -gt 0 ]; then
  listed=$("$py" -m tests.xdist_ivg serial-files "${paths[@]}")
  while IFS= read -r f; do [ -n "$f" ] && serial+=("$f"); done <<<"$listed"
fi
is_serial() { local f=${1%%::*} s; for s in ${serial[@]+"${serial[@]}"}; do [ "$s" = "$f" ] && return 0; done; return 1; }

# The crosstype file is one id per (graph mode, family), each looping its cases with a plan purge before every one: the
# longest single piece of the suite, and xdist cannot split it. It runs as slices beside the workers
# (crosstype_sharded.sh, namespaces IVG470X1..), not in them; --crosstype-shards 0 leaves it to the workers.
slices=0
a_rest=()
b_rest=()
a_paths=0
for a in ${extra[@]+"${extra[@]}"}; do
  case "$a" in
    tests/*)
      if [ "${a%%::*}" = "$CT" ] && [ "$shards" -gt 0 ]; then slices=1
      elif is_serial "$a"; then b_rest+=("$a")
      else
        a_rest+=("$a"); a_paths=1
        if [ -d "$a" ]; then
          for s in ${serial[@]+"${serial[@]}"}; do
            case "$s" in "${a%/}"/*) a_rest+=("--ignore=$s"); b_rest+=("$s") ;; esac
          done
        fi
      fi ;;
    *) a_rest+=("$a"); b_rest+=("$a") ;;
  esac
done
target=()
if [ $named -eq 0 ]; then
  target=(tests/e2e)
  a_paths=1
  [ "$shards" -gt 0 ] && { slices=1; a_rest+=("--ignore=$CT"); }
  for s in ${serial[@]+"${serial[@]}"}; do a_rest+=("--ignore=$s"); b_rest+=("$s"); done
fi
b_paths=0
for a in ${b_rest[@]+"${b_rest[@]}"}; do case "$a" in tests/*) b_paths=1 ;; esac; done

slice_ns=()
for ((k = 1; k <= shards; k++)); do slice_ns+=("IVG470X$k"); done
# The workers share one instance: the throughput floors (test_stress_ingest, test_480_bulk_ingest_endpoint_id_cost)
# skip there, as tests/e2e/gate_skips.txt allows for a parallel gate; the serial phase runs alone and measures them.
a_env=(IVG_XDIST_NAMESPACES=1 "IVG_GATE=$IVG_GATE" "IVG_GATE_PARALLEL=${caller_parallel:-1}" "IVG_GATE_RUN_ID=$run_id"
       IVG_GATE_KEEP_NAMESPACES=1 "IVG_XDIST_READY_FILE=$ready")
a_cmd=("$py" -m pytest ${target[@]+"${target[@]}"} -n "$n" --dist loadgroup ${a_rest[@]+"${a_rest[@]}"})
b_env=("IVG_GATE=$IVG_GATE")
[ -n "$caller_parallel" ] && b_env+=("IVG_GATE_PARALLEL=$caller_parallel")
[ -n "$caller_keep" ] && b_env+=("IVG_GATE_KEEP_NAMESPACES=$caller_keep")
b_cmd=("$py" -m pytest ${b_rest[@]+"${b_rest[@]}"})
sharded=("$here/crosstype_sharded.sh" -n "$shards" --no-make --keep)
drop_run=("$py" -m tests.xdist_ivg drop-run --run-id "$run_id" --workers "$n")

if [ "$dry" = 1 ]; then
  [ $slices -eq 1 ] && echo "make: $py $msn ${slice_ns[*]}"
  [ $a_paths -eq 1 ] && echo "phase A: ${a_env[*]} ${a_cmd[*]}"
  [ $slices -eq 1 ] && echo "slices: ${sharded[*]} (after the ready file $ready)"
  if [ "$caller_keep" != 1 ]; then
    [ $a_paths -eq 1 ] && echo "drop: ${drop_run[*]}"
    [ $slices -eq 1 ] && for ns in "${slice_ns[@]}"; do echo "drop: $py $msn --drop $ns"; done
  fi
  [ $b_paths -eq 1 ] && echo "phase B: ${b_env[*]} ${b_cmd[*]}"
  exit 0
fi

ok() { [ "$1" -eq 0 ] || [ "$1" -eq 5 ]; }  # 5: nothing collected (a -k that selects nothing in one phase)
rc=0
if [ $slices -eq 1 ]; then
  for ns in "${slice_ns[@]}"; do
    "$py" "$msn" "$ns" || { echo "e2e_parallel.sh: could not make $ns" >&2; exit 1; }
  done
fi
export PYTHON="$py"
slice_pid=""
slice_log="$out/crosstype-slices.log"
if [ $a_paths -eq 1 ]; then
  rm -f "$ready"
  env -u IVG_NAMESPACE "${a_env[@]}" "${a_cmd[@]}" &
  a_pid=$!
  if [ $slices -eq 1 ]; then
    while [ ! -e "$ready" ] && kill -0 "$a_pid" 2>/dev/null; do sleep 2; done
    if [ -e "$ready" ]; then
      "${sharded[@]}" >"$slice_log" 2>&1 &
      slice_pid=$!
    else
      echo "e2e_parallel.sh: the workers ended before their namespaces were ready; the crosstype slices did not run" >&2
      rc=1
    fi
  fi
  a_rc=0
  wait "$a_pid" || a_rc=$?
  ok "$a_rc" || rc=1
elif [ $slices -eq 1 ]; then
  "${sharded[@]}" >"$slice_log" 2>&1 &
  slice_pid=$!
fi
if [ -n "$slice_pid" ]; then
  wait "$slice_pid" || rc=1
  echo "=== crosstype slices (-n $shards) ==="
  cat "$slice_log"
fi
if [ "$caller_keep" != 1 ]; then
  [ $a_paths -eq 1 ] && { "${drop_run[@]}" || rc=1; }
  [ $slices -eq 1 ] && for ns in "${slice_ns[@]}"; do "$py" "$msn" --drop "$ns" || rc=1; done
fi
if [ $b_paths -eq 1 ]; then
  echo "=== serial phase: the files that make or drop namespaces ==="
  b_rc=0
  env -u IVG_XDIST_NAMESPACES -u IVG_GATE_RUN_ID -u IVG_GATE_KEEP_NAMESPACES -u IVG_XDIST_READY_FILE \
    -u IVG_GATE_PARALLEL -u IVG_NAMESPACE "${b_env[@]}" "${b_cmd[@]}" || b_rc=$?
  ok "$b_rc" || rc=1
fi
echo "e2e_parallel.sh: run $run_id, logs in $out"
exit $rc
