"""Spec 266 census item 5: an element taken out of a list answers the value the list holds, typed.

`[n.p][0]` is `n.p` (openCypher: the element of a list at an index), so it reads through the same typed reader as
`RETURN n.p` (`CY_TYPED_ID`, a typed-value column), and `[r.k][0]` through `RETURN r.k`'s (`CY_RPROP_T`). So are
`head([n.p])`, `last([0, n.p])` and `[n.p, $v][$i]` with an integer `$i`: `_pick_literal_list_element` writes each as
the property it names. An element of a list literal that holds an expression, at any index, reads through
`CY_LIST_ELEM` over the list's typed JSON (`CY_PJSON_T`, `CY_RPJSON_T`), one call, in a typed-value column: read
through JSON_TABLE's VARCHAR column or JSON_ARRAYGET it answered a boolean as 1 / 0 and a list or map as null. An
element of a stored list or of a `collect()` already reads through `CY_LIST_ELEM`. A graph value keeps its reading.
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
    ("MATCH (n) RETURN [n.p, $v][$i] AS x", "p"),
    ("MATCH (n) RETURN [n.p, $v][$j] AS x", "p"),
    ("MATCH (n) RETURN head([n.p]) AS x", "p"),
    ("MATCH (n) RETURN head([n.q, n.p]) AS x", "q"),
    ("MATCH (n) RETURN last([0, n.p]) AS x", "p"),
])
def test_the_index_names_the_element_counted_from_either_end(cypher, key):
    picked = _q(cypher, params={"v": 2, "i": 0, "j": -2})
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
    "MATCH (n) RETURN [n.p][n.i] AS x",           # an index a row holds
    "MATCH (n) RETURN [n.p, size(n.q)][0] AS x",  # a list holding an expression
    "MATCH (n) RETURN [1, 2][0] AS x",            # no property: a literal list folds as before
])
def test_other_subscripts_of_a_list_literal_translate_as_before(cypher, monkeypatch):
    before = _q(cypher, params={"i": 0})
    monkeypatch.setattr(translator, "_pick_literal_list_element", lambda q, params=None: q)
    assert _sql(_q(cypher, params={"i": 0})) == _sql(before)


def test_head_and_last_of_a_relationship_property_read_as_the_property():
    plain = _select(_q("MATCH (a)-[r:R]->(b) RETURN r.k AS x"))
    for cypher in ("MATCH (a)-[r:R]->(b) RETURN head([r.k]) AS x", "MATCH (a)-[r:R]->(b) RETURN last([1, r.k]) AS x"):
        assert _select(_q(cypher)) == plain, cypher


#: a list literal holding an expression: one CY_LIST_ELEM over its typed JSON, the column a typed value (budget: one
#: call per row, no JSON_TABLE, no JSON_ARRAYGET)
@pytest.mark.parametrize("cypher, index", [
    ("MATCH (n) RETURN [n.p, size(n.q)][0] AS x", "0"),
    ("MATCH (n) RETURN [n.p, size(n.q)][-2] AS x", "-2"),
    ("MATCH (n) RETURN head([n.p, size(n.q)]) AS x", "0"),
    ("MATCH (n) RETURN last([size(n.q), n.p]) AS x", "-1"),
    ("MATCH (n) RETURN [n.p, size(n.q)][$i] AS x", "1"),
])
def test_an_element_of_a_list_holding_an_expression_reads_typed_json(cypher, index):
    r = _q(cypher, params={"i": 1})
    sel = _select(r)
    assert sel.count("CY_LIST_ELEM(") == 1 and sel.rstrip().endswith(f", {index}) AS x"), sel
    assert "JSON_TABLE" not in sel and "JSON_ARRAYGET" not in sel
    assert "CY_PJSON_T(" in sel
    assert r.typed_value_columns == ["x"]


def test_an_element_of_a_relationship_list_holding_an_expression_reads_typed_json():
    r = _q("MATCH (a)-[r:R]->(b) RETURN [r.k, size(r.q)][0] AS x")
    sel = _select(r)
    assert sel.count("CY_LIST_ELEM(") == 1 and "CY_RPJSON_T(" in sel and "JSON_TABLE" not in sel
    assert r.typed_value_columns == ["x"]


def test_an_element_at_an_index_a_row_holds_reads_typed_json():
    r = _q("MATCH (n) RETURN [n.p, n.q][n.i] AS x")
    sel = _select(r)
    assert sel.count("CY_LIST_ELEM(") == 1 and "JSON_ARRAYGET" not in sel
    assert r.typed_value_columns == ["x"]


@pytest.mark.parametrize("cypher, index", [
    ("MATCH (n) RETURN n.tags[0] AS x", "0"),
    ("MATCH (n) RETURN n.tags[-1] AS x", "-1"),
    ("MATCH (n) RETURN head(n.tags) AS x", "0"),
    ("MATCH (n) RETURN last(n.tags) AS x", "-1"),
    ("MATCH (n) RETURN collect(n.p)[0] AS x", "0"),
    ("MATCH (a)-[r:R]->(b) RETURN r.tags[0] AS x", "0"),
])
def test_an_element_of_a_stored_or_collected_list_reads_typed_json(cypher, index):
    r = _q(cypher)
    sel = _select(r)
    assert sel.count("CY_LIST_ELEM(") == 1 and sel.rstrip().endswith(f", {index}) AS x"), sel
    assert "JSON_TABLE" not in sel and "JSON_ARRAYGET" not in sel
    assert r.typed_value_columns == ["x"]


@pytest.mark.parametrize("cypher", [
    "MATCH (n) RETURN head([$v]) AS x",
    "MATCH (n) RETURN [$v, 1][$i] AS x",
    "MATCH (n) RETURN last([$v, size($w)]) AS x",
])
def test_a_list_known_before_the_query_runs_is_left_to_the_constant_fold(cypher, monkeypatch):
    """A list of parameters and literals holds no row value: its element is the constant fold's (266-e14's
    `_typed_constant` on the write side), not this rewrite's."""
    params = {"v": 1.5, "w": [1], "i": 0}
    before = _sql(_q(cypher, params=params))
    monkeypatch.setattr(translator, "_pick_literal_list_element", lambda q, params=None: q)
    assert _sql(_q(cypher, params=params)) == before


_NUL_SPELLING = "'\"\\u0000\"'"


@pytest.mark.parametrize("typed", [True, False])
@pytest.mark.parametrize(
    "cypher",
    [
        "MATCH (n) RETURN [n.p, size(n.q)][0] AS v",
        "MATCH (n) RETURN head([n.p, size(n.q)]) AS v",
        "MATCH (n) RETURN last([size(n.q), n.p]) AS v",
        "MATCH (n) RETURN [n.p, size(n.q)][n.i] AS v",
        "MATCH (n) RETURN collect(n.p)[0] AS v",
        "MATCH (a)-[r:T]->(b) RETURN [r.p, size(r.q)][0] AS v",
        "MATCH (a)-[r:T]->(b) RETURN head([r.p, size(r.q)]) AS v",
        "MATCH (a)-[r:T]->(b) RETURN collect(r.p)[0] AS v",
    ],
)
def test_a_list_an_element_is_read_from_spells_the_empty_string_as_json_does(cypher, typed):
    """CY_LIST_ELEM reads a JSON "" element as the empty string. "\\u0000", the spelling JSON_TABLE needs, is the
    marked one-character NUL string's JSON too, so `[n.p, size(n.q)][0]` of a stored '' answered '\\x00'."""
    select = _select(_q(cypher, typed))
    if typed:
        assert "CY_LIST_ELEM(" in select
    assert _NUL_SPELLING not in select


@pytest.mark.parametrize(
    "cypher",
    [
        "MATCH (n) RETURN [n.p, size(n.q)] AS v",
        "MATCH (n) RETURN collect(n.p) AS v",
        "MATCH (a)-[r:T]->(b) RETURN [r.p, size(r.q)] AS v",
    ],
)
def test_a_whole_list_keeps_the_empty_string_spelling(cypher):
    """The list itself is read by the engine's list rule ("\\u0000" is ''), unchanged."""
    assert _NUL_SPELLING in _select(_q(cypher))
