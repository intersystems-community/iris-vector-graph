"""IRISGraphStore.get_nodes reads a node value as get_node does (spec 266): on a typed namespace through the row's
typed read (CY_TYPED_ID of the row's %ID, typed_kinds.node_value_sql), so a string stored as 'true', '[1]' or the
one-character NUL (marked S over $Char(0)) reads back as that string; on a 4.8.0 namespace through CY_TYPED(val), as
before."""

from __future__ import annotations

from unittest.mock import MagicMock

from iris_vector_graph.stores.iris_sql_store import IRISGraphStore


def _store(typed, prop_rows):
    store = IRISGraphStore.__new__(IRISGraphStore)
    conn = MagicMock()
    cur = conn.cursor.return_value
    executed = []

    def execute(sql, params=None):
        executed.append(sql)
        cur.fetchall.return_value = prop_rows if "rdf_props" in sql else []

    cur.execute.side_effect = execute
    store.conn = conn
    store._schema = "Graph_KG"
    store.__dict__["_typed_on"] = typed  # what typed_writes.cached_typed_on read for the namespace
    return store, executed


def _props_sql(executed):
    (sql,) = [s for s in executed if "rdf_props" in s]
    return sql


def test_a_typed_namespace_reads_the_rows_typed_value():
    rows = [("n1", "t", "\x01Strue"), ("n1", "l", "\x01S[1]"), ("n1", "e", "\x01S\x00"), ("n1", "b", "\x01Jtrue"),
            ("n1", "f", "\x01D0.5"), ("n1", "s", "plain")]
    store, executed = _store(True, rows)
    r = store.get_nodes(["n1"], properties=["t", "l", "e", "b", "f", "s"])
    assert "Graph_KG.CY_TYPED_ID(%ID)" in _props_sql(executed)
    assert "CY_TYPED(val)" not in _props_sql(executed)
    row = dict(zip(r.columns, r.rows[0]))
    assert row == {"id": "n1", "labels": "[]", "t": "true", "l": "[1]", "e": "\x00", "b": True, "f": 0.5, "s": "plain"}


def test_a_480_namespace_reads_as_before():
    store, executed = _store(False, [("n1", "t", "true"), ("n1", "l", "[1]")])
    r = store.get_nodes(["n1"], properties=["t", "l"])
    assert "Graph_KG.CY_TYPED(val)" in _props_sql(executed)
    assert "CY_TYPED_ID" not in _props_sql(executed)
    assert dict(zip(r.columns, r.rows[0])) == {"id": "n1", "labels": "[]", "t": True, "l": [1]}
