"""Spec 266: ledger verify finds a relationship qualifier NaN or infinity the same in the ledger and the tables.

The ledger records the float as Python spells it ('nan', 'inf', '-inf'); the row holds the JSON string "NAN", "INF" or
"-INF" (REL_FLOAT_LEAVES). The string-kind check verify gained for marked strings ran before that rule, so every typed
relationship holding NaN or an infinity diverged with nothing changed (T080b: test_266_us4_genesis, two cells).
"""

import pytest

from iris_vector_graph.ledger.record_types import TypedText
from iris_vector_graph.ledger.replay import _qual_same


@pytest.mark.parametrize("ledger, table", [("nan", "NAN"), ("inf", "INF"), ("-inf", "-INF")])
def test_a_ledger_float_nonfinite_matches_the_rows_spelling(ledger, table):
    assert _qual_same(TypedText(ledger, "float"), table)


@pytest.mark.parametrize("ledger, table", [("nan", "NAN"), ("inf", "INF"), ("-inf", "-INF")])
def test_a_ledger_float_nonfinite_differs_from_a_marked_string_of_that_spelling(ledger, table):
    assert not _qual_same(TypedText(ledger, "float"), TypedText(table, "string"))


def test_a_ledger_string_inf_still_differs_from_the_float_row():
    # a typed string record 'inf' is no float, whatever the row spells
    assert not _qual_same(TypedText("inf", "string"), "INF")


def test_a_ledger_float_finite_does_not_match_a_nonfinite_row():
    assert not _qual_same(TypedText("1.5", "float"), "INF")
