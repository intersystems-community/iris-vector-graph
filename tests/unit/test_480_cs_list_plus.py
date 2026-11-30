"""4.8.0: `+` with a list on either side. openCypher: `list + list` joins them, `list + x` appends x, `x + list` prepends
it, and null on either side is null. The translation did that for a list literal and dropped or mis-added it for a stored
value (`n.l + n.m` answered [1, 2], and `SET n.l = n.l + n.m` stored the number 3).

Nothing here runs SQL; the live counterpart, which reads the answers and the stored values back on both routes, is
tests/e2e/test_480_cs_list_plus_e2e.py.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql
from tests.unit.cm_support_480 import statements


def _sql(query, params=None):
    return "\n".join(statements(query, params))


@pytest.mark.parametrize("expr", ["n.l + n.m", "n.m + n.l", "n.l + n.l2", "n.l + 'a'", "'a' + n.l", "n.l + $s"])
def test_a_return_of_plus_over_stored_values_joins_a_list_at_run_time(expr):
    sql = _sql(f"MATCH (n:L) RETURN {expr}", {"s": "q"})
    assert "LIST_CONCAT" in sql, sql


@pytest.mark.parametrize("expr", ["n.l + n.m", "n.m + n.l", "n.l + $s"])
def test_a_null_operand_makes_the_runtime_plus_null(expr):
    sql = _sql(f"MATCH (n:L) RETURN {expr}", {"s": "q"})
    assert "__la IS NULL OR __ra IS NULL THEN NULL" in sql, sql


@pytest.mark.parametrize("expr", ["n.l + null", "null + n.l", "[1] + null", "null + [1]", "n.m + null"])
def test_a_null_literal_operand_is_null(expr):
    sql = _sql(f"MATCH (n:L) RETURN {expr}")
    assert "LIST_CONCAT" not in sql and "CY_ARITH" not in sql, sql


def test_a_marker_beside_a_null_stays_in_the_statement_once():
    r = translate_to_sql(parse_query("MATCH (n:L) RETURN $xs + null"), {"xs": [5, 6]})
    sql = "\n".join(r.sql) if isinstance(r.sql, list) else r.sql
    flat = [p for group in r.parameters for p in group] if r.parameters and isinstance(r.parameters[0], list) else r.parameters
    assert sql.count("?") == len(flat), (sql, flat)


def test_a_return_of_a_plus_over_stored_values_reads_through_cy_typed():
    # the column holds a number, a string or the list's JSON text: CY_TYPED keeps a number's type, the engine reads the
    # list from its text
    r = translate_to_sql(parse_query("MATCH (n:L) RETURN n.l + n.m AS x"), {})
    assert "x" in r.typed_value_columns


def test_a_with_column_of_a_plus_over_stored_values_reads_through_cy_typed():
    r = translate_to_sql(parse_query("MATCH (n:L) WITH n.l + n.m AS x RETURN x"), {})
    assert "x" in r.typed_value_columns


def test_a_relationship_plus_is_read_as_a_relationship_property_is():
    r = translate_to_sql(parse_query("MATCH ()-[r:R]->() RETURN r.l + r.m"), {})
    assert r.rel_prop_text_columns == [0]


@pytest.mark.parametrize("value", ["n.l + n.m", "n.m + n.l", "n.l + n.l2", "n.a + n.b", "n.l + 5", "n.l + $x"])
def test_a_set_of_plus_over_stored_values_is_cy_arith_not_a_numeric_cast(value):
    sql = _sql(f"MATCH (n:L) SET n.p = {value}", {"x": 9})
    assert "CY_ARITH" in sql, sql
    assert "AS NUMERIC) + CAST" not in sql, sql


@pytest.mark.parametrize(
    "value",
    ["n.l + [n.m]", "[n.m] + n.l", "[n.m, 1] + [n.m]", "[0] + n.l + [n.m]", "n.l + [n.m + 1]"],
)
def test_a_set_of_plus_with_a_list_of_row_values_is_that_lists_value_read_ahead_of_the_write(value):
    sql = _sql(f"MATCH (n:L) SET n.p = {value}")
    assert "__PAIR_" in sql, sql


def test_a_set_of_a_list_parameter_beside_a_stored_value_is_read_ahead_of_the_write():
    sql = _sql("MATCH (n:L) SET n.p = n.l + $xs", {"xs": [5, 6]})
    assert "__PAIR_" in sql, sql


def test_a_set_of_null_plus_anything_writes_null():
    sql = _sql("MATCH (n:L) SET n.p = n.l + null")
    assert "CY_ARITH" not in sql and "LIST_CONCAT" not in sql, sql


@pytest.mark.parametrize("value", ["n.l + 'a'", "'a' + n.l"])
def test_a_set_of_a_string_beside_a_stored_value_joins_a_stored_list_as_an_element(value):
    sql = _sql(f"MATCH (n:L) SET n.p = {value}")
    assert "LIST_CONCAT" in sql and "||" in sql, sql


@pytest.mark.parametrize("value", ["n.a + 1", "n.a + 1.5", "n.a * 2", "n.a - n.b"])
def test_a_set_of_numeric_arithmetic_is_unchanged(value):
    sql = _sql(f"MATCH (n:L) SET n.p = {value}")
    assert "LIST_CONCAT" not in sql, sql
