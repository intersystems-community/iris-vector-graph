"""4.8.0: a correlated `CALL { ... }` subquery keeps the order of the RETURN, reads as a WITH or WHERE value, and an
imported UNWIND value is a value, not a node.

Parse and translate only; tests/e2e/test_480_call_e2e.py runs the same queries against a database.
"""

import re

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _sql(query, params=None):
    r = translate_to_sql(parse_query(query), dict(params or {}))
    return r.sql if isinstance(r.sql, str) else "\n".join(r.sql)


def _top_select_items(sql):
    """The aliases of the outermost SELECT's items, in order."""
    last = sql.rsplit("\nSELECT ", 1)[-1] if sql.startswith("WITH") else sql[len("SELECT "):]
    depth, start, items = 0, 0, []
    end = len(last)
    for i, ch in enumerate(last):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and last[i:i + 6] == "\nFROM ":
            end = i
            break
    body = last[:end]
    depth = 0
    for i, ch in enumerate(body):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            items.append(body[start:i])
            start = i + 1
    items.append(body[start:])
    return [re.search(r'AS\s+"?(\w+)"?\s*$', it.strip()).group(1) for it in items]


@pytest.mark.parametrize(
    "form",
    [
        "CALL (a) { MATCH (a)-[:R]->(m) RETURN count(m) AS c }",
        "CALL { WITH a MATCH (a)-[:R]->(m) RETURN count(m) AS c }",
    ],
)
def test_the_columns_follow_the_return_in_both_import_forms(form):
    assert _top_select_items(_sql(f"MATCH (a:X) {form} RETURN a.k, c")) == ["a_k", "c"]
    assert _top_select_items(_sql(f"MATCH (a:X) {form} RETURN c, a.k")) == ["c", "a_k"]
    assert _top_select_items(_sql(f"MATCH (a:X) {form} RETURN a.k AS k, c AS n, a.j")) == ["k", "n", "a_j"]


def test_a_with_after_the_subquery_computes_its_value_in_the_stage():
    sql = _sql("MATCH (a:X) CALL (a) { MATCH (a)-[:R]->(m) RETURN count(m) AS c } WITH a, c WHERE c > 1 RETURN a.k, c")
    stage = sql.split("\n)\nSELECT", 1)[0]
    # the stage reads the count where it is computed (a WHERE cannot name a select alias), and does not select it twice
    assert "WHERE" in stage and "c AS c" not in stage, sql
    assert stage.count("COUNT(") == 2, sql


def test_the_subquery_value_can_be_ordered_by_and_filtered_on():
    sql = _sql("MATCH (a:X) CALL (a) { MATCH (a)-[:R]->(m) RETURN count(m) AS c } "
               "RETURN a.k ORDER BY c DESC")
    assert "ORDER BY" in sql and "COUNT(" in sql, sql


def test_an_imported_unwind_value_is_read_as_the_value():
    sql = _sql("UNWIND [1, 2] AS x CALL { WITH x RETURN x * 10 AS y } RETURN x, y")
    lateral = sql.split("CROSS JOIN LATERAL", 1)[1]
    assert "u0.x" in lateral and "u0.node_id" not in lateral, sql


def test_an_imported_unwind_value_in_a_scoped_call_is_read_as_the_value():
    sql = _sql("UNWIND [1, 2] AS x CALL (x) { RETURN x + 1 AS y } RETURN x, y")
    lateral = sql.split("CROSS JOIN LATERAL", 1)[1]
    assert "u0.x" in lateral and "u0.node_id" not in lateral, sql


def test_an_imported_node_is_still_read_by_its_id():
    sql = _sql("MATCH (a:X) CALL { WITH a MATCH (a)-[:R]->(m) RETURN m.k AS mk } RETURN a.k, mk")
    assert "n0.node_id" in sql.split("CROSS JOIN LATERAL", 1)[1], sql
