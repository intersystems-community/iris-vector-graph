"""4.8.0: a pattern comprehension that reads a variable bound outside it (a WITH column, an UNWIND variable, another
MATCH's node, a node a WITH stage carried), a `+` of two of them, a comprehension inside one, and the scope errors
for a variable only a comprehension binds.

Nothing here runs SQL: each case reads the translation. The live counterpart, which reads back the database, is
tests/e2e/test_480_cm_comprehension_e2e.py.
"""

from __future__ import annotations

import pytest

from tests.unit.cm_support_480 import dangling_aliases, statements


# --- 3. pattern comprehension scope ----------------------------------------------------------------------------------

OUTER_BOUND_BY_A_STAGE = [
    "MATCH (a:L) WITH a RETURN a.id, [(a)-[:R]->(b) | b.id] AS l",
    "MATCH (a:L) WITH a RETURN a.id, [(a)-[:R]->(b) WHERE b.x > a.x | b.id] AS l",
    "MATCH (a:L) WITH a, a.x AS ax RETURN a.id, [(a)-[:R]->(b) WHERE b.x > ax | b.id] AS l",
    "MATCH (a:L) WITH a, a.x AS ax RETURN a.id, [(a)-[:R]->(b) | ax] AS l",
    "MATCH (a:L) WITH a, count(*) AS c RETURN a.id, c, [(a)-[:R]->(b) WHERE b.x > a.x | b.id] AS l",
    "MATCH (a:L) WITH a ORDER BY a.id RETURN a.id, [(a)-[:R]->(b) WHERE b.x > a.x | b.id] AS l",
    "MATCH (a:L) WITH a WITH a, [(a)-[:R]->(b) WHERE b.x > a.x | b.id] AS l RETURN a.id, l",
]


@pytest.mark.parametrize("query", OUTER_BOUND_BY_A_STAGE)
def test_comprehension_reads_a_node_a_stage_carried(query):
    for sql in statements(query):
        assert dangling_aliases(sql) == set(), sql
        assert "Stage1.node_id" not in sql, sql


def test_comprehension_where_survives_a_stage_carried_node():
    # the WHERE is part of the answer: `b.x > a.x` must be in the SQL, not dropped by the single-hop reader
    sql = "\n".join(statements("MATCH (a:L) WITH a RETURN [(a)-[:R]->(b) WHERE b.x > a.x | b.id] AS l"))
    assert sql.count("'x'") >= 2, sql


def test_comprehension_where_reads_an_unwind_variable():
    q = "UNWIND [1, 5] AS t MATCH (a:L {id: 'a'}) RETURN t, [(a)-[:R]->(b) WHERE b.x > t | b.id] AS l"
    for sql in statements(q):
        assert dangling_aliases(sql) == set(), sql


def test_comprehension_where_reads_another_matched_node():
    q = "MATCH (a:L), (z:L {id: 'f'}) RETURN a.id, [(a)-[:R]->(b) WHERE b.x > z.x - 3 | b.id] AS l"
    for sql in statements(q):
        assert dangling_aliases(sql) == set(), sql


def test_comprehension_where_reads_a_node_an_unwound_list_held():
    q = "MATCH (a:L) WITH collect(a) AS ns UNWIND ns AS a RETURN a.id, [(a)-[:R]->(b) WHERE b.x > a.x | b.id] AS l"
    for sql in statements(q):
        assert dangling_aliases(sql) == set(), sql


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (a:L) RETURN [(a)-[:R]->(b) | b.id] AS l, b",
        "MATCH (a:L) RETURN [(a)-[:R]->(b) WHERE b.x > a.x | b.id] AS l, b.id",
        "MATCH (a:L) WITH a, [(a)-[:R]->(b) | b.id] AS l RETURN l, b.id",
        "MATCH (a:L) WHERE size([(a)-[:R]->(b) | b.id]) > 0 RETURN b.id",
        "MATCH (a:L) RETURN a.id ORDER BY [(a)-[:R]->(b) | b.id], b.id",
        "MATCH (a:L) RETURN [(a)-[:R]->(b) | z.id] AS l",
        "MATCH (a:L) RETURN [(a)-[:R]->(b) | [(b)-[:R]->(c) | c.id]] AS l, c",
    ],
)
def test_a_variable_only_a_comprehension_binds_is_a_scope_error_outside_it(query):
    with pytest.raises(SyntaxError, match=r"Undefined variable"):
        statements(query)


def test_two_comprehensions_added_are_a_list_concatenation_not_a_sum():
    sql = "\n".join(statements("MATCH (a:L) RETURN [(a)-[:R]->(b) | b.id] + [(a)<-[:R]-(b) | b.id] AS l"))
    assert "LIST_CONCAT" in sql, sql


def test_a_list_and_a_comprehension_added_are_a_list_concatenation():
    sql = "\n".join(statements("MATCH (a:L) RETURN ['y'] + [(a)<-[:R]-(b) | b.id] AS l"))
    assert "LIST_CONCAT" in sql, sql


def test_a_comprehension_inside_a_comprehension_is_a_list_element_not_a_string():
    # the inner comprehension is the outer's element as JSON text, concatenated into the outer's array; JSON_ARRAYAGG of
    # it listed the text as a quoted string ('["f"]')
    sql = "\n".join(statements("MATCH (a:L) RETURN [(a)-[:R]->(b) | [(b)-[:R]->(c) | c.id]] AS l"))
    assert "'[' || LIST(COALESCE(COALESCE((SELECT" in sql, sql
