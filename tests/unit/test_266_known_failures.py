"""Spec 266 T010: the matrices' strict-xfail lists, and the generator that writes them.

Each listed cell is a cell of its matrix today (a renamed writer or reader leaves no stale entry), and the list holds
the defects spec 266 names in its Background and leaves alone the answers 4.8.0 already gets right.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from tests.e2e import typed266_filters as fm
from tests.e2e import typed266_matrix as mx

REPO = Path(__file__).resolve().parents[2]
SC001 = REPO / "tests" / "e2e" / "typed266_known_failures.json"
SC002 = REPO / "tests" / "e2e" / "typed266_filter_known_failures.json"


def _gen():
    spec = importlib.util.spec_from_file_location("gen_known", REPO / "scripts" / "dev" / "gen_typed266_known_failures.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_generator_lists_only_the_failures_the_spec_fixes():
    gen = _gen()
    cells = {"a": ["pass", ""], "b": ["mismatch", "kind float"], "c": ["refused", "ValueError: x"]}
    assert gen.known_failures(cells, ("mismatch", "refused", "readfail")) == {"b": "mismatch", "c": "refused"}
    with pytest.raises(ValueError, match="1 cells"):
        gen.known_failures({**cells, "d": ["missing", "no row"]}, ("mismatch", "refused", "readfail"))
    with pytest.raises(ValueError, match="1 cells"):
        gen.known_failures({**cells, "e": ["refused", "the write lost the connection: ..."]},
                           ("mismatch", "refused", "readfail"))
    # a Bolt connection the server drops for one value is that reader's failure
    bolt = {"f": ["readfail", "ServiceUnavailable: Failed to read from defunct connection ..."]}
    assert gen.known_failures(bolt, ("readfail",)) == {"f": "readfail"}


def _listed(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))["cells"]


def test_each_sc001_entry_is_a_cell_of_the_matrix():
    ids = {mx.cell_id(store, w, g, case, r) for store, w, g, case, r in mx.cells()}
    listed = _listed(SC001)
    assert set(listed) <= ids, sorted(set(listed) - ids)[:5]
    assert set(listed.values()) <= {"mismatch", "refused", "readfail"}


def test_each_sc002_entry_is_a_cell_of_the_filter_matrix():
    listed = _listed(SC002)
    assert set(listed) <= {c.id for c in fm.cells()}
    assert set(listed.values()) <= {"wrongrows", "failed"}


def test_sc001_lists_no_fixed_length_path_element_cell_that_reads_a_stored_value():
    """`relationships(p)[0].p` reads the hop's property (`_path_hops_as_relationships`): a path element cell of a
    value every writer stores is off the list."""
    assert "edge-E1-path_element-int_1-default" not in _listed(SC001)


def test_sc001_lists_no_list_element_cell_its_return_prop_cell_passes():
    """`[n.p][0]` reads as `n.p` (spec 266 census item 5): a list element fails only where the property read does,
    so a stored true no longer reads as '1' through JSON_TABLE's VARCHAR."""
    listed = _listed(SC001)
    assert "node-N1-list_element-bool_true-default" not in listed
    extra = sorted(c for c in listed if "-list_element-" in c and c.replace("-list_element-", "-return_prop-") not in listed)
    assert extra == []


@pytest.mark.parametrize("cell", [
    "node-N1-return_prop-int_1-default", "node-N1-return_prop-float_0_95-default",
    "node-N1-return_prop-bool_true-default", "edge-E1-return_prop-int_1-default",
])
def test_sc001_leaves_out_what_4_8_0_answers(cell):
    assert cell not in _listed(SC001)


@pytest.mark.parametrize("cell,why", [
    ("edge-E1-return_prop-str_0_95-default", "T038: a relationship string '0.95' reads back as the string"),
    ("node-N1-return_prop-str_true-default", "T024-T026: a node string 'true' reads back as the string"),
    ("node-N1-return_prop-str_list-default", "T024-T026: a node string '[1, 2]' reads back as the string"),
    ("edge-E23n-return_prop-str_1-default", "a \"kind\"-line file's plain string '1' imports as 4.8.0 read it"),
    ("node-N1-export_ndjson-list_nan-default", "census item 19: a list holding NaN exports as its JSON text"),
    ("node-N17a-properties-null-default", "SET n.p = $v with a null parameter removes the property"),
])
def test_sc001_leaves_out_the_background_defects_fixed(cell, why):
    assert cell not in _listed(SC001), why
