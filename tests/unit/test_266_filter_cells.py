"""Spec 266 T010 (SC-002): the filter matrix's cells and their expected rows (tests/e2e/typed266_filters.py), offline.

Known answers, each from tests/fixtures/cypher_compare.py's TCK rules: ``= 1`` matches 1 and 1.0 and not '1' or true;
``= 'true'`` matches only the string; ``< 1`` matches only numbers; ``= null`` matches nothing.
"""

from __future__ import annotations

import pytest

from tests.e2e import typed266_filters as fm

WRITTEN = {"i": 1, "f": 1.0, "s1": "1", "t": True, "st": "true", "f95": 0.95, "nan": float("nan"), "l": [1, 2],
           "sl": "[1, 2]", "none": None}
CASE_OF = {k: {"i": "int_1", "f": "float_1_0", "s1": "str_1", "t": "bool_true", "st": "str_true", "f95": "float_0_95",
               "nan": "float_nan", "l": "list_12", "sl": "str_list", "none": "null"}[k] for k in WRITTEN}


@pytest.mark.parametrize("form,op,probe,want", [
    ("cmp_literal", "=", "int_1", {"i", "f"}),
    ("cmp_param", "<>", "int_1", {"s1", "t", "st", "f95", "nan", "l", "sl"}),
    ("cmp_literal", "=", "str_true", {"st"}),
    ("cmp_literal", "=", "bool_true", {"t"}),
    ("cmp_with", "<", "int_1", {"f95"}),
    ("cmp_literal", ">=", "float_0_95", {"i", "f", "f95"}),
    ("cmp_literal", "=", "float_nan", set()),
    ("cmp_literal", "<>", "float_nan", {"i", "f", "s1", "t", "st", "f95", "nan", "l", "sl"}),
    ("cmp_literal", "=", "null", set()),
    ("cmp_literal", "<>", "null", set()),
    ("cmp_literal", "=", "list_12", {"l"}),
    ("cmp_literal", "<", "str_a", {"s1", "sl"}),
    ("in_literal", "", "int_1", {"i", "f"}),
    ("map_param", "", "str_list", {"sl"}),
])
def test_expected_ids(form, op, probe, want):
    cell = fm.Cell("node", None, form, op, probe)
    assert fm.expected_ids(cell, WRITTEN) == want
    fm.judge(cell, [[i] for i in want], WRITTEN, CASE_OF)
    with pytest.raises(fm.WrongRows):
        fm.judge(cell, [[i] for i in want | {"s1" if "s1" not in want else "none"}], WRITTEN, CASE_OF)


def test_order_by_judges_by_kind_then_value():
    cell = fm.Cell("node", None, "order_asc")
    # list, strings by code point ('1' < '[1, 2]' < 'true'), boolean, numbers, NaN, null (ReturnOrderBy1 [11])
    good = ["l", "s1", "sl", "st", "t", "f95", "i", "f", "nan", "none"]
    fm.judge(cell, [[i] for i in good], WRITTEN, CASE_OF)
    fm.judge(cell, [[i] for i in ["l", "s1", "sl", "st", "t", "f95", "f", "i", "nan", "none"]], WRITTEN, CASE_OF)
    with pytest.raises(fm.WrongRows):  # 'true' after true
        fm.judge(cell, [[i] for i in ["l", "s1", "sl", "t", "st", "f95", "i", "f", "nan", "none"]], WRITTEN, CASE_OF)
    fm.judge(fm.Cell("node", None, "order_desc"), [[i] for i in reversed(good)], WRITTEN, CASE_OF)


def test_distinct_keeps_kinds_apart():
    cell = fm.Cell("node", None, "distinct")
    rows = [[1], ["1"], [True], ["true"], [0.95], [float("nan")], [[1, 2]], ["[1, 2]"], [None]]
    fm.judge(cell, rows, WRITTEN, CASE_OF)  # 1 and 1.0 are one row
    with pytest.raises(fm.WrongRows):
        fm.judge(cell, rows + [[1.0]], WRITTEN, CASE_OF)
    with pytest.raises(fm.WrongRows):
        fm.judge(cell, [["1" if r == [True] else r[0]] for r in rows], WRITTEN, CASE_OF)


def test_every_cell_has_a_statement_and_a_unique_id():
    cells = fm.cells()
    assert len({c.id for c in cells}) == len(cells)
    for c in cells:
        q, params = fm.statement(c, "t266x")
        assert params["t"].startswith("t266xf") and ("$v" in q) == ("v" in params)
