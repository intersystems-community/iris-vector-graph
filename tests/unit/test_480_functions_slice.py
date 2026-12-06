"""4.8.0 m19, m20: list slices whose bound is a variable, and slices whose bound can be no integer.

m19: `l[i..]`, `l[i..j]`, `l[i .. size(l)]` did not parse: `i..` was read as the property access `i.` and a second dot.
m20: `[1, 2, 3][..'x']` and `[[]..]` raised int()'s ValueError / TypeError out of the translator, and `[true..]`,
`[1.5..]`, `[..{a: 1}]` were accepted (the TCK slices only integers and null).
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _sql(query, params=None):
    r = translate_to_sql(parse_query(query), params or {})
    return "\n".join(r.sql) if isinstance(r.sql, list) else r.sql


def test_480_m19_a_variable_start_with_an_open_end_reads_to_the_end_of_the_list():
    sql = _sql("WITH [1, 2, 3] AS l, 1 AS i RETURN l[i..] AS r")
    # openCypher indexes from 0; the rows are numbered from 1, so the slice starts after row i (counted from the end
    # when i is negative, slen being the list's length) and runs to the end of the list
    assert "WHERE rn > CASE WHEN (Stage1.i) < 0 THEN slen + (Stage1.i) ELSE (Stage1.i) END)" in sql, sql


def test_480_m19_two_variable_bounds():
    sql = _sql("WITH [1, 2, 3] AS l, 1 AS i, 2 AS j RETURN l[i..j] AS r")
    assert "rn > CASE WHEN (Stage1.i) < 0 THEN slen + (Stage1.i) ELSE (Stage1.i) END AND rn <= CASE WHEN (Stage1.j) < 0 THEN slen + (Stage1.j) ELSE (Stage1.j) END" in sql, sql


def test_480_m19_a_variable_start_and_a_function_end_with_spaces_round_the_dots():
    sql = _sql("WITH [1, 2, 3] AS l, 1 AS i RETURN l[i .. size(l)] AS r")
    assert "rn > CASE WHEN (Stage1.i) < 0 THEN slen + (Stage1.i) ELSE (Stage1.i) END AND rn <= CASE WHEN (Graph_KG.JSON_ARRAYLENGTH(Stage1.l)) < 0 THEN slen + (Graph_KG.JSON_ARRAYLENGTH(Stage1.l)) ELSE (Graph_KG.JSON_ARRAYLENGTH(Stage1.l)) END" in sql, sql


def test_480_m19_a_variable_start_and_a_literal_end():
    sql = _sql("WITH [1, 2, 3] AS l, 1 AS i RETURN l[i..2] AS r")
    assert "rn > CASE WHEN (Stage1.i) < 0 THEN slen + (Stage1.i) ELSE (Stage1.i) END AND rn <= 2)" in sql, sql


def test_480_m19_a_function_call_start_is_not_a_property_access_either():
    sql = _sql("WITH [1, 2, 3] AS l RETURN l[head(l)..] AS r")
    assert "JSON_ARRAYGET(Stage1.l, 0)" in sql and "rn >" in sql, sql
    sql = _sql("WITH [1, 2, 3] AS l RETURN l[size(l) - 2..] AS r")
    assert "rn >" in sql, sql


def test_480_m19_property_bounds_and_the_property_access_that_still_parses():
    sql = _sql("MATCH (n:P) RETURN n.xs[n.i..n.j] AS r")
    assert "rn >" in sql, sql
    # a dot that is a property access, with no second dot after it, is unchanged
    assert _sql("WITH {a: [1, 2]} AS m RETURN m.a[0] AS r")


@pytest.mark.parametrize(
    "q",
    [
        "RETURN [1, 2, 3][..'x'] AS r",
        "RETURN [1, 2, 3]['x'..] AS r",
        "RETURN [1, 2, 3][[]..] AS r",
        "RETURN [1, 2, 3][true..] AS r",
        "RETURN [1, 2, 3][1.5..] AS r",
        "RETURN [1, 2, 3][..{a: 1}] AS r",
        "RETURN 'abc'[..'x'] AS r",
    ],
)
def test_480_m20_a_bound_that_is_no_integer_is_a_named_error(q):
    with pytest.raises(SyntaxError, match="InvalidArgumentType"):
        _sql(q)


@pytest.mark.parametrize(
    "q",
    ["RETURN [1, 2, 3][..null] AS r", "RETURN [1, 2, 3][null..] AS r", "RETURN [1, 2, 3][-3..-1] AS r",
     "RETURN [1, 2, 3][0..1] AS r", "RETURN 'abc'[1..2] AS r"],
)
def test_480_m20_integer_and_null_bounds_still_translate(q):
    assert _sql(q)
