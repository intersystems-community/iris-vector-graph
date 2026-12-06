"""4.9.0: tests/e2e/test_460_r308_crosstype_e2e.py in slices, and what proves the slices add up to the whole.

The file's six tests (two graph modes x comparison, math, size) loop their family's cases (962, 533, 47), with a
%SYSTEM.SQL.Purge before every case so that none is answered from an earlier case's cached plan (the file exists to catch a plan that keeps the
first call's types). One test is one pytest id, so pytest-xdist cannot split it; the file's own IVG_R308_CT_SHARD=k/n
runs every n-th case from the k-th, in n processes over n namespaces. scripts/dev/crosstype_sharded.sh runs those, and
scripts/dev/crosstype_merge.py refuses a run whose slices do not add up to every case of every family and mode.
"""

from __future__ import annotations

import collections
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "dev" / "crosstype_sharded.sh"
_spec = importlib.util.spec_from_file_location("crosstype_merge", REPO / "scripts" / "dev" / "crosstype_merge.py")
cm = importlib.util.module_from_spec(_spec)
sys.modules["crosstype_merge"] = cm
_spec.loader.exec_module(cm)

from tests.oracle import crosstype as ct  # noqa: E402

FAMILY_COUNTS = dict(collections.Counter(c.family for c in ct.all_cases()))


def _report(n, drop=None, extra_cases=None, disagree=None):
    """The reports n slices write: {key: {"cases": ..., "disagreements": [...], "known_now_right": []}}."""
    out = {}
    for mode in ("two", "one"):
        for family, total in FAMILY_COUNTS.items():
            for k in range(n):
                key = f"crosstype-{family}-{mode}-{k}of{n}"
                if key == drop:
                    continue
                cases = len(range(k, total, n)) + (1 if key == extra_cases else 0)
                out[key] = {"driver": "x", "cases": cases, "seconds": 1.0,
                            "disagreements": [{"label": "L"}] if key == disagree else [], "known_now_right": []}
    return out


def test_the_slices_of_every_family_cover_every_case_exactly_once():
    cases = ct.all_cases()
    assert len(cases) > 1000
    for n in (2, 3, 4, 8):
        seen = collections.Counter()
        for k in range(n):
            for family in FAMILY_COUNTS:
                part = [c for c in cases if c.family == family][k::n]
                seen.update(id(c) for c in part)
        assert len(seen) == len(cases) and set(seen.values()) == {1}, n


def test_slices_that_add_up_pass():
    assert cm.problems(_report(4), 4, FAMILY_COUNTS, modes=("two", "one")) == []


def test_a_missing_slice_is_named():
    key = "crosstype-comparison-one-2of4"
    probs = cm.problems(_report(4, drop=key), 4, FAMILY_COUNTS, modes=("two", "one"))
    assert any(key in p and "missing" in p for p in probs), probs


def test_one_case_more_or_fewer_than_the_family_has_fails():
    key = "crosstype-math-two-1of4"
    probs = cm.problems(_report(4, extra_cases=key), 4, FAMILY_COUNTS, modes=("two", "one"))
    assert any("math" in p and "two" in p and "cases" in p for p in probs), probs


def test_a_disagreement_in_one_slice_fails_and_names_that_slice():
    key = "crosstype-comparison-two-3of4"
    probs = cm.problems(_report(4, disagree=key), 4, FAMILY_COUNTS, modes=("two", "one"))
    assert any(key in p and "disagree" in p for p in probs), probs


def test_slices_of_another_count_are_not_mixed_in():
    mixed = {**_report(4), **_report(2)}
    probs = cm.problems(mixed, 4, FAMILY_COUNTS, modes=("two", "one"))
    assert probs == []  # only the 4-slice keys are read; the 2-slice run's keys do not add cases


def test_main_reads_report_files_and_exits_1_on_a_problem(tmp_path):
    good = tmp_path / "r0.json"
    good.write_text(json.dumps(_report(2)))
    ok = subprocess.run([sys.executable, str(REPO / "scripts/dev/crosstype_merge.py"), "-n", "2", str(good)],
                        capture_output=True, text=True, cwd=REPO, timeout=120)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    bad = tmp_path / "r1.json"
    bad.write_text(json.dumps(_report(2, drop="crosstype-size-one-0of2")))
    res = subprocess.run([sys.executable, str(REPO / "scripts/dev/crosstype_merge.py"), "-n", "2", str(bad)],
                         capture_output=True, text=True, cwd=REPO, timeout=120)
    assert res.returncode == 1 and "missing" in res.stdout


def test_main_merges_reports_that_each_slice_wrote_to_a_file_of_its_own(tmp_path):
    full = _report(2)
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps({k: v for k, v in full.items() if k.endswith("0of2")}))
    b.write_text(json.dumps({k: v for k, v in full.items() if k.endswith("1of2")}))
    res = subprocess.run([sys.executable, str(REPO / "scripts/dev/crosstype_merge.py"), "-n", "2", str(a), str(b)],
                         capture_output=True, text=True, cwd=REPO, timeout=120)
    assert res.returncode == 0, res.stdout + res.stderr


# ------------------------------------------------------------------------------ the runner


def _dry(*args, **env):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("IVG_", "PYTEST_"))}
    e.update({"IVG_CT_DRY_RUN": "1", **env})
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, cwd=REPO, timeout=60, env=e)


def test_the_runner_is_executable_shell_that_parses():
    assert SCRIPT.exists() and os.access(SCRIPT, os.X_OK)
    assert subprocess.run(["bash", "-n", str(SCRIPT)]).returncode == 0


def test_each_slice_gets_its_own_namespace_report_and_share_of_the_cases():
    res = _dry("-n", "3")
    assert res.returncode == 0, res.stderr
    runs = [ln for ln in res.stdout.splitlines() if "pytest" in ln]
    assert len(runs) == 3
    for k, ln in enumerate(runs):
        assert f"IVG_R308_CT_SHARD={k}/3" in ln
        assert f"IVG_NS_IVG460FXOC=IVG470X{k + 1}" in ln
        assert f"report-{k}.json" in ln
        assert "test_460_r308_crosstype_e2e.py" in ln
    assert len({ln.split("IVG_R308_REPORT=")[1].split()[0] for ln in runs}) == 3


def test_the_namespaces_are_made_before_the_runs_and_dropped_after_unless_kept():
    out = _dry("-n", "2").stdout.splitlines()
    made = [i for i, ln in enumerate(out) if "make_scratch_namespace.py IVG470X" in ln and "--drop" not in ln]
    ran = [i for i, ln in enumerate(out) if "pytest" in ln]
    dropped = [i for i, ln in enumerate(out) if "--drop" in ln]
    assert len(made) == 2 and len(ran) == 2 and len(dropped) == 2
    assert max(made) < min(ran) < max(ran) < min(dropped)
    assert not [ln for ln in _dry("-n", "2", "--keep").stdout.splitlines() if "--drop" in ln]


@pytest.mark.parametrize("bad", ["0", "x", "-1", ""])
def test_a_slice_count_that_is_not_a_positive_integer_is_refused(bad):
    res = _dry("-n", bad)
    assert res.returncode == 2 and "positive integer" in res.stderr


def test_the_slices_run_in_gate_mode_so_a_skip_is_a_failure():
    assert all("IVG_GATE=1" in ln for ln in _dry("-n", "2").stdout.splitlines() if "pytest" in ln)


def test_extra_pytest_arguments_reach_every_slice():
    runs = [ln for ln in _dry("-n", "2", "-k", "size").stdout.splitlines() if "pytest" in ln]
    assert len(runs) == 2 and all("-k size" in ln for ln in runs)
