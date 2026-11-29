"""4.8.0 m03: `RETURN *, expr` projects the variables in scope and the expression.

At 4.7.2 only a lone `RETURN *` was expanded; with other items the star was projected as the text '*' under an empty
column name (`CAST('*' AS VARCHAR(256)) AS ___`), and the query answered a wrong row without an error.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _result(query, params=None):
    return translate_to_sql(parse_query(query), params or {})


def _columns(query):
    return _result(query).select_aliases


def test_480_m03_star_and_an_expression():
    r = _result("MATCH (n) RETURN *, 1 AS x")
    assert "CAST('*'" not in "\n".join(r.sql), r.sql
    assert r.select_aliases == ["n_id", "n_labels", "n_props", "x"], r.select_aliases


def test_480_m03_the_star_stands_where_it_was_written():
    r = _result("MATCH (n) RETURN 1 AS a, *, 2 AS z")
    assert r.select_aliases == ["a", "n_id", "n_labels", "n_props", "z"], r.select_aliases


def test_480_m03_variables_come_in_alphabetical_order_nodes_relationships_paths():
    assert _columns("MATCH (n:P)-[r]->(m) RETURN *, n.name AS nm") == [
        "m_id", "m_labels", "m_props", "n_id", "n_labels", "n_props", "r", "nm"]
    assert _columns("MATCH p = (a)-[r]->(b) RETURN *, 1 AS x") == [
        "a_id", "a_labels", "a_props", "b_id", "b_labels", "b_props", "p", "r", "x"]


def test_480_m03_a_column_a_with_projected_is_in_the_star():
    assert _columns("MATCH (n) WITH n, 2 AS k RETURN *, k + 1 AS z") == ["k", "n_id", "n_labels", "n_props", "z"]


def test_480_m03_the_same_name_twice_is_a_column_name_conflict():
    with pytest.raises(SyntaxError, match="ColumnNameConflict"):
        _result("MATCH (n) RETURN n, *")
    with pytest.raises(SyntaxError, match="ColumnNameConflict"):
        _result("MATCH (n) RETURN *, n")


def test_480_m03_no_variables_in_scope_is_the_lone_stars_error():
    with pytest.raises(SyntaxError, match="NoVariablesInScope"):
        _result("RETURN *, 1 AS x")


def test_480_m03_a_lone_star_is_unchanged():
    assert _columns("MATCH (n:P)-[r]->(m) RETURN *") == [
        "m_id", "m_labels", "m_props", "n_id", "n_labels", "n_props", "r_s", "r_p", "r_o_id"]
