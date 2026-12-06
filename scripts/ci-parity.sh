#!/usr/bin/env bash
# Run the unit suite the way CI runs it, before pushing.
#
# CI checks out only what git ships. Tests that read a gitignored file (specs/ is
# ignored), an installed-but-undeclared extra, or a local .venv quirk pass here and
# fail there — main was red for eight pushes in a row that way (DEBT entry 10). This
# copies exactly the files a commit of the working tree would carry (tracked plus
# untracked-and-not-ignored) into a scratch directory, builds a fresh venv from
# pyproject.toml, and runs:
#
#   1. the unit suite with SKIP_IRIS_TESTS=true, warnings as errors (pyproject's
#      filterwarnings), no --disable-warnings;
#   2. the doc consistency test (tests/docs/test_docs_consistent.py), Docker hidden;
#   3. when the test container is running: the doc-run test (tests/docs/test_docs_run.py,
#      namespace IVG460DOC) and the installed-inventory test (tests/e2e/test_262_inventory.py);
#   4. a wheel build, installed into a second clean venv, imported with -W error,
#      and checked for the ObjectScript classes it must carry.
#
# Both drivers (4.6.0 R309): the first Python version's unit suite runs twice, once with each of DRIVERS pinned
# (the repo's .venv has 5.4.0, a fresh install gets 5.4.1, and they decode values differently:
# docs/dev/driver-drift.md); the other versions get what a fresh install resolves. When the test container is
# running, scripts/dev/driver_matrix.sh runs the property-reading E2E files under the same two interpreters, in a
# scratch namespace made for this run and dropped after.
#
# Speed (4.9.0): the venvs are built at the same time, then the three unit suites (every interpreter and driver the
# gate named, none dropped) run at the same time, each in a copy of the tree of its own and under pytest-xdist
# (IVG_UNIT_WORKERS workers each, default a third of the cores, 2 to 8). The unit suite never touches the container (the
# Docker daemon is hidden), so the three share nothing. A job that fails, or is killed, fails the script
# (scripts/dev/parallel_jobs.sh, tests/unit/test_480_ci_parity_parallel.py). The container stages, which time and
# reset a namespace, still run alone, after the units.
#
# Gate mode (R309): IVG_GATE=1 is exported, so an E2E test that skips without a line in tests/e2e/gate_skips.txt
# fails (tests/e2e/gate.py).
#
# tests/unit/test_ci_parity_gates.py fails if any of these gates is dropped.
#
# CI stays library-free. The Arno reader gate (scripts/arno_reader_gate.py --check and
# tests/e2e/test_236_reader_gate.py, run with IVG_REQUIRE_ARNO=1) belongs to the
# enterprise tier and is a PRE_RELEASE_CHECKLIST.md step, not part of this script.
#
# Usage: scripts/ci-parity.sh [python-version ...]   (default: 3.12 3.13)
set -euo pipefail
export IVG_GATE=1
DRIVERS=(5.4.0 5.4.1)

REPO="$(cd "$(dirname "$0")/.." && pwd)"
UV="${UV:-$(command -v uv || echo "$HOME/.local/bin/uv")}"
VERSIONS=("$@")
[ ${#VERSIONS[@]} -eq 0 ] && VERSIONS=(3.12 3.13)

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ivg-ci-parity.XXXXXX")"
echo "ci-parity: scratch copy in $WORK"

cd "$REPO"
git ls-files -co --exclude-standard -z | while IFS= read -r -d '' f; do
    if [ -L "$f" ]; then # a tracked symlink: checkout keeps it, broken or not (tests/tck/features)
        mkdir -p "$WORK/src/$(dirname "$f")"
        cp -pP "$f" "$WORK/src/$f"
        continue
    fi
    [ -e "$f" ] || continue # deleted in the working tree, not yet staged
    [ -d "$f" ] && continue # a submodule: actions/checkout does not fetch them
    mkdir -p "$WORK/src/$(dirname "$f")"
    cp -p "$f" "$WORK/src/$f"
done

# shellcheck disable=SC2329 # run by name through pj_run (scripts/dev/parallel_jobs.sh)
driver_of() { "$1" -c 'import importlib.metadata as m; print(m.version("intersystems-irispython"))'; }

# 4.9.0: the venvs are built, and then the unit suites run, at the same time (scripts/dev/parallel_jobs.sh). The three
# runs share nothing, so one after another was 16 of the script's 21 minutes. Each has a copy of the tree of its own
# ($WORK/src-<tag>), its own venv and its own pytest-xdist workers; every job's output is printed in the order the jobs
# were started, and a job that fails (or never reports) fails the script.
# shellcheck source=dev/parallel_jobs.sh disable=SC1091 # the gates read the script from stdin and cannot follow it
source "$REPO/scripts/dev/parallel_jobs.sh"
pj_init "$WORK/jobs"
UNIT_TARGET="${IVG_UNIT_TARGET:-tests/unit}" # a developer checking the plumbing narrows it; a gate run never does
cores="$(getconf _NPROCESSORS_ONLN 2>/dev/null || nproc 2>/dev/null || echo 4)"
UNIT_WORKERS="${IVG_UNIT_WORKERS:-$(( cores / 3 < 2 ? 2 : (cores / 3 > 8 ? 8 : cores / 3) ))}" # three runs share the host

# shellcheck disable=SC2329 # run by name through pj_run (scripts/dev/parallel_jobs.sh)
build_venv() { # build_venv <python version> <driver pin or fresh> <tag>
    local py=$1 drv=$2 tag=$3
    local venv="$WORK/venv-$tag" src="$WORK/src-$tag"
    cp -Rp "$WORK/src" "$src"
    "$UV" venv -q --python "$py" "$venv"
    (cd "$src" && VIRTUAL_ENV="$venv" "$UV" pip install -q -e ".[dev,full]")
    if [ "$drv" != fresh ]; then
        VIRTUAL_ENV="$venv" "$UV" pip install -q "intersystems-irispython==${drv}"
        if [ "$(driver_of "$venv/bin/python")" != "$drv" ]; then
            echo "ci-parity: $venv has intersystems-irispython $(driver_of "$venv/bin/python"), not $drv"
            return 1
        fi
    fi
    touch "$venv/.ivg-ready"
}

# shellcheck disable=SC2329 # run by name through pj_run (scripts/dev/parallel_jobs.sh)
run_unit() { # run_unit <tag>
    # Some fixtures (arno_iris_connection) skip only when `docker ps` does not list
    # the container, so a running local container lets live tests run here that CI
    # skips. CI's runner has no Docker daemon: neither does this run. The container
    # names stay at their defaults, which tests assert on.
    local tag=$1
    cd "$WORK/src-$tag" && SKIP_IRIS_TESTS=true DOCKER_HOST=unix:///nonexistent/ci-parity.sock \
        "$WORK/venv-$tag/bin/python" -m pytest "${UNIT_TARGET:-tests/unit}" \
        -q --no-header --tb=short -p no:cacheprovider -rfE -n "$UNIT_WORKERS"
}

status=0
tags=()
for py in "${VERSIONS[@]}"; do
    # the first version once per driver, pinned; the others as a fresh install resolves them
    if [ "$py" = "${VERSIONS[0]}" ]; then pins=("${DRIVERS[@]}"); else pins=(fresh); fi
    for drv in "${pins[@]}"; do
        tags+=("$py-$drv")
        pj_start "venv-$py-$drv" build_venv "$py" "$drv" "$py-$drv"
    done
done
pj_wait || status=1
for tag in "${tags[@]}"; do
    if [ -f "$WORK/venv-$tag/.ivg-ready" ]; then
        pj_start "unit-$tag" run_unit "$tag"
    else
        echo "ci-parity: venv-$tag was not built: its unit suite is not run, and the script fails"
        status=1
    fi
done
echo "=== unit suites (Python/driver ${tags[*]}), $UNIT_WORKERS pytest-xdist workers each ==="
pj_wait || status=1

# the docs and the inventory run under the driver a fresh install gets
venv_old="$WORK/venv-${VERSIONS[0]}-${DRIVERS[0]}"
venv0="$WORK/venv-${VERSIONS[0]}-${DRIVERS[1]}"
src0="$WORK/src-${VERSIONS[0]}-${DRIVERS[1]}" # the tree venv0 was installed from

# Doc-test layer 2 (4.6.0 R043): every link, path, class, method, global, env var, port and script the docs name
# exists. No container: it always runs, with the Docker daemon hidden as above. Its known failures are XFAIL
# (tests/docs/consistency_known_failures.txt); -rx lists them.
echo "=== docs agree with the code (R043) ==="
if ! (cd "$src0" && SKIP_IRIS_TESTS=true DOCKER_HOST=unix:///nonexistent/ci-parity.sock \
    "$venv0/bin/python" -m pytest tests/docs/test_docs_consistent.py \
    -q --no-header --tb=short -p no:cacheprovider -rfEx); then
    status=1
fi

# 4.9.0: every E2E file gets, on a pytest-xdist worker, a namespace its own skip checks accept, as serially. It collects
# tests/e2e twice (about 2 min 40 s), so the `whole_tree` marker keeps it out of the unit suites above; no container.
echo "=== E2E files pass their own namespace checks on an xdist worker ==="
if ! (cd "$src0" && SKIP_IRIS_TESTS=true DOCKER_HOST=unix:///nonexistent/ci-parity.sock \
    "$venv0/bin/python" -m pytest -m whole_tree tests/unit/test_490_worker_namespaces_pass_skip_checks.py \
    -q --no-header --tb=short -p no:cacheprovider -rfE); then
    status=1
fi

# Doc-test layer 1 (R042) and the installed inventory (spec 262 T061) need the test container. They run when it is
# running, and say so when it is not; neither is ever skipped silently.
CONTAINER="${IVG_TEST_CONTAINER:-ivg-iris-enterprise}"
if [ "$(docker inspect -f '{{.State.Status}}' "$CONTAINER" 2>/dev/null)" = "running" ]; then
    echo "=== docs run and their answers match (R042), $CONTAINER namespace IVG460DOC ==="
    if ! (cd "$src0" && IVG_NAMESPACE=IVG460DOC "$venv0/bin/python" -m pytest tests/docs/test_docs_run.py \
        -q --no-header --tb=line -p no:cacheprovider -rfExs); then
        status=1
    fi
    echo "=== installed inventory (spec 262 T061) ==="
    if [ -f "$src0/tests/e2e/test_262_inventory.py" ]; then
        if ! (cd "$src0" && "$venv0/bin/python" -m pytest tests/e2e/test_262_inventory.py \
            -q --no-header --tb=short -p no:cacheprovider -rfEs); then
            status=1
        fi
    else
        echo "ci-parity: PENDING T061: tests/e2e/test_262_inventory.py is not written yet; inventory gate not run"
    fi
    # R309: the property-reading E2E files under both drivers, in a namespace of this run's own (never USER)
    matrix_ns="IVG460FXCP$(od -An -N2 -tx2 /dev/urandom | tr -d ' \n' | tr a-f A-F)"
    echo "=== both drivers: scripts/dev/driver_matrix.sh, namespace $matrix_ns ==="
    if (cd "$src0" && "$venv0/bin/python" scripts/dev/make_scratch_namespace.py "$matrix_ns"); then
        if ! (cd "$src0" && IVG_PY_REPO="$venv_old/bin/python" IVG_PY_FRESH="$venv0/bin/python" IVG_NAMESPACE="$matrix_ns" \
            scripts/dev/driver_matrix.sh "$WORK/driver-matrix" --no-unit); then
            status=1
        fi
        (cd "$src0" && "$venv0/bin/python" scripts/dev/make_scratch_namespace.py --drop "$matrix_ns") || status=1
    else
        echo "ci-parity: could not make $matrix_ns: driver matrix not run"
        status=1
    fi
else
    echo "ci-parity: $CONTAINER is not running: SKIPPED doc-test layer 1 (R042), the inventory gate (T061) and the E2E driver matrix (R309)"
fi

echo "=== wheel ==="
(cd "$WORK/src" && "$UV" build -q --wheel --out-dir "$WORK/dist")
wheel="$(ls "$WORK"/dist/*.whl)"
"$UV" venv -q --python "${VERSIONS[0]}" "$WORK/venv-wheel"
VIRTUAL_ENV="$WORK/venv-wheel" "$UV" pip install -q "$wheel"
if ! (cd "$WORK" && "$WORK/venv-wheel/bin/python" -W error - <<'EOF'); then
import iris_vector_graph
from pathlib import Path
from iris_vector_graph._engine.class_deploy import packaged_class_dir

d = packaged_class_dir()
assert d is not None, "the wheel carries no ObjectScript classes"
assert "site-packages" in str(d), f"classes found outside the install: {d}"
n = len(list((Path(d) / "Graph" / "KG").glob("*.cls")))
assert n > 10, f"only {n} Graph.KG classes in the wheel"
# spec 262 T057 (FR-015) and R080: benchmark code, the Xecute helper and GraphOperators stay in iris_src/dev
retired = ["Graph/KG/Benchmark.cls", "Graph/KG/BenchFormat.cls", "User.Exec.cls", "iris/vector/graph/GraphOperators.cls"]
shipped = [r for r in retired if (Path(d) / r).exists()]
assert not shipped, f"the wheel ships development-only classes: {shipped}"
print(f"wheel OK: {n} Graph.KG classes under {d}")
EOF
    status=1
fi

if [ "$status" -eq 0 ]; then
    echo "ci-parity: PASS (scratch at $WORK)"
else
    echo "ci-parity: FAIL (scratch kept at $WORK)"
fi
exit "$status"
