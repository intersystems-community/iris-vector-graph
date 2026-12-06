"""4.8.0: scripts/dev/e2e_parallel.sh is the one supported way to run the E2E suite under pytest-xdist.

It must turn on per-worker namespaces, ask for `--dist loadgroup`, take only a positive integer for the worker count, and
keep gate mode (a skip fails) on by default. IVG_E2E_DRY_RUN=1 prints the command instead of running it.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "dev" / "e2e_parallel.sh"


def _run(*args, env=None):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("IVG_", "PYTEST_"))}
    e.update({"IVG_E2E_DRY_RUN": "1", **(env or {})})
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env=e, cwd=REPO, timeout=60)


def test_the_script_is_executable_shell_that_parses():
    assert SCRIPT.exists() and os.access(SCRIPT, os.X_OK)
    assert subprocess.run(["bash", "-n", str(SCRIPT)]).returncode == 0


def test_it_turns_on_per_worker_namespaces_loadgroup_and_gate_mode():
    out = _run("-n", "6").stdout
    assert "IVG_XDIST_NAMESPACES=1" in out
    assert "IVG_GATE=1" in out
    assert "-n 6" in out and "--dist loadgroup" in out
    assert "tests/e2e" in out


def test_it_marks_the_run_parallel_so_the_throughput_floors_skip_as_gate_skips_allows():
    """The workers share one instance, so a wall-clock rate says nothing about IVG there. IVG_GATE_PARALLEL=1 is what
    test_stress_ingest and test_480_bulk_ingest_endpoint_id_cost read, and tests/e2e/gate_skips.txt allows their
    skip; a caller's own value is kept."""
    assert "IVG_GATE_PARALLEL=1" in _run().stdout
    assert "IVG_GATE_PARALLEL=0" in _run(env={"IVG_GATE_PARALLEL": "0"}).stdout
    skips = (REPO / "tests" / "e2e" / "gate_skips.txt").read_text()
    for test in ("test_stress_ingest.py::TestBulkIngestEdges::test_bulk_ingest_throughput_10k",
                 "test_480_bulk_ingest_endpoint_id_cost_e2e.py::test_*"):
        line = next(ln for ln in skips.splitlines() if test in ln)
        assert "throughput bound not checked under the parallel gate" in line
        reader = (REPO / "tests" / "e2e" / test.split("::")[0]).read_text()
        assert 'os.environ.get("IVG_GATE_PARALLEL") == "1"' in reader


def test_the_default_is_a_stated_number_of_workers():
    out = _run().stdout
    assert " -n 4 " in out + " "


def test_extra_arguments_reach_pytest_after_the_options_it_owns():
    out = _run("-n", "2", "--durations=0", "-k", "r306").stdout
    assert out.index("--dist loadgroup") < out.index("--durations=0") < out.index("-k r306")


def test_paths_given_narrow_the_run_instead_of_adding_to_the_whole_tree():
    out = _run("-n", "2", "tests/e2e/test_centrality_e2e.py", "tests/e2e/test_edge_weights.py").stdout
    assert "pytest tests/e2e -n" not in out  # the whole tree is not added to the named files
    assert "tests/e2e/test_centrality_e2e.py tests/e2e/test_edge_weights.py" in out
    assert out.index("-n 2") < out.index("tests/e2e/test_centrality_e2e.py")


@pytest.mark.parametrize("bad", ["0", "-3", "auto", "2.5", ""])
def test_a_worker_count_that_is_not_a_positive_integer_is_refused(bad):
    res = _run("-n", bad)
    assert res.returncode == 2, res.stdout + res.stderr
    assert "positive integer" in res.stderr


QUICK = REPO / "scripts" / "dev" / "quick.sh"


def _quick(*args, env=None):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("IVG_", "PYTEST_"))}
    e.update({"IVG_QUICK_DRY_RUN": "1", **(env or {})})
    return subprocess.run(["bash", str(QUICK), *args], capture_output=True, text=True, env=e, cwd=REPO, timeout=60)


def test_the_quick_tier_runs_the_unit_suite_under_xdist_with_the_container_hidden_as_ci_does():
    assert QUICK.exists() and os.access(QUICK, os.X_OK)
    res = _quick(env={"IVG_QUICK_FILES": ""})
    assert res.returncode == 0, res.stderr
    unit = [ln for ln in res.stdout.splitlines() if "tests/unit" in ln]
    assert len(unit) == 1
    for want in ("SKIP_IRIS_TESTS=true", "DOCKER_HOST=unix:///nonexistent", "-n auto", "-p no:cacheprovider"):
        assert want in unit[0], unit[0]


def test_the_quick_tier_runs_the_selected_e2e_files_in_parallel_in_gate_mode():
    res = _quick("-n", "3", env={"IVG_QUICK_FILES": "tests/e2e/test_centrality_e2e.py tests/e2e/test_edge_weights.py"})
    e2e = [ln for ln in res.stdout.splitlines() if "e2e_parallel.sh" in ln]
    assert len(e2e) == 1
    assert "-n 3" in e2e[0] and "tests/e2e/test_centrality_e2e.py tests/e2e/test_edge_weights.py" in e2e[0]


def test_no_selected_files_says_so_and_runs_no_e2e():
    res = _quick(env={"IVG_QUICK_FILES": ""})
    assert "e2e_parallel.sh" not in res.stdout
    assert "no E2E files" in res.stderr


def test_selected_files_with_no_container_is_not_a_pass():
    """Exit 3, the repo's 'could not conclude': the unit half ran, the E2E half did not."""
    res = _quick(env={"IVG_QUICK_FILES": "tests/e2e/test_edge_weights.py", "IVG_QUICK_NO_CONTAINER": "1"})
    assert res.returncode == 3, res.stdout + res.stderr
    assert "NOT RUN" in res.stderr


def test_dist_other_than_loadgroup_is_refused():
    res = _run("-n", "2", "--dist", "load")
    assert res.returncode == 2
    assert "loadgroup" in res.stderr


CT = "tests/e2e/test_460_r308_crosstype_e2e.py"


def test_the_whole_tree_run_slices_the_crosstype_file_beside_the_workers_instead_of_inside_them():
    out = _run("-n", "6").stdout.splitlines()
    xdist = [ln for ln in out if " -n 6 " in ln + " "]
    sliced = [ln for ln in out if "crosstype_sharded.sh" in ln]
    assert len(xdist) == 1 and f"--ignore={CT}" in xdist[0]
    assert len(sliced) == 1 and "-n 4" in sliced[0]


def test_crosstype_shards_sets_the_slice_count_and_zero_leaves_the_file_to_the_workers():
    out = _run("-n", "2", "--crosstype-shards", "3").stdout
    assert "crosstype_sharded.sh -n 3" in out
    off = _run("-n", "2", "--crosstype-shards", "0").stdout
    assert "crosstype_sharded.sh" not in off and "--ignore" not in off


def test_named_files_that_leave_the_crosstype_file_out_run_no_slices():
    out = _run("-n", "2", "tests/e2e/test_edge_weights.py").stdout
    assert "crosstype_sharded.sh" not in out and "--ignore" not in out


def test_naming_the_crosstype_file_runs_it_as_slices_and_not_as_a_worker_path():
    out = _run("-n", "2", CT, "tests/e2e/test_edge_weights.py").stdout.splitlines()
    pytest_line = [ln for ln in out if "tests/e2e/test_edge_weights.py" in ln][0]
    assert CT not in pytest_line.replace(f"--ignore={CT}", "")
    assert any("crosstype_sharded.sh" in ln for ln in out)


@pytest.mark.parametrize("bad", ["x", "-2", "1.5", ""])
def test_a_slice_count_that_is_not_a_whole_number_is_refused(bad):
    res = _run("-n", "2", "--crosstype-shards", bad)
    assert res.returncode == 2 and "whole number" in res.stderr


def test_the_environment_sets_the_default_slice_count():
    assert "crosstype_sharded.sh -n 2" in _run("-n", "2", env={"IVG_E2E_CROSSTYPE_SHARDS": "2"}).stdout
