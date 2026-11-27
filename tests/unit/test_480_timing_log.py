"""4.8.0: IVG_TIMING_LOG=<file> appends one JSON line per test phase, as each finishes.

`--durations` and `--junitxml` are written when the run ends, so a run of hours shows nothing until it is over (nobody
knew which E2E files held the hours). The log is readable while the run goes, works under pytest-xdist (each worker
appends whole lines), and is what scripts/dev/timing_report.py turns into a per-file table.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

_CONFTEST = """
import sys
sys.path.insert(0, {repo!r})
from tests import timing_log

def pytest_configure(config):
    timing_log.register(config)
"""
_TESTS = """
import time, pytest

def test_fast():
    pass

def test_sleeps():
    time.sleep(0.2)

def test_fails():
    assert 1 == 2

@pytest.mark.skip(reason="why")
def test_skipped():
    pass
"""


def _run(tmp_path: Path, *args, log: Path):
    (tmp_path / "pytest.ini").write_text("[pytest]\naddopts = -p no:cacheprovider\n")
    (tmp_path / "conftest.py").write_text(_CONFTEST.format(repo=str(REPO)))
    (tmp_path / "test_t.py").write_text(textwrap.dedent(_TESTS))
    # not inside the caller's xdist worker: a nested run must not inherit its worker name
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("PYTEST_XDIST")}, "IVG_TIMING_LOG": str(log)}
    return subprocess.run([sys.executable, "-m", "pytest", "-q", *args, "test_t.py"], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=120)


def _lines(log: Path):
    return [json.loads(ln) for ln in log.read_text().splitlines()]


def test_each_phase_of_each_test_is_logged_with_its_outcome_and_duration(tmp_path):
    log = tmp_path / "t.jsonl"
    _run(tmp_path, log=log)
    rows = {(r["nodeid"], r["when"]): r for r in _lines(log)}
    assert rows[("test_t.py::test_sleeps", "call")]["duration"] >= 0.2
    assert rows[("test_t.py::test_sleeps", "call")]["outcome"] == "passed"
    assert rows[("test_t.py::test_fails", "call")]["outcome"] == "failed"
    assert rows[("test_t.py::test_skipped", "setup")]["outcome"] == "skipped"
    assert {"nodeid", "when", "duration", "outcome", "worker", "pid", "t"} <= set(rows[("test_t.py::test_fast", "call")])


def test_it_logs_nothing_and_writes_nothing_when_the_variable_is_not_set(tmp_path):
    log = tmp_path / "t.jsonl"
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    (tmp_path / "conftest.py").write_text(_CONFTEST.format(repo=str(REPO)))
    (tmp_path / "test_t.py").write_text(textwrap.dedent(_TESTS))
    env = {k: v for k, v in os.environ.items() if k != "IVG_TIMING_LOG"}
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_t.py"], cwd=tmp_path, env=env,
                   capture_output=True, text=True, timeout=120)
    assert not log.exists()


def test_under_xdist_every_worker_appends_whole_lines_and_names_itself(tmp_path):
    log = tmp_path / "t.jsonl"
    res = _run(tmp_path, "-n", "2", log=log)
    assert "Traceback" not in res.stderr
    rows = _lines(log)
    assert {r["worker"] for r in rows} <= {"gw0", "gw1"} and len({r["worker"] for r in rows}) >= 1
    assert "master" not in {r["worker"] for r in rows}  # the controller re-fires worker reports: no duplicates
    assert sum(1 for r in rows if r["when"] == "call") == 3  # fast, sleeps, fails (skipped has no call)
