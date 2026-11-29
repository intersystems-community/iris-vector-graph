"""4.8.0: a parameter in `coalesce()` stays a bind, whatever its value, and the answer keeps its type.

The first cut wrote a known parameter's value into the SQL text (`ELSE ((2)) END`, `ELSE 'x'') OR 1=1 --' END`): a
statement per distinct value in IRIS's cache, SQL text that depends on data, and the bind list short of the marker it
is pinned to (tests/unit/test_460_r239_param_in_function_arg.py). Parse and translate only; the typed answers are read
back live in tests/e2e/test_480_call_e2e.py.
"""

import re

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql

HOSTILE = "zq_coal') OR 1=1 --"
VALUES = [7301, 7302.5, "zq_coal_text", HOSTILE]

#: (query, the marker count its one parameter takes)
QUERIES = [
    "MATCH (n:L) RETURN coalesce(n.f, $k) AS c",
    "MATCH (n:L) RETURN coalesce($k, n.f) AS c",
    "MATCH (n:L) RETURN coalesce(n.f, $k, 9) AS c",
    "MATCH (n:L) RETURN coalesce(n.g, n.f, $k, 'z') AS c",
    "MATCH (n:L) RETURN toString(coalesce(n.f, $k)) AS c",
    "MATCH (n:L) WHERE coalesce(n.f, $k) <> 'zq_none' RETURN n.name AS c",
]


def _final(q, params):
    r = translate_to_sql(parse_query(q), dict(params))
    sql = r.sql if isinstance(r.sql, list) else [r.sql]
    return sql[-1], r.parameters[-1]


@pytest.mark.parametrize("value", VALUES, ids=["int", "float", "str", "hostile-quote"])
@pytest.mark.parametrize("q", QUERIES)
def test_a_parameter_value_is_never_written_into_the_sql(q, value):
    sql, params = _final(q, {"k": value})
    assert str(value) not in sql and "zq_coal" not in sql and "7301" not in sql and "7302" not in sql, sql
    assert sql.count("?") == len(params), (sql, params)
    assert [p for p in params if p == value and type(p) is type(value)] == [value], (sql, params)


@pytest.mark.parametrize("q", QUERIES)
def test_the_same_sql_text_serves_every_value_of_the_same_type(q):
    """No statement per distinct value: two ints (two strings) make the one text."""
    assert _final(q, {"k": 7301})[0] == _final(q, {"k": 4})[0]
    assert _final(q, {"k": "zq_coal_a"})[0] == _final(q, {"k": "zq_coal_b' --"})[0]


@pytest.mark.parametrize("q", QUERIES[:4])
def test_a_parameter_ahead_of_other_arguments_is_still_one_marker_and_keeps_its_type(q):
    """Each argument but the last is written twice by the typed form; a parameter among them is not, so it was
    read as text (`coalesce($k, n.f)` of 7 answered '7')."""
    sql, params = _final(q, {"k": 7301})
    assert "CAST(? AS VARCHAR" not in sql, sql
    assert re.search(r"CASE\b|CY_TYPED\(\?\)", sql), sql


def test_a_boolean_parameter_is_one_bind_that_reads_back_a_boolean():
    sql, params = _final("MATCH (n:L) RETURN coalesce(n.f, $k) AS c", {"k": True})
    assert params.count(True) == 1 and sql.count("?") == len(params), (sql, params)
    assert "'true'" in sql and "'false'" in sql, sql


def test_a_null_parameter_is_left_out_of_the_arguments():
    for q in QUERIES:
        sql, params = _final(q, {"k": None})
        assert sql.count("?") == len(params), (sql, params)
