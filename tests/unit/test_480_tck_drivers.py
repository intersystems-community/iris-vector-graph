"""4.9.0: scripts/tck/run_drivers.sh runs the TCK under every driver at the same time, each sharded over namespaces.

The release gate ran the TCK once per driver, each in one namespace: about 13 minutes per run, 3896 scenarios, the areas
one after another. run_sharded.sh already deals areas to namespaces; this adds the namespaces (made at once, dropped
after) and runs the drivers side by side, so a driver that fails cannot be hidden by the one that passes.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "tck" / "run_drivers.sh"


def _env(**extra):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("IVG_", "PYTEST_"))}
    e.update(extra)
    return e


def _dry(*args, **env):
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, cwd=REPO, timeout=60,
                          env=_env(IVG_TCK_DRY_RUN="1", **env))


def test_the_script_is_executable_shell_that_parses():
    assert SCRIPT.exists() and os.access(SCRIPT, os.X_OK)
    assert subprocess.run(["bash", "-n", str(SCRIPT)]).returncode == 0


def test_every_driver_and_shard_gets_a_namespace_of_its_own_under_the_scratch_prefix(tmp_path):
    res = _dry("-n", "3", str(tmp_path / "out"), "540=/x/py540", "541=/x/py541")
    assert res.returncode == 0, res.stderr
    setups = [ln.split()[-2] for ln in res.stdout.splitlines() if "setup_namespace.sh" in ln]
    assert len(setups) == 6 and len(set(setups)) == 6, res.stdout
    assert all(ns.startswith("IVG470TCK") and ns == ns.upper() and ns.isalnum() for ns in setups), setups
    runs = [ln for ln in res.stdout.splitlines() if "run_sharded.sh" in ln]
    assert len(runs) == 2
    for run, label in zip(runs, ("540", "541")):
        assert f"PYTHON=/x/py{label}" in run
        assert run.count("IVG470TCK") == 3


def test_the_two_drivers_never_share_a_namespace(tmp_path):
    res = _dry("-n", "2", str(tmp_path / "out"), "540=/x/a", "541=/x/b")
    runs = [ln for ln in res.stdout.splitlines() if "run_sharded.sh" in ln]
    sets = [{w for w in ln.split() if w.startswith("IVG470TCK")} for ln in runs]
    assert len(sets) == 2 and not (sets[0] & sets[1]) and all(len(s) == 2 for s in sets)


def test_the_namespaces_are_dropped_after_unless_kept(tmp_path):
    out = _dry("-n", "2", str(tmp_path / "out"), "540=/x/a").stdout
    assert out.count("make_scratch_namespace.py --drop") == 2
    kept = _dry("--keep", "-n", "2", str(tmp_path / "out"), "540=/x/a").stdout
    assert "--drop" not in kept


@pytest.mark.parametrize("args,why", [
    (["-n", "0", "o", "540=/x"], "positive integer"),
    (["-n", "x", "o", "540=/x"], "positive integer"),
    (["o"], "at least one"),
    (["o", "540"], "label=python"),
    (["o", "540=/x", "540=/y"], "twice"),
    (["o", "5-40=/x"], "letters and digits"),
])
def test_bad_arguments_are_refused_with_the_reason(args, why):
    res = _dry(*args)
    assert res.returncode == 2 and why in res.stderr, (res.returncode, res.stderr)


# ------------------------------------------------------------ what it does with the results (stub commands, no IRIS)


def _stub(path: Path, body: str) -> Path:
    path.write_text("#!/usr/bin/env bash\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _run_with_stubs(tmp_path, sharded_body, setup_body="exit 0\n", labels=("540=/x/a", "541=/x/b")):
    log = tmp_path / "calls.log"
    setup = _stub(tmp_path / "setup.sh", f'echo "setup $*" >> {log}\n{setup_body}')
    sharded = _stub(tmp_path / "sharded.sh", f'echo "sharded $PYTHON $*" >> {log}\n{sharded_body}')
    drop = _stub(tmp_path / "drop.sh", f'echo "drop $*" >> {log}\nexit 0\n')
    res = subprocess.run(
        ["bash", str(SCRIPT), "-n", "2", str(tmp_path / "out"), *labels], capture_output=True, text=True, cwd=REPO,
        timeout=120, env=_env(IVG_TCK_SETUP=str(setup), IVG_TCK_SHARDED=str(sharded), IVG_TCK_DROP=str(drop)))
    return res, log.read_text() if log.exists() else ""


def test_every_driver_passing_is_exit_0_and_both_ran(tmp_path):
    res, calls = _run_with_stubs(tmp_path, "echo shard-ok\nexit 0\n")
    assert res.returncode == 0, res.stdout + res.stderr
    assert calls.count("sharded /x/a") == 1 and calls.count("sharded /x/b") == 1
    assert "=== 540 ===" in res.stdout and "=== 541 ===" in res.stdout


def test_one_driver_failing_fails_the_run_and_the_other_still_ran_to_the_end(tmp_path):
    res, calls = _run_with_stubs(tmp_path, 'if [ "$PYTHON" = /x/b ]; then echo "3 scenarios failed"; exit 1; fi\nexit 0\n')
    assert res.returncode == 1, res.stdout + res.stderr
    assert "3 scenarios failed" in res.stdout
    assert calls.count("sharded") == 2


def test_a_namespace_that_could_not_be_made_fails_the_run_and_nothing_is_run_on_a_half_made_set(tmp_path):
    res, calls = _run_with_stubs(tmp_path, "exit 0\n", setup_body='case "$*" in *TCK541B*) exit 1;; esac\nexit 0\n')
    assert res.returncode == 1, res.stdout + res.stderr
    assert "sharded" not in calls, calls  # one namespace short: no run, and no pass
    assert "drop" in calls  # what was made is still dropped


def test_a_run_that_is_killed_is_a_failure_not_a_pass(tmp_path):
    res, _ = _run_with_stubs(tmp_path, 'if [ "$PYTHON" = /x/a ]; then kill -9 $$; fi\nexit 0\n')
    assert res.returncode == 1, res.stdout + res.stderr
