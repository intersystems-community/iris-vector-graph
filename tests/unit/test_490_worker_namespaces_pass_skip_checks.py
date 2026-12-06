"""4.9.0: under pytest-xdist every E2E file gets a namespace its own skip checks accept, as it does serially.

Run 2 of the parallel gate on the release host: about 2,000 tests skipped (gate-skip errors) because a worker handed
its files namespaces they reject: a primary file got the worker's IVG470W<k> where it checks for IVG460FX*, a
USER-only file got IVG470W<k>. This collects the whole E2E tree twice, as the serial gate and as worker gw0 of two,
with the gate's namespaces on and no IRIS reached, leaving out the files the parallel phase leaves to the serial one
(`xdist_ivg.serial_files`). Every skip in force at collection under the worker must also be in force serially: one
that is not is a file the worker gave a namespace it rejects.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests import xdist_ivg

REPO = Path(__file__).resolve().parents[2]
#: Two collections of tests/e2e side by side, about 2 min 40 s: out of the default unit run (pyproject addopts), run by
#: scripts/ci-parity.sh with `-m whole_tree`.
pytestmark = [pytest.mark.slow, pytest.mark.whole_tree]


def _collect(role: str, out: Path, ignore) -> subprocess.Popen:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("IVG_", "PYTEST_XDIST", "PYTEST_ADDOPTS")) and k != "SKIP_IRIS_TESTS"}
    env.update({"IVG_SIM_ROLE": role, "IVG_SIM_OUT": str(out), "IVG_GATE_RUN_ID": "AB12",
                "SKIP_IRIS_TESTS": "false",  # its module-level skip would hide every other check
                "DOCKER_HOST": "unix:///nonexistent/ivg-sim.sock"})  # no container is reached
    if role == "worker":
        env.update({"PYTEST_XDIST_WORKER": "gw0", xdist_ivg.ENABLE_VAR: "1", xdist_ivg.WORKERS_VAR: "2"})
    cmd = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
           "-p", "tests.unit.xdist_worker_sim", "tests/e2e", *(f"--ignore={f}" for f in ignore)]
    return subprocess.Popen(cmd, cwd=REPO, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def _skips(out: Path) -> set:
    if not out.exists():
        return set()
    return {(r["nodeid"], r["reason"]) for r in map(json.loads, out.read_text().splitlines())}


def test_no_e2e_file_on_a_worker_gets_a_namespace_its_own_skip_checks_reject(tmp_path):
    serial = xdist_ivg.serial_files(REPO, ["tests/e2e"])
    runs = {role: (tmp_path / f"{role}.jsonl", _collect(role, tmp_path / f"{role}.jsonl", serial))
            for role in ("solo", "worker")}
    for role, (out, proc) in runs.items():
        log, _ = proc.communicate(timeout=1200)
        assert proc.returncode == 0, f"{role} collection exited {proc.returncode}:\n{log[-4000:]}"
    solo, worker = (_skips(runs[r][0]) for r in ("solo", "worker"))
    # The child runs with no IVG_* variable, so the r314 files' own skip ("IVG_R314_HOST or IVG_R314_NAMESPACE is not
    # set") is in force both ways whatever the host runs: seen, the marks are being read.
    for role, got in (("solo", solo), ("worker", worker)):
        assert any("IVG_R314_HOST" in reason for _, reason in got), f"the {role} collection read no skip mark"
    only_on_worker = sorted(worker - solo)
    files = sorted({nodeid.split("::", 1)[0] for nodeid, _ in only_on_worker})
    assert not only_on_worker, (f"{len(only_on_worker)} skips in force on a worker and not serially, in {files}; "
                                f"first: {only_on_worker[:5]}")
