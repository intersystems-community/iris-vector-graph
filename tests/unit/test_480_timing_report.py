"""4.8.0: scripts/dev/timing_report.py turns an IVG_TIMING_LOG into a per-file table (seconds, share), biggest first."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "dev" / "timing_report.py"


def _row(nodeid, when, duration, outcome="passed", worker="gw0"):
    return {"t": 1.0, "nodeid": nodeid, "when": when, "outcome": outcome, "duration": duration, "worker": worker, "pid": 1}


def _report(tmp_path, rows, *args):
    log = tmp_path / "t.jsonl"
    log.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return subprocess.run([sys.executable, str(SCRIPT), str(log), *args], capture_output=True, text=True, timeout=60)


def test_files_are_summed_over_setup_call_and_teardown_and_ranked_biggest_first(tmp_path):
    rows = [
        _row("tests/e2e/a.py::t1", "setup", 1.0), _row("tests/e2e/a.py::t1", "call", 2.0), _row("tests/e2e/a.py::t1", "teardown", 0.5),
        _row("tests/e2e/b.py::t1[x]", "call", 10.0), _row("tests/e2e/b.py::t2", "call", 5.0),
    ]
    res = _report(tmp_path, rows)
    assert res.returncode == 0, res.stderr
    lines = [ln for ln in res.stdout.splitlines() if ".py" in ln]
    assert lines[0].startswith("tests/e2e/b.py") and "15.0" in lines[0] and "81" in lines[0]  # 15 of 18.5 s
    assert lines[1].startswith("tests/e2e/a.py") and "3.5" in lines[1]
    assert "18.5" in res.stdout  # total


def test_outcomes_are_counted_per_file_and_a_failure_is_visible(tmp_path):
    rows = [_row("a.py::t1", "call", 1.0), _row("a.py::t2", "call", 1.0, outcome="failed"), _row("a.py::t3", "setup", 0.0, outcome="skipped")]
    out = _report(tmp_path, rows).stdout
    line = [ln for ln in out.splitlines() if ln.startswith("a.py")][0]
    assert "1 failed" in line and "1 skipped" in line and "1 passed" in line


def test_a_truncated_last_line_is_ignored_because_the_log_is_read_mid_run(tmp_path):
    log = tmp_path / "t.jsonl"
    log.write_text(json.dumps(_row("a.py::t", "call", 2.0)) + '\n{"t": 1.0, "nodeid": "a.py::u", "wh')
    res = subprocess.run([sys.executable, str(SCRIPT), str(log)], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0 and "a.py" in res.stdout and "2.0" in res.stdout


def test_top_limits_the_rows(tmp_path):
    rows = [_row(f"f{i}.py::t", "call", float(i + 1)) for i in range(5)]
    out = _report(tmp_path, rows, "--top", "2").stdout
    assert sum(1 for ln in out.splitlines() if ln.startswith("f")) == 2


def test_an_empty_or_missing_log_is_an_error_not_a_zero_table(tmp_path):
    res = subprocess.run([sys.executable, str(SCRIPT), str(tmp_path / "none.jsonl")], capture_output=True, text=True, timeout=60)
    assert res.returncode == 2
