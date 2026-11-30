"""4.8.0: `isNaN` of a value stored as the text 'NAN'.

A relationship weight of NaN is stored as the text "NAN" (as a Cypher `SET r.weight = 0.0 / 0` stores it). 4.7.2 tested
`x = CAST('NaN' AS DOUBLE)`, which IRIS answers true for that text; 4.8.0 tested only `x = x` (NaN is the one value that is
not equal to itself), which is true for the text 'NAN', so `isNaN(r.weight)` answered false for the stored NaN. A value
is NaN when it is equal to NaN as IRIS reads the text, or not equal to itself (a computed NaN).

Nothing here runs SQL; the live counterpart is tests/e2e/test_460_set_edge_weight_nonfinite_e2e.py.
"""

from __future__ import annotations

import pytest

from tests.unit.cm_support_480 import statements


@pytest.mark.parametrize(
    "query",
    [
        "MATCH ()-[r:R]->() RETURN isNaN(r.weight)",
        "MATCH (n:L) RETURN isNaN(n.v)",
        "RETURN isNaN(0.0 / 0)",
        "MATCH (n:L) WHERE isNaN(n.v) RETURN n",
    ],
)
def test_isnan_reads_the_text_nan_and_a_computed_nan(query):
    sql = "\n".join(statements(query))
    assert "= CAST('NaN' AS DOUBLE)" in sql, sql  # the stored text 'NAN'
    assert "IS NULL THEN NULL" in sql, sql  # null in, null out stays
    assert " = " in sql and "THEN 0 ELSE 1" in sql, sql  # a value not equal to itself is NaN too


def test_isnan_of_a_marker_names_it_once():
    sql = "\n".join(statements("RETURN isNaN($x)", {"x": 1.5}))
    assert sql.count("?") == 1, sql
