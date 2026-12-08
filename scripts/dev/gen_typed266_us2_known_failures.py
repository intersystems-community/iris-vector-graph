"""Write tests/e2e/typed266_us2_known_failures.json from a calibration run of the spec 266 US2 e2e files.

    IVG_266_US2_CALIBRATE=1 pytest tests/e2e/test_266_us2_*.py --junitxml=run.xml
    python scripts/dev/gen_typed266_us2_known_failures.py run.xml

Every failed cell is listed with the task whose change makes it pass (the writer's route decides it); a cell that
errored (setup, not an answer) is refused, as is a failure the run did not raise as an AssertionError.
"""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from tests.e2e import test_266_us2_edge_writers_e2e as ew  # noqa: E402

OUT = REPO / "tests" / "e2e" / "typed266_us2_known_failures.json"
PREFIX = {"test_266_us2_e2e": "us2-", "test_266_us2_row_granularity_e2e": "gran-"}


def task_of(key: str) -> str:
    head = key.split("-", 1)[0]
    if key.startswith("us2-"):
        return "T035+T038"
    if key == "gran-marked":
        return "T036+T038"
    if key.startswith(("gran-", "listnan-")) or head == "E3" or head in ew.PYTHON_WRITERS:
        return "T036"
    if head == "E12" or head in ew.CYPHER_WRITERS:
        return "T035"
    if head == "i5":
        return "T037"
    if head == "FR003":
        return ew.OVER[key.split("-")[1]][1]
    if head == "oneleaf":
        return ew.ONE_LEAF[key[len("oneleaf-"):].rsplit("-", 1)[0]][2]
    raise SystemExit(f"no task for cell {key}")


def main(path: str) -> None:
    cells = {}
    for tc in ET.parse(path).getroot().iter("testcase"):
        if tc.find("error") is not None:
            raise SystemExit(f"{tc.get('name')} errored; a setup error is no cell answer")
        failure = tc.find("failure")
        if failure is None:
            continue
        if not (failure.get("message") or "").startswith(("AssertionError", "Failed: DID NOT RAISE")):
            raise SystemExit(f"{tc.get('name')} failed with {failure.get('message', '')[:200]}")
        name = tc.get("name")
        if "[" not in name:
            raise SystemExit(f"{name} is no parametrized cell")
        module = tc.get("classname", "").rsplit(".", 1)[-1]
        key = PREFIX.get(module, "") + name[name.index("[") + 1 : -1]
        cells[key] = task_of(key)
    OUT.write_text(json.dumps({"cells": dict(sorted(cells.items()))}, indent=0) + "\n", encoding="utf-8")
    print(f"{len(cells)} cells -> {OUT}")


if __name__ == "__main__":
    main(sys.argv[1])
