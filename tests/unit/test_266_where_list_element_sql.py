"""Spec 266 census item 16: a list element compared in a WHERE is read by its JSON, as a RETURN reads it.

`x.l[0] = true`, `head(x.l) = true`, `[x.p, size(x.q)][0] = true` and the rest compared JSON_TABLE's VARCHAR text
of the element (`... = 1`), so a stored true matched 1, a list holding the string 'true' matched true, and a list or
map element was null. Each compares `CY_LIST_ELEM` of the list, the element's JSON, through `CY_JCMP` with the
element's tag `j`, as a WITH-held list's element already did (`WITH n.tags AS t MATCH (m) WHERE t[0] = true`). The
answers are tests/e2e/test_266_where_list_element_e2e.py's; this pins the route on the laptop.
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query


class _Engine:
    def __init__(self, typed):
        self._typed_storage = typed

    def get_table_mapping(self, label):
        return None


def _where(cypher, typed=True):
    r = translator.translate_to_sql(parse_query(cypher), {}, engine=_Engine(typed))
    sql = r.sql if isinstance(r.sql, str) else r.sql[-1]
    wheres = [line for line in sql.split("\n") if line.startswith("WHERE ")]
    assert len(wheres) == 1, sql
    return wheres[0]


ELEMENT_COMPARISONS = [
    "MATCH (n) WHERE n.tags[0] = true RETURN n.node_id",
    "MATCH (n) WHERE n.tags[-1] = 'true' RETURN n.node_id",
    "MATCH (n) WHERE n.tags[0] <> 1 RETURN n.node_id",
    "MATCH (n) WHERE head(n.tags) = true RETURN n.node_id",
    "MATCH (n) WHERE last(n.tags) = [1, 2] RETURN n.node_id",
    "MATCH (n) WHERE [n.p, size(n.q)][0] = true RETURN n.node_id",
    "MATCH (n) WHERE head([n.p, size(n.q)]) = true RETURN n.node_id",
    "MATCH (n) WHERE last([size(n.q), n.p]) = {a: 1} RETURN n.node_id",
    "MATCH (n) WHERE [n.p, size(n.q)][n.i] = true RETURN n.node_id",
    "MATCH (a)-[r:R]->(b) WHERE r.tags[0] = true RETURN a.node_id",
    "MATCH (a)-[r:R]->(b) WHERE head(r.tags) = 'true' RETURN a.node_id",
    "MATCH (a)-[r:R]->(b) WHERE [r.p, size(r.q)][0] = true RETURN a.node_id",
]


@pytest.mark.parametrize("typed", [True, False])
@pytest.mark.parametrize("cypher", ELEMENT_COMPARISONS)
def test_a_list_element_in_a_where_is_compared_by_its_json(cypher, typed):
    where = _where(cypher, typed)
    assert re.search(r"CY_JCMP\(Graph_KG\.CY_LIST_ELEM\(", where), where[:300]
    assert "JSON_TABLE(" not in where and "JSON_ARRAYGET(" not in where, where[:300]


@pytest.mark.parametrize("cypher", [
    "MATCH (n) WITH n, n.tags AS t WHERE t[0] = true RETURN n.node_id",
    "MATCH (a)-[r:R]->(b) WITH a, r.tags AS t WHERE t[0] = true RETURN a.node_id",
])
def test_a_with_held_list_element_in_the_with_where_is_compared_by_its_json(cypher):
    where = _where(cypher)
    assert re.search(r"CY_JCMP\(Graph_KG\.CY_LIST_ELEM\(", where), where[:300]
    assert "JSON_TABLE(" not in where, where[:300]


def test_a_list_an_element_is_compared_from_spells_the_empty_string_as_json_does():
    """CY_LIST_ELEM reads JSON "" as ''; "\\u0000" is also the marked NUL string's JSON (census item 5)."""
    where = _where("MATCH (n) WHERE [n.p, size(n.q)][0] = '' RETURN n.node_id")
    assert "'\"\\u0000\"'" not in where


@pytest.mark.parametrize("cypher", [
    "MATCH (n) WHERE [n.p][0] = true RETURN n.node_id",  # the fold: n.p's own comparison
    "MATCH (n) WHERE n.p = true RETURN n.node_id",
])
def test_a_property_comparison_keeps_its_route(cypher):
    where = _where(cypher)
    assert "CY_LIST_ELEM(" not in where and "CY_JCMP_T(" in where, where[:300]
