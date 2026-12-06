"""The spec-gates adoption's shell tests (``tests/gates/*.sh``), run under pytest.

- ``no_ask_test.sh``: no gates hook asks the human; a call it cannot judge is denied with a
  message, and the three patched hooks are held in ``.specify/gates/.upgrade-holds``.
- ``changed_check_test.sh``: ``scripts/gates/changed-check.sh`` holds changed Python, markdown
  and shell files to ruff, prettier + markdownlint-cli2 and shellcheck, as a ratchet against
  the merge base.
- ``git_boundary_test.sh``: the git hooks in a throwaway repository wired like IVG's checkouts
  (a shared ``core.hooksPath`` whose hooks call the checkout's ``.specify/gates/hooks``).

The scripts need ``bash``, ``git``, ``jq``, ``ruff``, ``prettier``, ``markdownlint-cli2`` and
``shellcheck``. A script that finds one missing prints ``SKIP:`` and exits 0, and the test is
reported as skipped with the script's reason, never as a pass. ``IVG_REQUIRE_GATE_TOOLS=1``
makes a missing tool a failure instead (the gates workflow sets it).

Each script builds its sandboxes with ``mktemp -d`` under ``$TMPDIR`` and removes them; none
touches this repository.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ["no_ask_test.sh", "changed_check_test.sh", "git_boundary_test.sh"]


@pytest.mark.parametrize("name", SCRIPTS)
def test_gates_shell_script(name: str) -> None:
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not installed")
    script = ROOT / "tests" / "gates" / name
    assert script.is_file(), f"{script} is missing"
    proc = subprocess.run(
        [bash, str(script)], cwd=ROOT, capture_output=True, text=True, timeout=900
    )
    out = proc.stdout
    assert proc.returncode == 0, (
        f"{name} failed (exit {proc.returncode})\n--- stdout ---\n{out}\n--- stderr ---\n{proc.stderr}"
    )
    skip = [line for line in out.splitlines() if line.startswith("SKIP:")]
    if skip:
        pytest.skip(f"{name}: {skip[0]}")
    # A script that checked nothing must say so, never pass silently.
    assert "0 failure(s)" in out, f"{name} printed no summary line:\n{out}"
    assert "ok:" in out, f"{name} ran no case:\n{out}"
