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


def _as_of_sql(cypher, marks, monkeypatch, typed_reads=False):
    monkeypatch.setattr(translator, "TYPED_READS", typed_reads)
    with translator.data_schema("IVGASOF1"), translator.as_of_marks(marks):
        r = translator.translate_to_sql(parse_query(cypher), {})
    return r.sql if isinstance(r.sql, str) else "\n".join(r.sql)


@pytest.mark.parametrize("typed_reads", [False, True])
def test_an_as_of_read_with_marked_rows_reads_each_node_value_with_its_scratch_marker(typed_reads, monkeypatch):
    """Spec 266 T055: an as-of row carries the marker the live row of that revision had (vmark), and the read passes
    it to CY_TYPED_AT beside the value, whatever TYPED_READS says: the scratch rows are the graph read."""
    sql = _as_of_sql(SHAPES["return"], True, monkeypatch, typed_reads)
    for p in ("p2", "p3", "p4"):
        assert f"Graph_KG.CY_TYPED_AT(%EXACT({p}.val), {p}.vmark)" in sql or f"Graph_KG.CY_TYPED_AT({p}.val, {p}.vmark)" \
            in sql, sql
    assert "CY_TYPED_ID" not in sql and "Graph_KG.CY_TYPED(" not in sql


@pytest.mark.parametrize("typed_reads", [False, True])
def test_an_as_of_read_with_marked_rows_reads_a_relationship_leaf_with_its_row_markers(typed_reads, monkeypatch):
    sql = _as_of_sql(SHAPES["rel"], True, monkeypatch, typed_reads)
    assert "Graph_KG.CY_RPROP_AT(" in sql and "IVGASOF1.rdf_edges _m" in sql and "_m.qmarks" in sql, sql
    assert "CY_RPROP_T" not in sql


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_an_as_of_read_without_marks_is_the_off_sql(shape, monkeypatch):
    """A reconstruction with no marker (every 4.8.0 chain) reads as before: no 4.9.0 function is named, so a namespace
    whose functions an earlier release deployed answers it."""
    with_marks_off = _as_of_sql(SHAPES[shape], False, monkeypatch)
    monkeypatch.setattr(translator, "TYPED_READS", False)
    with translator.data_schema("IVGASOF1"):
        off = translator.translate_to_sql(parse_query(SHAPES[shape]), {})
    assert with_marks_off == (off.sql if isinstance(off.sql, str) else "\n".join(off.sql))
    assert "_AT(" not in with_marks_off


def test_marks_outside_an_as_of_read_change_nothing(monkeypatch):
    monkeypatch.setattr(translator, "TYPED_READS", False)
    plain = translator.translate_to_sql(parse_query(SHAPES["return"]), {}).sql
    with translator.as_of_marks(True):
        marked = translator.translate_to_sql(parse_query(SHAPES["return"]), {}).sql
    assert marked == plain
