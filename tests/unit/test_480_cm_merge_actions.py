"""4.8.0: `MERGE ... ON MATCH SET` / `ON CREATE SET` whose value reads the merged node through a function, CASE or
coalesce (`n.c = coalesce(n.c, 0) + 1`) named the MATCH alias `n0`, which the UPDATE of rdf_props does not have
(SQLCODE -23, nothing written).

Nothing here runs SQL: each case reads the translation. The live counterpart, which reads back the database, is
tests/e2e/test_480_cm_merge_actions_e2e.py.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql
from tests.unit.cm_support_480 import dangling_aliases, statements


# --- 1. ON MATCH SET / ON CREATE SET read the merged node through a function ----------------------------------------


ON_MATCH_VALUES = [
    "coalesce(n.c, 0) + 1",
    "coalesce(n.x, n.y)",
    "CASE WHEN n.y > 3 THEN 'big' ELSE 'small' END",
    "size(toString(n.c))",
    "toUpper(n.y)",
]


@pytest.mark.parametrize("value", ON_MATCH_VALUES)
def test_on_match_value_names_no_match_alias(value):
    for sql in statements(f"MERGE (n:L {{k: 1}}) ON MATCH SET n.v = {value}"):
        assert dangling_aliases(sql) == set(), sql


@pytest.mark.parametrize("value", ON_MATCH_VALUES)
def test_on_create_value_names_no_match_alias(value):
    for sql in statements(f"MERGE (n:L {{k: 1}}) ON CREATE SET n.c = 3, n.v = {value}"):
        assert dangling_aliases(sql) == set(), sql


def test_on_match_value_of_a_node_matched_by_label_only_names_no_match_alias():
    for sql in statements("MERGE (n:L) ON MATCH SET n.x = coalesce(n.c, 0) + 100"):
        assert dangling_aliases(sql) == set(), sql


def test_on_match_value_of_a_relationship_names_no_match_alias():
    q = "MATCH (a:A {k: 1}), (b:B {k: 2}) MERGE (a)-[r:R]->(b) ON MATCH SET r.count = coalesce(r.count, 0) + 1"
    for sql in statements(q):
        assert dangling_aliases(sql) == set(), sql


def test_on_match_value_of_a_relationship_is_not_the_expressions_text():
    q = "MATCH (a:A {k: 1}), (b:B {k: 2}) MERGE (a)-[r:R]->(b) ON MATCH SET r.count = coalesce(r.count, 0) + 1"
    r = translate_to_sql(parse_query(q), {})
    for params in r.parameters:
        assert not any(isinstance(p, str) and p.startswith("FunctionCall(") for p in params), params
