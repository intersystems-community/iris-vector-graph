"""Spec 266 census item 5: an element of a list literal at a constant index reads as the element it names.

`[n.p][0]` is `n.p` (openCypher: the element of a list at an index), so it reads through the same typed reader as
`RETURN n.p` (`CY_TYPED_ID`, a typed-value column), and `[r.k][0]` through `RETURN r.k`'s (`CY_RPROP_T`). Read through
JSON_TABLE's VARCHAR column it answered a boolean as 1 / 0 and a list or map as null. Only a property chosen from a
list of literals, properties and parameters is picked: a graph value, an out-of-range or non-literal index and a list
holding an expression keep their reading.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query


class _Engine:
    def __init__(self, typed):
        self._typed_storage = typed

    def get_table_mapping(self, label):
        return None


def _q(cypher, typed=True, params=None):
    return translator.translate_to_sql(parse_query(cypher), params or {}, engine=_Engine(typed))


def _sql(r):
    return r.sql if isinstance(r.sql, str) else r.sql[-1]


def _select(r):
    return _sql(r).split("\nFROM", 1)[0]


@pytest.fixture(autouse=True)
def _reads_not_forced(monkeypatch):
    monkeypatch.setattr(translator, "TYPED_READS", False)


@pytest.mark.parametrize("typed", [True, False])
def test_a_node_property_picked_from_a_list_reads_as_the_property(typed):
    picked = _q("MATCH (n) RETURN [n.p][0]", typed)
    plain = _q("MATCH (n) RETURN n.p", typed)
    assert "JSON_TABLE" not in _sql(picked)
    alias = next(iter(picked.column_name_map))
    assert picked.column_name_map == {alias: "[n.p][0]"}  # the column keeps the expression's name
    assert _select(picked) == _select(plain).replace(" AS n_p", f" AS {alias}")
    assert picked.typed_value_columns == [alias for _ in plain.typed_value_columns]
    if typed:
        assert "CY_TYPED_ID(" in _select(picked) and picked.typed_value_columns == [alias]


def test_a_relationship_property_picked_from_a_list_reads_as_the_property():
    picked = _q("MATCH (a)-[r:R]->(b) RETURN [r.k][0] AS x")
    plain = _q("MATCH (a)-[r:R]->(b) RETURN r.k AS x")
    assert "JSON_TABLE" not in _sql(picked)
    assert "CY_RPROP_T(" in _select(picked)
    assert _select(picked) == _select(plain)
    assert picked.typed_value_columns == plain.typed_value_columns == ["x"]


@pytest.mark.parametrize("cypher, key", [
    ("MATCH (n) RETURN [1, n.p][-1] AS x", "p"),
    ("MATCH (n) RETURN [n.p, n.q][1] AS x", "q"),
    ("MATCH (n) RETURN [n.q, $v, 'a', n.p][3] AS x", "p"),
])
def test_the_index_names_the_element_counted_from_either_end(cypher, key):
    picked = _q(cypher, params={"v": 2})
    plain = _q(f"MATCH (n) RETURN n.{key} AS x")
    assert "JSON_TABLE" not in _sql(picked)
    assert _select(picked) == _select(plain)
    assert picked.typed_value_columns == ["x"]


def test_a_picked_property_in_a_where_reads_as_the_property():
    picked = _q("MATCH (n) WHERE [n.p][0] = true RETURN n.node_id AS i")
    plain = _q("MATCH (n) WHERE n.p = true RETURN n.node_id AS i")
    assert "JSON_TABLE" not in _sql(picked)
    assert _sql(picked) == _sql(plain)


@pytest.mark.parametrize("cypher", [
    "MATCH (n) RETURN [n][0] AS x",               # a graph value: a node taken from a list answers one dict
    "MATCH (n) RETURN [n.p][1] AS x",             # out of range: null
    "MATCH (n) RETURN [n.p][$i] AS x",            # an index known only from its parameter
    "MATCH (n) RETURN [n.p, size(n.q)][0] AS x",  # a list holding an expression
    "MATCH (n) RETURN [1, 2][0] AS x",            # no property: a literal list folds as before
])
def test_other_subscripts_of_a_list_literal_translate_as_before(cypher, monkeypatch):
    before = _q(cypher, params={"i": 0})
    monkeypatch.setattr(translator, "_pick_literal_list_element", lambda q: q)
    assert _sql(_q(cypher, params={"i": 0})) == _sql(before)
