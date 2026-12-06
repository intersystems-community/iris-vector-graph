#!/usr/bin/env bash
# Run tests/e2e/test_460_r308_crosstype_e2e.py in N slices at the same time, one namespace each (4.9.0).
#
# usage: scripts/dev/crosstype_sharded.sh [-n N] [--keep] [--no-make] [pytest args ...]      (default N = 4)
#
# --no-make: IVG470X1..XN exist already (scripts/dev/e2e_parallel.sh makes them before its workers start, since a
# namespace made while other processes run closes their connections); with --keep they are left for the caller to drop.
#
# The file is one pytest id per (graph mode, family), each looping its family's cases (47 to 962) with a %SYSTEM.SQL.Purge before each, so
# pytest-xdist cannot split it. Its own IVG_R308_CT_SHARD=k/N answers every N-th case from the k-th. This makes the
# namespaces IVG470X1..XN (IVG installed from this checkout), runs the N slices side by side in gate mode, each with a
# report of its own, then checks with scripts/dev/crosstype_merge.py that the slices ran every case of every family in
# every graph mode and that none disagreed, and drops the namespaces (--keep leaves them).
#
# With extra pytest arguments (-k size, a different graph mode) the run is partial and the merge check is skipped; it
# says so. exit: 0 all slices passed (and the merge check, when run); 1 a slice failed or the check did; 2 bad usage.
# IVG_CT_DRY_RUN=1 prints the commands. Environment: PYTHON, IVG_TEST_CONTAINER / IVG_PORT as for any E2E run; the
# container is shared: one suite at a time on it. IVG_CT_OUT: where the reports and logs go (default a new directory
# under $TMPDIR).
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
# shellcheck source=parallel_jobs.sh disable=SC1091 # the gates read the script from stdin and cannot follow it
source "$here/parallel_jobs.sh"

n=4
keep=0
make=1
extra=()
while [ $# -gt 0 ]; do
  case "$1" in
    -n) n=${2:-}; shift 2 || { echo "crosstype_sharded.sh: -n takes a positive integer" >&2; exit 2; } ;;
    --keep) keep=1; shift ;;
    --no-make) make=0; shift ;;
    *) extra+=("$1"); shift ;;
  esac
done
case "$n" in ''|*[!0-9]*|0) echo "crosstype_sharded.sh: -n must be a positive integer, got '$n'" >&2; exit 2 ;; esac

py=${PYTHON:-}
if [ -z "$py" ]; then
  if [ -x "$repo/.venv/bin/python" ]; then py="$repo/.venv/bin/python"; else py=python3; fi
fi
out=${IVG_CT_OUT:-}
file=tests/e2e/test_460_r308_crosstype_e2e.py
msn="$here/make_scratch_namespace.py"
dry=${IVG_CT_DRY_RUN:-0}
if [ -z "$out" ]; then
  if [ "$dry" = 1 ]; then out="${TMPDIR:-/tmp}/ivg-crosstype.DRY"; else out=$(mktemp -d "${TMPDIR:-/tmp}/ivg-crosstype.XXXXXX"); fi
fi

namespaces=()
for ((k = 0; k < n; k++)); do namespaces+=("IVG470X$((k + 1))"); done

run_cmd() { # k
  local k=$1
  echo "env IVG_GATE=1 IVG_NS_IVG460FXOC=${namespaces[$k]} IVG_R308_CT_SHARD=$k/$n IVG_R308_REPORT=$out/report-$k.json" \
       "$py -m pytest $file -p no:cacheprovider -q ${extra[*]:-}"
}

if [ "$dry" = 1 ]; then
  [ "$make" = 1 ] && for ns in "${namespaces[@]}"; do echo "$py $msn $ns"; done
  for ((k = 0; k < n; k++)); do run_cmd "$k"; done
  [ "$keep" = 1 ] || for ns in "${namespaces[@]}"; do echo "$py $msn --drop $ns"; done
  exit 0
fi

cd "$repo" || exit 1
rc=0
made=()
if [ "$make" = 1 ]; then
  for ns in "${namespaces[@]}"; do
    if "$py" "$msn" "$ns"; then made+=("$ns"); else echo "crosstype_sharded.sh: could not make $ns" >&2; rc=1; break; fi
  done
fi
if [ $rc -eq 0 ]; then
  pj_init "$out/.jobs"
  for ((k = 0; k < n; k++)); do
    pj_start "slice-$k" env IVG_GATE=1 IVG_NS_IVG460FXOC="${namespaces[$k]}" IVG_R308_CT_SHARD="$k/$n" \
      IVG_R308_REPORT="$out/report-$k.json" "$py" -m pytest "$file" -p no:cacheprovider -q ${extra[@]+"${extra[@]}"}
  done
  pj_wait || rc=1
  if [ ${#extra[@]} -eq 0 ]; then
    "$py" "$here/crosstype_merge.py" -n "$n" "$out"/report-*.json || rc=1
  else
    echo "crosstype_sharded.sh: pytest arguments given (${extra[*]}): a partial run, the slices were not checked to add up" >&2
  fi
fi
if [ "$keep" != 1 ]; then
  for ns in ${made[@]+"${made[@]}"}; do "$py" "$msn" --drop "$ns" || true; done
fi
echo "crosstype_sharded.sh: reports and logs in $out"
exit $rc
