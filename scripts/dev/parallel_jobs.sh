# shellcheck shell=bash
# Run independent commands at the same time, and fail if any of them failed. Source it; it sets no shell options.
#
#   source scripts/dev/parallel_jobs.sh
#   pj_init "$dir"                      # a directory for the jobs' logs and exit codes
#   pj_start name cmd [args ...]        # in the background; the command may be a shell function
#   pj_wait                             # waits for all, prints each job's output in the order started, then
#                                       # returns 1 if any job's exit code was not 0 (or was never written)
#
# A job's output goes to "$dir/<name>.log" and is printed under a "=== name ===" header by pj_wait, so the run reads
# the same as a serial one. The exit code is written by the job's own subshell; a job that is killed leaves none,
# and a missing code is a failure (a 137 must not read as a pass).
PJ_DIR=""
PJ_NAMES=()
PJ_PIDS=()

pj_init() {
    PJ_DIR=$1
    mkdir -p "$PJ_DIR"
    PJ_NAMES=()
    PJ_PIDS=()
}

pj_start() {
    local name=$1
    shift
    rm -f "$PJ_DIR/$name.rc"
    PJ_NAMES+=("$name")
    (
        # no `set -e` here: the exit code is the point
        "$@" >"$PJ_DIR/$name.log" 2>&1 && echo 0 >"$PJ_DIR/$name.rc" || echo $? >"$PJ_DIR/$name.rc"
    ) &
    PJ_PIDS+=($!)
}

pj_wait() {
    local rc=0 pid name code
    for pid in ${PJ_PIDS[@]+"${PJ_PIDS[@]}"}; do
        wait "$pid" 2>/dev/null || true
    done
    for name in ${PJ_NAMES[@]+"${PJ_NAMES[@]}"}; do
        echo "=== $name ==="
        cat "$PJ_DIR/$name.log" 2>/dev/null || true
        code=$(cat "$PJ_DIR/$name.rc" 2>/dev/null || echo missing)
        if [ "$code" != 0 ]; then
            echo "pj: $name FAILED (exit $code)"
            rc=1
        fi
    done
    PJ_NAMES=()
    PJ_PIDS=()
    return $rc
}
