"""Write tests/e2e/typed266_us4_known_failures.json from a calibration run of the spec 266 US4 e2e files.

    IVG_266_US4_CALIBRATE=1 pytest tests/e2e/test_266_us4_*.py --junitxml=run.xml
    python scripts/dev/gen_typed266_us4_known_failures.py run.xml            # a run before T053-T055
    python scripts/dev/gen_typed266_us4_known_failures.py run.xml --limits   # a run after them

Every failed cell is listed under its test name (``test_x[params]``) with the task whose change makes it pass, or
with ``--limits`` the limit it still fails for (``LIMITS``; a failure no limit names is refused). A cell that errored
(setup, not an answer) is refused.
"""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "tests" / "e2e" / "typed266_us4_known_failures.json"

#: test function -> task. Anything not named here is the typed apply's (T054).
TASK = {
    "test_a_typed_history_verifies": "T055",
    "test_post_commit_properties_store_each_kind": "T053",
    "test_post_commit_revision_id_is_the_revision_id_string": "T053",
    "test_s3_the_4_8_0_client_records_untyped_on_4_9_0_classes": "T053",
}
#: modules whose every failing cell is T055's (replay, diff, export, as-of), unless TASK names it
T055_MODULES = ("test_266_us4_version_control_e2e", "test_266_us4_history_e2e")
T055_PREFIXES = ("test_an_as_of_read",)


#: (test function prefix, case id fragment or None, limit) for a run after T053-T055 (typed266_us4.WHY)
LIMITS = (
    ("test_an_as_of_read_answers_each_qualifier", "float_neg0", "L-asof-neg0"),
    ("test_an_as_of_read_answers_each_qualifier", "float_nan", "L-asof-nonfinite"),
    ("test_an_as_of_read_answers_each_qualifier", "float_inf", "L-asof-nonfinite"),
    ("test_an_as_of_read_answers_each_qualifier", "float_ninf", "L-asof-nonfinite"),
)


def limit_of(name: str) -> str:
    for prefix, case, limit in LIMITS:
        if name.startswith(prefix) and (case is None or case in name):
            return limit
    raise SystemExit(f"{name} failed after T053-T055 and no limit names it")


def task_of(module: str, name: str) -> str:
    func = name.split("[", 1)[0]
    if func in TASK:
        return TASK[func]
    if module in T055_MODULES or func.startswith(T055_PREFIXES):
        return "T055"
    return "T054"


def main(path: str, limits: bool = False) -> None:
    cells = {}
    for tc in ET.parse(path).getroot().iter("testcase"):
        name = tc.get("name")
        if tc.find("error") is not None:
            raise SystemExit(f"{name} errored; a setup error is no cell answer")
        if tc.find("failure") is None:
            continue
        module = tc.get("classname", "").rsplit(".", 1)[-1]
        if name in cells:
            raise SystemExit(f"{name} is in two files")
        cells[name] = limit_of(name) if limits else task_of(module, name)
    OUT.write_text(json.dumps({"cells": dict(sorted(cells.items()))}, indent=0) + "\n", encoding="utf-8")
    print(f"{len(cells)} cells -> {OUT}")


if __name__ == "__main__":
    main(sys.argv[1], "--limits" in sys.argv[2:])
