"""4.8.0: three Cypher features the 4.7.2 syntax work refused, translator level (no database).

* OPTIONAL CALL: a row the call gives nothing for stays, with the call's columns null (a left join), for the scoped
  subquery `OPTIONAL CALL (a) { ... }` / `OPTIONAL CALL { WITH a ... }` and for `OPTIONAL CALL proc(...) YIELD ...`.
* Parenthesised quantified path patterns: `((a)-[:R]->(b)){1,3}` and `(a) (-[:R]->(b)){2}`.
* A dynamic label or property key that a row holds: `MATCH (n:$(row.label))`, `SET n[row.key] = v`.

tests/e2e/test_480_cypher_paths_e2e.py runs the same forms against a database and reads the answers back.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher.parser import CypherParseError, parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _sql(query, params=None):
    r = translate_to_sql(parse_query(query), params or {})
    return "\n".join(r.sql) if isinstance(r.sql, list) else r.sql


# --- OPTIONAL CALL ------------------------------------------------------------------------------------------------------


def test_an_optional_call_subquery_left_joins_its_lateral():
    """The shape that must not happen: a CROSS JOIN LATERAL, which drops the row the subquery gives nothing for."""
    sql = _sql("MATCH (a:P) OPTIONAL CALL { WITH a MATCH (a)-[:R]->(b) RETURN b.k AS bk } RETURN a.k, bk")
    assert "LEFT OUTER JOIN LATERAL" in sql
    assert "CROSS JOIN LATERAL" not in sql


def test_a_plain_call_is_still_a_cross_join_lateral():
    sql = _sql("MATCH (a:P) CALL { WITH a MATCH (a)-[:R]->(b) RETURN b.k AS bk } RETURN a.k, bk")
    assert "CROSS JOIN LATERAL" in sql and "LEFT OUTER JOIN LATERAL" not in sql


def test_an_optional_call_that_returns_what_it_matched_is_an_optional_match():
    call = _sql("MATCH (a:P) OPTIONAL CALL { WITH a MATCH (a)-[:R]->(b) RETURN b } RETURN a.k, b")
    same = _sql("MATCH (a:P) OPTIONAL MATCH (a)-[:R]->(b) RETURN a.k, b")
    assert call == same


def test_an_optional_scoped_call_is_the_same():
    a = _sql("MATCH (a:P) OPTIONAL CALL (a) { MATCH (a)-[:R]->(b) RETURN b.k AS bk } RETURN a.k, bk")
    b = _sql("MATCH (a:P) OPTIONAL CALL { WITH a MATCH (a)-[:R]->(b) RETURN b.k AS bk } RETURN a.k, bk")
    assert a == b


def test_an_optional_call_of_a_procedure_left_joins_the_procedure():
    sql = _sql("MATCH (a:P) OPTIONAL CALL ivg.neighbors('x') YIELD neighbor RETURN a.k, neighbor")
    assert "LEFT OUTER JOIN Neighbors" in sql
    assert "CROSS JOIN Neighbors" not in sql


def test_a_plain_procedure_call_is_still_a_cross_join():
    sql = _sql("MATCH (a:P) CALL ivg.neighbors('x') YIELD neighbor RETURN a.k, neighbor")
    assert "CROSS JOIN Neighbors" in sql


def test_an_optional_call_with_no_outer_clause_keeps_one_row():
    sql = _sql("OPTIONAL CALL ivg.neighbors('x') YIELD neighbor RETURN neighbor")
    assert "LEFT OUTER JOIN Neighbors" in sql


@pytest.mark.parametrize(
    "query, named",
    [
        ("MATCH (a:P) OPTIONAL CALL ivg.neighbors('x') YIELD neighbor WHERE neighbor = 'y' RETURN a", "YIELD ... WHERE"),
        ("OPTIONAL CALL ivg.neighbors('x') YIELD neighbor MATCH (m) RETURN m", "opening a query"),
    ],
)
def test_an_optional_call_it_cannot_keep_a_row_for_is_refused_by_name(query, named):
    with pytest.raises(CypherParseError, match="UnsupportedFeature: OPTIONAL CALL"):
        parse_query(query)


def test_an_optional_call_of_an_engine_procedure_is_refused_by_name():
    with pytest.raises(SyntaxError, match="UnsupportedFeature: OPTIONAL CALL db.labels"):
        _sql("OPTIONAL CALL db.labels() YIELD label RETURN label")
