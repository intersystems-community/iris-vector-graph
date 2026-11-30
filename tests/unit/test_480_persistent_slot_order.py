"""4.8.0 upgrade: a property added to a persistent class goes after the ones an installed release already stored.

`Graph.KG.LedgerRevision` and `Graph.KG.LedgerStats` have no Storage block in their source, so the compiler lays out the
row (their DEFAULT storage, `^Graph.KG.LedgerRevisionD`) from the order of the `Property` lines, one slot each. A
namespace upgraded in place is recompiled from the new source over rows written by the old one. A property added in the
middle moves every later property to the next slot, and an old row then reads its `stmt_first` and `stmt_last` as the
new `obs_instance` and `obs_connection` (found upgrading a ledger 4.7.2 wrote: history() failed on the integer where a
JSON text should be, and stmt_first, which maps a statement id to its revision, read NULL).

`fixtures/persistent_property_order_4_7_2.json` is the property order of every persistent class in iris_src/src at
v4.7.2, the last release that shipped one without the change. Every later release adds at the end. A release that
ships an explicit Storage block for a class says so in the fixture and is checked by the live upgrade test
(tests/e2e/test_480_upgrade_ledger_e2e.py).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "iris_src" / "src"
FROZEN = json.loads((Path(__file__).parent / "fixtures" / "persistent_property_order_4_7_2.json").read_text())


def _current_order(class_name: str) -> list:
    path = SRC / (class_name.replace(".", "/") + ".cls")
    text = path.read_text()
    return re.findall(r"^(?:Property|Relationship)\s+(\w+)", text, re.M)


@pytest.mark.parametrize("class_name", sorted(FROZEN))
def test_a_persistent_class_keeps_the_property_order_an_installed_release_stored(class_name):
    frozen = FROZEN[class_name]["properties"]
    assert not FROZEN[class_name]["explicit_storage"]
    now = _current_order(class_name)
    assert now[: len(frozen)] == frozen, (
        f"{class_name}: a property was added before a stored one. 4.7.2 stored {frozen}; the source now has {now}. "
        "Put a new property after the last one 4.7.2 stored, or an upgraded namespace reads its old rows shifted."
    )
