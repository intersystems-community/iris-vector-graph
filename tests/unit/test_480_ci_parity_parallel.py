"""4.8.0: scripts/ci-parity.sh builds its venvs and runs its three unit suites at the same time.

The three unit runs (Python 3.12 with each driver, Python 3.13) took 5.4 minutes each, one after another, of the
script's 21. Nothing in one depends on another, so they now run side by side (`scripts/dev/parallel_jobs.sh`), each in
a copy of the tree of its own and each under pytest-xdist. Running at once must not hide a failure: a job that fails
fails the script, whichever it is, and every job's output is printed.

`parallel_jobs.sh` is tested for what it does; ci-parity.sh is tested for what it is wired to. (Running ci-parity from
a unit test would run the unit suite inside itself: the plumbing was run end to end by hand, with
IVG_UNIT_TARGET narrowed to a passing file and then to a failing one, which must exit 1.)
"""

from __future__ import annotations

import re
import subprocess
import textwrap
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "dev" / "parallel_jobs.sh"
CI_PARITY = REPO / "scripts" / "ci-parity.sh"


def _bash(body: str, tmp_path: Path, timeout: int = 60):
    script = tmp_path / "t.sh"
    script.write_text("set -uo pipefail\nsource " + str(LIB) + f"\npj_init {tmp_path / 'pj'}\n" + textwrap.dedent(body))
    return subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=timeout)


def test_jobs_run_at_the_same_time(tmp_path):
    t0 = time.monotonic()
    res = _bash("""
        pj_start a sleep 2
        pj_start b sleep 2
        pj_start c sleep 2
        pj_wait
        echo rc=$?
    """, tmp_path)
    took = time.monotonic() - t0
    assert "rc=0" in res.stdout, res.stdout + res.stderr
    assert took < 5, f"three 2 s jobs took {took:.1f} s: they ran one after another"


def test_a_failing_job_fails_the_wait_and_the_others_still_run_and_print(tmp_path):
    res = _bash("""
        pj_start good1 bash -c 'echo hello-from-good1'
        pj_start bad bash -c 'echo about-to-fail; exit 7'
        pj_start good2 bash -c 'echo hello-from-good2'
        pj_wait
        echo rc=$?
    """, tmp_path)
    out = res.stdout
    assert "rc=1" in out, out
    assert "hello-from-good1" in out and "hello-from-good2" in out and "about-to-fail" in out
    assert re.search(r"bad.*FAILED.*exit 7", out), out
    assert "good1 FAILED" not in out and "good2 FAILED" not in out


def test_output_is_in_the_order_the_jobs_were_started_not_the_order_they_finished(tmp_path):
    res = _bash("""
        pj_start slow bash -c 'sleep 1.5; echo SLOW-LINE'
        pj_start fast bash -c 'echo FAST-LINE'
        pj_wait
    """, tmp_path)
    assert res.stdout.index("SLOW-LINE") < res.stdout.index("FAST-LINE")


def test_a_job_that_never_wrote_an_exit_code_counts_as_failed(tmp_path):
    """A killed job (SIGKILL, 137) leaves no rc file from its own subshell only if the subshell died too; that must
    not read as success."""
    res = _bash("""
        pj_start killed bash -c 'kill -9 $$'
        pj_wait
        echo rc=$?
    """, tmp_path)
    assert "rc=1" in res.stdout, res.stdout + res.stderr
    assert "killed FAILED" in res.stdout


def test_wait_with_no_jobs_is_a_success(tmp_path):
    assert "rc=0" in _bash("pj_wait\necho rc=$?\n", tmp_path).stdout


def test_a_shell_function_can_be_a_job(tmp_path):
    res = _bash("""
        f() { echo "in f with $1"; return 3; }
        pj_start fn f arg
        pj_wait
        echo rc=$?
    """, tmp_path)
    assert "in f with arg" in res.stdout and "rc=1" in res.stdout and "exit 3" in res.stdout


# --------------------------------------------------------------------------- what ci-parity is wired to


def _code() -> str:
    text = CI_PARITY.read_text().replace("\\\n", " ")
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))


def test_ci_parity_uses_the_job_runner_for_venvs_and_unit_suites():
    code = _code()
    assert re.search(r"source .*scripts/dev/parallel_jobs\.sh", code)
    assert re.search(r"pj_start .*venv", code), "venvs are built as jobs"
    assert re.search(r"pj_start .*unit", code), "the unit suites are jobs"


def test_every_wait_is_turned_into_a_failing_status():
    code = _code()
    waits = [ln.strip() for ln in code.splitlines() if re.match(r"\s*pj_wait\b", ln)]
    assert len(waits) >= 2
    for ln in waits:
        assert re.search(r"pj_wait\s*\|\|\s*(\{[^}]*)?status=1", ln), f"a failed job would not fail ci-parity: {ln}"


def test_the_unit_suite_runs_under_xdist_with_a_worker_count_that_can_be_set():
    code = _code()
    m = re.search(r'-m pytest "\$\{UNIT_TARGET[^}]*\}"[^\n]*', code)
    assert m, "the unit suite's pytest line"
    assert "-n " in m.group(0) and "UNIT_WORKERS" in m.group(0)
    assert "-p no:cacheprovider" in m.group(0)
    assert re.search(r"IVG_UNIT_WORKERS", code)


def test_each_unit_job_has_a_tree_of_its_own():
    code = _code()
    assert re.search(r'cp -Rp "\$WORK/src" "\$WORK/src-', code) or "src-$tag" in code, (
        "three runs writing into one tree is a different test than three runs in three")


def test_the_unit_run_still_hides_docker_and_skips_iris_tests():
    code = _code()
    assert "SKIP_IRIS_TESTS=true" in code and "DOCKER_HOST=unix:///nonexistent/ci-parity.sock" in code


@pytest.mark.parametrize("name", ["-p no:cacheprovider", "-rfE"])
def test_the_unit_options_that_matter_to_the_report_are_kept(name):
    assert name in _code()
