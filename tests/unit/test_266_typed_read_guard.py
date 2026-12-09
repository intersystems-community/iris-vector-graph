"""Spec 266 T017: the typed read path in the translator, behind `translator.TYPED_READS`.

On, `RETURN n.p` and `ORDER BY n.p` read the rdf_props row by its %ID (CY_TYPED_ID, CY_SORT_ID), `properties(n)` reads
through CY_PROPS_MAP_T, and `RETURN r.p` through CY_RPROP_T behind the leaf guard of iris_vector_graph.typed_kinds;
off, the SQL is 4.8.0's, byte for byte. Filters are not part of T017.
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


def _sql(cypher, on, monkeypatch):
    monkeypatch.setattr(translator, "TYPED_READS", on)
    r = translator.translate_to_sql(parse_query(cypher), {})
    return r.sql if isinstance(r.sql, str) else "\n".join(r.sql)


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_off_is_untouched(shape, monkeypatch):
    sql = _sql(SHAPES[shape], False, monkeypatch)
    for name in ("CY_TYPED_ID", "CY_SORT_ID", "CY_PROPS_MAP_T", "CY_RPROP_T"):
        assert name not in sql


def test_return_reads_the_row(monkeypatch):
    sql = _sql(SHAPES["return"], True, monkeypatch)
    for p, key in (("p2", "a"), ("p3", "b"), ("p4", "c")):
        assert f"Graph_KG.CY_TYPED_ID({p}.%ID) AS n_{key}" in sql
    assert "CY_TYPED(" not in sql and "CASE WHEN" not in sql


def test_properties_reads_the_typed_map(monkeypatch):
    sql = _sql(SHAPES["properties"], True, monkeypatch)
    assert "Graph_KG.CY_PROPS_MAP_T(n0.node_id, 'Graph_KG.rdf_props', n0.graph_id)" in sql
    assert "CY_PROPS_MAP(" not in sql


def test_order_by_sorts_by_the_rows_typed_key(monkeypatch):
    sql = _sql(SHAPES["order"], True, monkeypatch)
    assert sql.endswith("ORDER BY %EXACT(Graph_KG.CY_SORT_ID(p3.%ID)) ASC")
    assert "CY_SORT_KEY(" not in sql[sql.index("ORDER BY"):]


def test_filter_is_not_part_of_t017(monkeypatch):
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


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_an_as_of_translation_reads_as_off(shape, monkeypatch):
    """Spec 266 T055: an as-of read's rows are the scratch tables' (spec 265), and the typed row readers read the live
    rdf_props by %ID and the live markers, which are not the graph as of a revision. Its SQL is the off SQL over the
    scratch tables: the readers type a value from the bytes the scratch row holds."""
    monkeypatch.setattr(translator, "TYPED_READS", True)
    with translator.data_schema("IVGASOF1"):
        on = translator.translate_to_sql(parse_query(SHAPES[shape]), {})
    monkeypatch.setattr(translator, "TYPED_READS", False)
    with translator.data_schema("IVGASOF1"):
        off = translator.translate_to_sql(parse_query(SHAPES[shape]), {})
    assert on.sql == off.sql
    assert "IVGASOF1.rdf_props" in on.sql or "IVGASOF1.rdf_edges" in on.sql
