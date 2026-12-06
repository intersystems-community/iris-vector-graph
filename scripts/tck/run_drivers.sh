#!/usr/bin/env bash
# Run the TCK under several drivers at the same time, each sharded over namespaces of its own (4.9.0).
#
# usage: scripts/tck/run_drivers.sh [-n SHARDS] [--keep] <outdir> <label=python> [<label=python> ...]
#   label    letters and digits, e.g. 540 or 541; names the driver's results (<outdir>/<label>/) and namespaces
#   python   the interpreter that has that driver (and behave, and this checkout's deps)
#   -n       namespaces per driver (default 4); areas are dealt to them largest-first (run_sharded.sh)
#   --keep   leave the namespaces made (default: drop them after)
#
# For driver <label> and shard i the namespace is IVG470TCK<LABEL><A, B, ...>: made here (setup_namespace.sh --create,
# this checkout's classes and schema), all drivers' at once, before any scenario runs. Then each driver's
# run_sharded.sh runs at the same time as the others. The two drivers never share a namespace. The results are
# <outdir>/<label>/results.tsv and TESTS-*.xml, as run_sharded.sh writes them.
#
# exit status: 0 only when every namespace was made and every driver's run_sharded.sh exited 0. A namespace that could
# not be made fails the run and no driver runs on a partial set; a run that is killed leaves no exit code and counts as
# a failure (scripts/dev/parallel_jobs.sh).
#
# environment: IVG_TEST_CONTAINER / IVG_PORT as for run_all.sh (the container is shared by every shard: one TCK run at a
# time on it, and not beside the E2E suite); IVG_TCK_SETUP_JOBS (default 4) namespaces made at once;
# IVG_TCK_DRY_RUN=1 prints the commands instead; IVG_TCK_SETUP / IVG_TCK_SHARDED / IVG_TCK_DROP replace the three
# commands (for tests).
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
# shellcheck source=../dev/parallel_jobs.sh disable=SC1091 # the gates read the script from stdin and cannot follow it
source "$repo/scripts/dev/parallel_jobs.sh"

shards=4
keep=0
while [ $# -gt 0 ]; do
  case "$1" in
    -n) shards=${2:-}; shift 2 || { echo "run_drivers.sh: -n takes a positive integer" >&2; exit 2; } ;;
    --keep) keep=1; shift ;;
    *) break ;;
  esac
done
case "$shards" in ''|*[!0-9]*|0) echo "run_drivers.sh: -n must be a positive integer, got '$shards'" >&2; exit 2 ;; esac
[ $# -ge 2 ] || { echo "run_drivers.sh: give an output directory and at least one label=python" >&2; exit 2; }
out=$1; shift

letters=(A B C D E F G H I J K L M N O P Q R S T U V W X Y Z)
[ "$shards" -le ${#letters[@]} ] || { echo "run_drivers.sh: at most ${#letters[@]} shards" >&2; exit 2; }
labels=(); pys=()
for spec in "$@"; do
  case "$spec" in *=*) ;; *) echo "run_drivers.sh: '$spec' is not label=python" >&2; exit 2 ;; esac
  label=${spec%%=*}; py=${spec#*=}
  case "$label" in ''|*[!A-Za-z0-9]*) echo "run_drivers.sh: label '$label' must be letters and digits" >&2; exit 2 ;; esac
  for seen in ${labels[@]+"${labels[@]}"}; do
    [ "$seen" = "$label" ] && { echo "run_drivers.sh: label $label given twice" >&2; exit 2; }
  done
  labels+=("$label"); pys+=("$py")
done

setup_cmd=${IVG_TCK_SETUP:-$here/setup_namespace.sh}
sharded_cmd=${IVG_TCK_SHARDED:-$here/run_sharded.sh}
drop_cmd=${IVG_TCK_DROP:-}
jobs=${IVG_TCK_SETUP_JOBS:-4}
case "$jobs" in ''|*[!0-9]*|0) echo "run_drivers.sh: IVG_TCK_SETUP_JOBS must be a positive integer" >&2; exit 2 ;; esac

# namespaces_of <label> -> IVG470TCK<LABEL>A IVG470TCK<LABEL>B ...
namespaces_of() {
  local up i
  up=$(printf %s "$1" | tr '[:lower:]' '[:upper:]')
  for ((i = 0; i < shards; i++)); do printf 'IVG470TCK%s%s ' "$up" "${letters[$i]}"; done
}

drop_all() {
  local ns
  [ "$keep" = 1 ] && return 0
  for ns in "$@"; do
    if [ -n "$drop_cmd" ]; then "$drop_cmd" "$ns" || true
    else "${pys[0]}" "$repo/scripts/dev/make_scratch_namespace.py" --drop "$ns" || true; fi
  done
}

if [ "${IVG_TCK_DRY_RUN:-0}" = 1 ]; then
  for i in "${!labels[@]}"; do
    for ns in $(namespaces_of "${labels[$i]}"); do echo "PYTHON=${pys[$i]} $setup_cmd $ns --create"; done
  done
  for i in "${!labels[@]}"; do
    echo "PYTHON=${pys[$i]} IVG_REPO=$repo $sharded_cmd $out/${labels[$i]} $(namespaces_of "${labels[$i]}")"
  done
  if [ "$keep" != 1 ]; then
    for i in "${!labels[@]}"; do
      for ns in $(namespaces_of "${labels[$i]}"); do echo "${pys[0]} $repo/scripts/dev/make_scratch_namespace.py --drop $ns"; done
    done
  fi
  exit 0
fi

mkdir -p "$out"; out=$(cd "$out" && pwd)
all_ns=()
rc=0

# 1. every namespace, IVG_TCK_SETUP_JOBS at a time (a freeze followed namespaces made beside heavy writes: none is
#    written to yet, and the count is bounded)
pj_init "$out/.setup"
n=0
for i in "${!labels[@]}"; do
  for ns in $(namespaces_of "${labels[$i]}"); do
    all_ns+=("$ns")
    pj_start "setup-$ns" env PYTHON="${pys[$i]}" IVG_REPO="$repo" "$setup_cmd" "$ns" --create
    n=$((n + 1))
    if [ $((n % jobs)) -eq 0 ]; then pj_wait || rc=1; fi
  done
done
pj_wait || rc=1
if [ $rc -ne 0 ]; then
  echo "run_drivers.sh: a namespace could not be made; no driver was run on a partial set" >&2
  drop_all "${all_ns[@]}"
  exit 1
fi

# 2. the drivers side by side
pj_init "$out/.run"
for i in "${!labels[@]}"; do
  # shellcheck disable=SC2046
  pj_start "${labels[$i]}" env PYTHON="${pys[$i]}" IVG_REPO="$repo" "$sharded_cmd" "$out/${labels[$i]}" $(namespaces_of "${labels[$i]}")
done
pj_wait || rc=1

drop_all "${all_ns[@]}"
exit $rc
