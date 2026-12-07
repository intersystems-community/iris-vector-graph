"""Spec 266 T017: the read-path spike in the translator, behind `translator.TYPED_READS`.

On, `RETURN n.p`, `properties(n)`, `ORDER BY n.p` and `RETURN r.p` read through the typed twins behind the guard of
iris_vector_graph.typed_kinds; off, the SQL is 4.8.0's, byte for byte. Filters are not part of the spike.
"""

from __future__ import annotations

import pytest

from iris_vector_graph import typed_kinds as tk
from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query

SHAPES = {
    "return": "MATCH (n:L) RETURN n.a, n.b, n.c",
    "properties": "MATCH (n:L) RETURN properties(n)",
    "order": "MATCH (n:L) RETURN n.id ORDER BY n.p",
    "filter": "MATCH (n:L) WHERE n.c = 'v7' RETURN n.a",
    "rel": "MATCH (a:L)-[r:R]->(b) RETURN r.p",
}


def _sql(cypher, on, monkeypatch, mode="guard", keys=None):
    monkeypatch.setattr(translator, "TYPED_READS", on)
    monkeypatch.setattr(translator, "TYPED_READS_MODE", mode)
    monkeypatch.setattr(translator, "TYPED_KEYS", keys)
    r = translator.translate_to_sql(parse_query(cypher), {})
    return r.sql if isinstance(r.sql, str) else "\n".join(r.sql)


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_off_is_untouched(shape, monkeypatch):
    sql = _sql(SHAPES[shape], False, monkeypatch)
    for name in ("CY_TYPED_T", "CY_PROPS_MAP_T", "CY_SORT_T", "CY_PKIND_T", "CY_RPROP_T"):
        assert name not in sql


def test_return_reads_behind_the_guard(monkeypatch):
    sql = _sql(SHAPES["return"], True, monkeypatch)
    for p in ("p2", "p3", "p4"):
        guarded = (f"CASE WHEN {tk.node_guard_sql(p + '.val')} THEN Graph_KG.CY_TYPED_T(%EXACT({p}.val), {p}.graph_id, "
                   f'{p}.s, {p}."key") ELSE Graph_KG.CY_TYPED(%EXACT({p}.val)) END')
        assert guarded in sql


def test_properties_reads_the_typed_map(monkeypatch):
    sql = _sql(SHAPES["properties"], True, monkeypatch)
    assert "Graph_KG.CY_PROPS_MAP_T(n0.node_id, 'Graph_KG.rdf_props', n0.graph_id)" in sql
    assert "CY_PROPS_MAP(" not in sql


def test_order_by_sorts_by_the_typed_key_behind_the_guard(monkeypatch):
    sql = _sql(SHAPES["order"], True, monkeypatch)
    order = sql[sql.index("ORDER BY"):]
    assert f"CASE WHEN {tk.node_guard_sql('p3.val')} THEN Graph_KG.CY_SORT_T(p3.val, Graph_KG.CY_PKIND_T(" in order
    assert "ELSE Graph_KG.CY_SORT_KEY(p3.val, 'x') END" in order


def test_filter_is_not_part_of_the_spike(monkeypatch):
    on, off = _sql(SHAPES["filter"], True, monkeypatch), _sql(SHAPES["filter"], False, monkeypatch)
    assert on[on.index("WHERE"):] == off[off.index("WHERE"):]


def test_rel_return_reads_behind_the_leaf_guard(monkeypatch):
    sql = _sql(SHAPES["rel"], True, monkeypatch)
    assert tk.rel_guard_sql("e3.qualifiers", "p") in sql
    assert "Graph_KG.CY_RPROP_T(e3.qualifiers, e3.graph_id, e3.s, e3.p, e3.o_id, e3.ekey, 'p')" in sql
    assert "ELSE Graph_KG.CY_REL_PROP(e3.qualifiers, '$.p') END" in sql


def test_rel_key_without_a_guard_reads_every_row_typed(monkeypatch):
    sql = _sql("MATCH (a:L)-[r:R]->(b) RETURN r.`a b`", True, monkeypatch)
    assert "Graph_KG.CY_RPROP_T(e3.qualifiers, e3.graph_id, e3.s, e3.p, e3.o_id, e3.ekey, 'a b')" in sql
    assert "CY_REL_PROP(" not in sql


def test_rel_filter_keeps_json_value(monkeypatch):
    on = _sql("MATCH (a:L)-[r:R]->(b) WHERE r.p = 1 RETURN a.id", True, monkeypatch)
    off = _sql("MATCH (a:L)-[r:R]->(b) WHERE r.p = 1 RETURN a.id", False, monkeypatch)
    assert on[on.index("WHERE"):] == off[off.index("WHERE"):]


def test_rowid_mode_reads_the_row(monkeypatch):
    sql = _sql(SHAPES["return"], True, monkeypatch, mode="rowid")
    for p in ("p2", "p3", "p4"):
        assert f"Graph_KG.CY_TYPED_ID({p}.%ID) AS" in sql
    assert "CY_TYPED(" not in sql and "CASE WHEN" not in sql
    order = _sql(SHAPES["order"], True, monkeypatch, mode="rowid")
    assert order.endswith("ORDER BY %EXACT(Graph_KG.CY_SORT_ID(p3.%ID)) ASC")


def test_rowid_mode_leaves_a_rel_read_guarded(monkeypatch):
    assert _sql(SHAPES["rel"], True, monkeypatch, mode="rowid") == _sql(SHAPES["rel"], True, monkeypatch)


def test_per_key_flag_reads_an_unflagged_key_as_before(monkeypatch):
    sql = _sql(SHAPES["return"], True, monkeypatch, mode="rowid", keys={"a"})
    assert "Graph_KG.CY_TYPED_ID(p2.%ID) AS n_a" in sql
    assert "Graph_KG.CY_TYPED(%EXACT(p3.val)) AS n_b" in sql and "Graph_KG.CY_TYPED(%EXACT(p4.val)) AS n_c" in sql
