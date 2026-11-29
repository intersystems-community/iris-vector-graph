"""4.8.0: the Cypher function and expression bugs the manual sweep found (tests/unit/test_480_hunt_manual.py held them
as strict xfails; a case moves here, stronger, when its fix lands).

Translate-level: each test pins what the generated SQL means (the concatenation operator the dialect uses, the
ROUND scale bound), not only that a bad shape is gone. The live answers are in tests/e2e/test_480_functions_e2e.py.
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _sql(query, params=None):
    r = translate_to_sql(parse_query(query), params or {})
    return "\n".join(r.sql) if isinstance(r.sql, list) else r.sql


def _select_list(sql):
    """The text between the final top-level SELECT and its FROM (a one-column RETURN is all the cases need)."""
    return sql.split("\nFROM ")[0] if "\nFROM " in sql else sql


# --- m07: `+` of string-function results concatenates ---------------------------------------------------------------


@pytest.mark.parametrize(
    "q",
    [
        "MATCH (n:P) RETURN left(n.first, 1) + left(n.last, 1) AS r",
        "MATCH (n:P) RETURN right(n.first, 1) + right(n.last, 1) AS r",
        "MATCH (n:P) RETURN toString(n.a) + toString(n.b) AS r",
        "MATCH (n:P) RETURN trim(n.a) + trim(n.b) AS r",
        "MATCH (n:P) RETURN toUpper(n.a) + toLower(n.b) AS r",
        "MATCH (n:P) RETURN upper(n.a) + lower(n.b) AS r",
        "MATCH (n:P) RETURN ltrim(n.a) + rtrim(n.b) AS r",
        "MATCH (n:P) RETURN substring(n.a, 0, 2) + substring(n.b, 1) AS r",
        "MATCH (n:P) RETURN replace(n.a, 'x', 'y') + replace(n.b, 'x', 'y') AS r",
        "WITH 'ab' AS a, 'cd' AS b RETURN left(a, 1) + left(b, 1) AS r",
        "WITH 1 AS a, 2 AS b RETURN toString(a) + toString(b) AS r",
    ],
)
def test_480_m07_string_function_results_concatenate_with_the_sql_operator(q):
    """Both operands are strings by their function; the SQL dialect's concatenation is `||`, and IRIS reads `+` as
    numeric addition (a string is 0), so the column must hold no `+` between the two calls."""
    select = _select_list(_sql(q))
    assert " || " in select, select
    # no arithmetic plus between two call results: `) + <call>(` or `) + CAST(`
    assert not re.search(r"\)\s*\+\s*(Graph_KG\.)?\w*[A-Z_]+\(", select), select
    assert not re.search(r"\)\s*\+\s*CAST\(", select), select


def test_480_m07_a_string_function_beside_a_number_is_still_concatenation():
    """`toString(n.a) + 1` is a string in openCypher ('x1'), not the sum of IRIS's 0 and 1."""
    select = _select_list(_sql("MATCH (n:P) RETURN toString(n.a) + 1 AS r"))
    assert " || " in select and " + 1" not in select, select


def test_480_m07_numeric_plus_is_unchanged():
    """The new rule is about string-valued functions only: `size(n.a) + size(n.b)` and `abs(n.a) + 1` add."""
    select = _select_list(_sql("MATCH (n:P) RETURN size(n.a) + size(n.b) AS r"))
    assert "VARCHAR(3641144)) || CAST(" not in select, select
    select = _select_list(_sql("WITH 1 AS a RETURN abs(a) + 2 AS r"))
    assert "||" not in select, select
