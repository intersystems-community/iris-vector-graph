"""Spec 266 T017: the typed read path in the translator, behind `translator.TYPED_READS`.

On, `RETURN n.p` and `ORDER BY n.p` read the rdf_props row by its %ID (CY_TYPED_ID, CY_SORT_ID), `properties(n)` reads
through CY_PROPS_MAP_T, and `RETURN r.p` through CY_RPROP_T for every row (spec 266 T038: it marks each leaf, and
CY_REL_PROP, the reader a guard would fall back to, cannot read a JSON number such as 1e300); off, the SQL is 4.8.0's, byte for byte. Filters are not part of T017.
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


def test_rel_return_reads_every_row_typed(monkeypatch):
    sql = _sql(SHAPES["rel"], True, monkeypatch)
    assert tk.rel_guard_sql("e3.qualifiers", "p") not in sql
    assert "Graph_KG.CY_RPROP_T(e3.qualifiers, e3.graph_id, e3.s, e3.p, e3.o_id, e3.ekey, 'p')" in sql
    assert "CY_REL_PROP(" not in sql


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


class _Engine:
    """An engine whose namespace stores typed values (`_typed_storage`), which makes its translations typed, or not."""

    def __init__(self, typed=True):
        self._typed_storage = typed

    def get_table_mapping(self, label):
        return None


TYPED_NS_SHAPES = {**SHAPES, "with": "MATCH (n:L)-[r:R]->(b) WITH n.a AS a, r.p AS p RETURN a, p"}


@pytest.mark.parametrize("marks", [False, True], ids=["unmarked", "marked"])
@pytest.mark.parametrize("shape", sorted(TYPED_NS_SHAPES))
def test_a_typed_namespaces_as_of_read_reads_its_scratch_rows_not_the_live_markers(shape, marks, monkeypatch):
    """A typed namespace's engine translates typed, and its as-of read still reads the scratch rows' own bytes and
    markers: no reader of the live rows by %ID or the live markers (CY_TYPED_ID, CY_SORT_ID, CY_PKIND_T, CY_RPROP_T,
    CY_PROPS_MAP_T) is named, and the SQL is the one an untyped engine's as-of read gets."""
    monkeypatch.setattr(translator, "TYPED_READS", False)
    with translator.data_schema("IVGASOF1"), translator.as_of_marks(marks):
        typed = translator.translate_to_sql(parse_query(TYPED_NS_SHAPES[shape]), {}, engine=_Engine())
        plain = translator.translate_to_sql(parse_query(TYPED_NS_SHAPES[shape]), {}, engine=_Engine(False))
    sql = typed.sql if isinstance(typed.sql, str) else "\n".join(typed.sql)
    for name in ("CY_TYPED_ID", "CY_SORT_ID", "CY_PKIND_T", "CY_RPROP_T", "CY_PROPS_MAP_T"):
        assert name not in sql, (name, sql)
    assert typed.sql == plain.sql


def test_a_typed_namespaces_live_read_is_typed(monkeypatch):
    monkeypatch.setattr(translator, "TYPED_READS", False)
    sql = translator.translate_to_sql(parse_query(SHAPES["return"]), {}, engine=_Engine()).sql
    assert "Graph_KG.CY_TYPED_ID(p2.%ID)" in sql


def test_an_as_of_return_of_a_relationship_leaf_is_an_as_of_marked_column(monkeypatch):
    """The RETURN column of an as-of leaf read through CY_RPROP_AT is listed (SQLQuery.as_of_rel_columns), so the
    result decoding reads its marks; a live read lists none."""
    monkeypatch.setattr(translator, "TYPED_READS", False)
    cypher = "MATCH (a:L)-[r:R]->(b) RETURN a.id AS a, r.p AS p"
    with translator.data_schema("IVGASOF1"), translator.as_of_marks(True):
        marked = translator.translate_to_sql(parse_query(cypher), {})
    with translator.data_schema("IVGASOF1"), translator.as_of_marks(False):
        unmarked = translator.translate_to_sql(parse_query(cypher), {})
    live = translator.translate_to_sql(parse_query(cypher), {})
    assert (marked.as_of_rel_columns, unmarked.as_of_rel_columns, live.as_of_rel_columns) == ([1], [], [])


@pytest.mark.parametrize("raw, want", [
    ("\x01DNAN", "nan"), ("\x01DINF", float("inf")), ("\x01D-INF", float("-inf")), ("\x01D-0.0", -0.0),
    ("\x01S1", "1"), ("\x01S\x01N5", "\x01N5"), ("5", 5), ("2.5", 2.5),
])
def test_an_as_of_marked_relationship_column_reads_each_mark(raw, want):
    """CY_RPROP_AT's answer: a leaf its row's marker types is marked (a float "D", NaN and the infinities as the
    words a relationship stores, "NAN", "INF", "-INF"; a string "S", and so is a string that begins with $Char(1));
    any other leaf is 4.8.0's text, read as 4.8.0 reads it. The decoding is prop_values.decode_typed_text, the one
    every typed column uses."""
    import math

    from iris_vector_graph._engine.query import _finish_sql_result
    from iris_vector_graph.result import IVGResult

    with translator.data_schema("IVGASOF1"), translator.as_of_marks(True):
        sq = translator.translate_to_sql(parse_query("MATCH (a:L)-[r:R]->(b) RETURN r.p AS p"), {})
    (got,) = _finish_sql_result(IVGResult(columns=["p"], rows=[[raw]]), sq).rows[0]
    if want == "nan":
        assert isinstance(got, float) and math.isnan(got)
    else:
        assert (got, type(got)) == (want, type(want))
        if isinstance(want, float):
            assert math.copysign(1, got) == math.copysign(1, want)


def test_a_live_relationship_column_keeps_a_users_char_1_string():
    """Off an as-of read a relationship text column is CY_REL_PROP's leaf text, and a string that begins with
    $Char(1) and D is the user's (tests/unit/test_266_decode.py's rule for N)."""
    from iris_vector_graph._engine.query import _finish_sql_result
    from iris_vector_graph.result import IVGResult

    sq = translator.translate_to_sql(parse_query("MATCH (a:L)-[r:R]->(b) RETURN r.p AS p"), {})
    assert _finish_sql_result(IVGResult(columns=["p"], rows=[["\x01D5"]]), sq).rows[0] == ["\x01D5"]
