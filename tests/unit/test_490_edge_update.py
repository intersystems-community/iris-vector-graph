"""4.9.0 item 3a: an edge's properties can be updated by the write that names it, and the bulk writer stores them.

Found by a LlamaIndex property-graph store built on IVG: ``create_edge`` left an edge that was there as it was, so an
upsert of a relation's properties could not be written, and ``bulk_create_edges`` refused ``weight`` and
``qualifiers``. ``on_exists`` says what an edge write does with an edge that is there: ``"skip"`` (the default) leaves
it, ``"merge"`` writes the given properties over its own (Cypher ``SET r += {...}``), ``"replace"`` makes them its
only ones (``SET r = {...}``).

"The edge that is there" is the row ``create_edge`` writes: the triple's row in the call's graph at ekey 0. In a
multigraph (spec 234) the parallel edges at ekey 1, 2, ... are left alone.

These pin the statements on a scripted cursor; tests/e2e/test_490_edge_update_e2e.py reads the rows and ``^KG`` back
from a live namespace on each graph scope and in multigraph mode.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.engine import IRISGraphEngine
from iris_vector_graph.errors import GraphWriteError


class _Cursor:
    """A cursor that answers IVG's transaction calls, the ekey probe and the existing edge's read.

    ``existing`` maps ``(s, p, o, graph_id)`` to the stored qualifiers text of the edge at ekey 0; the guarded INSERT of
    such a triple answers rowcount 0 and of any other 1. ``fail_on`` is a substring of a statement that raises."""

    def __init__(self, existing=None, fail_on=None):
        self.existing = dict(existing or {})
        self.fail_on = fail_on
        self.sent = []
        self._last = []
        self.rowcount = 1

    def execute(self, sql, params=None):
        flat = " ".join(str(sql).split())
        params = list(params or [])
        self.sent.append((flat, params))
        if self.fail_on and self.fail_on in flat:
            raise RuntimeError(f"[SQLCODE: <-104>] refused: {self.fail_on}")
        self._last = []
        self.rowcount = 1
        if "Txn_Begin" in flat:
            self._last = [(1,)]
        elif "Txn_End" in flat or "Txn_Undo" in flat:
            self._last = [(0,)]
        elif "INFORMATION_SCHEMA.COLUMNS" in flat:
            self._last = [(1,)]  # the ekey column is there
        elif flat.startswith("INSERT INTO Graph_KG.rdf_edges"):
            key = (params[0], params[1], params[2], params[4] if "qualifiers" in flat else params[3])
            self.rowcount = 0 if key in self.existing else 1
        elif flat.startswith("SELECT %ID, qualifiers FROM Graph_KG.rdf_edges"):
            key = (params[0], params[1], params[2], params[3])
            self._last = [(7, self.existing[key])] if key in self.existing else []
        elif flat.startswith("UPDATE Graph_KG.rdf_edges") and "%STARTSWITH" in flat:
            self.rowcount = 0

    def executemany(self, sql, rows):
        for r in rows:
            self.execute(sql, r)

    def fetchone(self):
        return self._last[0] if self._last else None

    def fetchall(self):
        return list(self._last)

    def close(self):
        pass


def _engine(cur, indexed=True):
    eng = IRISGraphEngine.__new__(IRISGraphEngine)
    conn = MagicMock()
    conn.cursor.return_value = cur
    conn.autocommit = True
    eng.conn = conn
    eng._schema_prefix = "Graph_KG"
    eng._nodes_has_graph_id = True
    eng._children_have_graph_id = True
    eng._adjacency_indexed_cached = indexed
    eng._nkg_dirty = False
    eng._ensure_edge_endpoints = MagicMock()
    native = MagicMock()
    eng._iris_obj = lambda: native
    return eng, native


def _updates(cur):
    return [(sql, p) for sql, p in cur.sent if sql.startswith("UPDATE Graph_KG.rdf_edges SET qualifiers = ? WHERE %ID")]


def _rolled_back(cur):
    """tests/unit/conftest.py runs a write's own transaction in its plain mode (START TRANSACTION / ROLLBACK)."""
    return any(sql == "ROLLBACK" or "Txn_Undo" in sql for sql, _ in cur.sent)


def _committed(cur):
    return any(sql == "COMMIT" or "Txn_End" in sql for sql, _ in cur.sent)


def _statements(cur):
    """What the call sent besides the ledger's read of whether it is set up (a read, made before any check)."""
    return [(s, p) for s, p in cur.sent if "Graph.KG.Ledger" not in str(p)]


# ------------------------------------------------------------------------------------------------ create_edge


def test_the_default_leaves_an_existing_edge_alone():
    cur = _Cursor(existing={("a", "R", "b", ""): '{"since":"2019"}'})
    eng, _ = _engine(cur)
    assert eng.create_edge("a", "R", "b", weight=5.0, qualifiers={"since": 2024}) is False
    assert _updates(cur) == []


def test_merge_writes_the_given_properties_over_the_edges_own_and_keeps_the_rest():
    cur = _Cursor(existing={("a", "R", "b", ""): '{"since":"2019","note":"x","weight":"1.0"}'})
    eng, _ = _engine(cur)
    assert eng.create_edge("a", "R", "b", weight=2.5, qualifiers={"since": 2024}, on_exists="merge") is False
    [(sql, params)] = _updates(cur)
    assert json.loads(params[0]) == {"since": 2024, "note": "x", "weight": 2.5}
    assert params[1] == 7
    assert _committed(cur) and not _rolled_back(cur)


def test_replace_makes_the_given_properties_the_only_ones():
    cur = _Cursor(existing={("a", "R", "b", ""): '{"since":"2019","note":"x"}'})
    eng, _ = _engine(cur)
    eng.create_edge("a", "R", "b", weight=3, on_exists="replace")
    [(_, params)] = _updates(cur)
    assert json.loads(params[0]) == {"weight": 3}


def test_replace_with_nothing_given_leaves_the_edge_no_properties():
    cur = _Cursor(existing={("a", "R", "b", ""): '{"since":"2019"}'})
    eng, _ = _engine(cur)
    eng.create_edge("a", "R", "b", on_exists="replace")
    [(_, params)] = _updates(cur)
    assert params[0] is None


def test_the_read_of_the_existing_edge_is_scoped_to_the_graph_and_to_ekey_0():
    cur = _Cursor(existing={("a", "R", "b", "proj"): "{}"})
    eng, _ = _engine(cur)
    eng.create_edge("a", "R", "b", qualifiers={"k": "v"}, graph="proj", on_exists="merge")
    [(sql, params)] = [(s, p) for s, p in cur.sent if s.startswith("SELECT %ID, qualifiers")]
    assert "COALESCE(graph_id, '') = ?" in sql and sql.endswith("AND ekey = 0")
    assert params == ["a", "R", "b", "proj"]


def test_a_new_edge_is_created_as_before_whatever_on_exists_says():
    cur = _Cursor()
    eng, _ = _engine(cur)
    assert eng.create_edge("a", "R", "b", weight=2.0, on_exists="merge") is True
    assert _updates(cur) == []
    [insert] = [p for s, p in cur.sent if s.startswith("INSERT INTO Graph_KG.rdf_edges")]
    assert json.loads(insert[3]) == {"weight": 2.0}


def test_a_temporal_edges_marked_row_is_adopted_and_its_marker_goes():
    cur = _Cursor(existing={("a", "R", "b", ""): '{"temporal":true,"weight":0.9}'})
    eng, _ = _engine(cur)
    assert eng.create_edge("a", "R", "b", qualifiers={"k": 1}, on_exists="merge") is True
    [(_, params)] = _updates(cur)
    assert json.loads(params[0]) == {"k": 1}


@pytest.mark.parametrize("bad", ["update", "", None, "MERGE"])
def test_an_unknown_on_exists_is_refused_before_any_sql(bad):
    cur = _Cursor()
    eng, _ = _engine(cur)
    with pytest.raises(ValueError, match="on_exists"):
        eng.create_edge("a", "R", "b", on_exists=bad)
    assert _statements(cur) == []


def test_stored_qualifiers_that_are_not_a_json_object_are_refused_and_rolled_back():
    cur = _Cursor(existing={("a", "R", "b", ""): "[1, 2]"})
    eng, _ = _engine(cur)
    with pytest.raises(GraphWriteError, match="not a JSON object"):
        eng.create_edge("a", "R", "b", qualifiers={"k": 1}, on_exists="merge")
    assert _updates(cur) == []
    assert _rolled_back(cur) and not _committed(cur)


def test_without_the_adjacency_index_the_hand_written_entry_gets_the_new_weight():
    cur = _Cursor(existing={("a", "R", "b", "proj"): '{"weight":"1.0"}'})
    eng, native = _engine(cur, indexed=False)
    eng.create_edge("a", "R", "b", weight=4.0, graph="proj", on_exists="merge")
    calls = [c.args for c in native.classMethodVoid.call_args_list if c.args[1] == "WriteAdjacency"]
    assert calls == [("Graph.KG.EdgeScan", "WriteAdjacency", "a", "R", "b", "4.0", "proj")]


def test_a_failed_hand_written_entry_rolls_the_update_back():
    cur = _Cursor(existing={("a", "R", "b", ""): "{}"})
    eng, native = _engine(cur, indexed=False)
    native.classMethodVoid.side_effect = RuntimeError("<CLASS DOES NOT EXIST>")
    with pytest.raises(GraphWriteError, match="WriteAdjacency"):
        eng.create_edge("a", "R", "b", weight=4.0, on_exists="merge")
    assert _rolled_back(cur) and not _committed(cur)


def test_a_refused_update_raises_and_rolls_back():
    cur = _Cursor(existing={("a", "R", "b", ""): "{}"}, fail_on="UPDATE Graph_KG.rdf_edges SET qualifiers = ? WHERE %ID")
    eng, _ = _engine(cur)
    with pytest.raises(GraphWriteError):
        eng.create_edge("a", "R", "b", weight=4.0, on_exists="replace")
    assert _rolled_back(cur) and not _committed(cur)


# ------------------------------------------------------------------------------------------ bulk_create_edges


def _inserts(cur):
    return [(s, p) for s, p in cur.sent if s.startswith("INSERT INTO Graph_KG.rdf_edges")]


def test_bulk_stores_each_edges_qualifiers_and_weight():
    cur = _Cursor()
    eng, _ = _engine(cur)
    n = eng.bulk_create_edges(
        [
            {"source_id": "a", "predicate": "R", "target_id": "b", "qualifiers": {"since": 2019}, "weight": 2.0},
            {"source_id": "a", "predicate": "R", "target_id": "c", "graph": "proj", "qualifiers": {"k": "v"}},
            {"source_id": "a", "predicate": "R", "target_id": "d"},
        ],
        auto_sync=False,
    )
    assert n == 3
    stored = {(p[0], p[2], p[4]): (json.loads(p[3]) if p[3] else None) for _, p in _inserts(cur)}
    assert stored == {
        ("a", "b", ""): {"since": 2019, "weight": 2.0},
        ("a", "c", "proj"): {"k": "v"},
        ("a", "d", ""): None,
    }
    assert all("ekey = 0" in s for s, _ in _inserts(cur))
    assert _committed(cur) and not _rolled_back(cur)


def test_bulk_default_leaves_existing_edges_alone_and_merge_updates_them():
    existing = {("a", "R", "b", ""): '{"since":"2019","note":"x"}'}
    edges = [{"source_id": "a", "predicate": "R", "target_id": "b", "qualifiers": {"since": 2024}}]

    cur = _Cursor(existing=existing)
    eng, _ = _engine(cur)
    eng.bulk_create_edges(edges, auto_sync=False)
    assert _updates(cur) == []

    cur = _Cursor(existing=existing)
    eng, _ = _engine(cur)
    eng.bulk_create_edges(edges, auto_sync=False, on_exists="merge")
    [(_, params)] = _updates(cur)
    assert json.loads(params[0]) == {"since": 2024, "note": "x"}


def test_bulk_skip_adopts_a_temporal_marked_row_with_the_given_qualifiers():
    cur = _Cursor(existing={("a", "R", "b", ""): '{"temporal":true}'})
    eng, _ = _engine(cur)
    eng.bulk_create_edges(
        [{"source_id": "a", "predicate": "R", "target_id": "b", "qualifiers": {"k": 1}}], auto_sync=False
    )
    [(sql, params)] = [(s, p) for s, p in cur.sent if "%STARTSWITH" in s]
    assert sql.startswith("UPDATE Graph_KG.rdf_edges SET qualifiers = ?")
    assert json.loads(params[0]) == {"k": 1} and params[1:] == ["a", "R", "b", ""]


def test_bulk_a_failure_part_way_rolls_everything_back():
    """The second edge's stored qualifiers are not a JSON object: the merge refuses it after the first edge's row
    went in, and the whole call is rolled back."""
    cur = _Cursor(existing={("a", "R", "c", ""): '"text"'})
    eng, _ = _engine(cur)
    with pytest.raises(ValueError, match="not a JSON object"):
        eng.bulk_create_edges(
            [
                {"source_id": "a", "predicate": "R", "target_id": "b", "qualifiers": {"k": 1}},
                {"source_id": "a", "predicate": "R", "target_id": "c", "qualifiers": {"k": 2}},
            ],
            auto_sync=False,
            on_exists="merge",
        )
    assert len(_inserts(cur)) == 2  # the first edge was written before the refusal
    assert _rolled_back(cur) and not _committed(cur)


@pytest.mark.parametrize(
    "edge, words",
    [
        # spec 266: a NaN weight or leaf is stored as "NAN" with its marker; inside a list JSON cannot spell it
        ({"source_id": "a", "predicate": "R", "target_id": "b", "weight": "heavy"}, "not a number"),
        ({"source_id": "a", "predicate": "R", "target_id": "b", "qualifiers": [1, 2]}, "not a dict"),
        ({"source_id": "a", "predicate": "R", "target_id": "b", "qualifiers": {"w": [float("inf")]}}, "JSON cannot"),
    ],
)
def test_bulk_refuses_properties_it_cannot_store_before_any_sql(edge, words):
    cur = _Cursor()
    eng, _ = _engine(cur)
    ok = {"source_id": "x", "predicate": "R", "target_id": "y"}
    with pytest.raises(ValueError, match=words):
        eng.bulk_create_edges([ok, edge], auto_sync=False)
    assert _statements(cur) == []
    eng._ensure_edge_endpoints.assert_not_called()


def test_bulk_refuses_an_unknown_on_exists_before_any_sql():
    cur = _Cursor()
    eng, _ = _engine(cur)
    with pytest.raises(ValueError, match="on_exists"):
        eng.bulk_create_edges([{"source_id": "a", "predicate": "R", "target_id": "b"}], on_exists="upsert")
    assert _statements(cur) == []


def test_bulk_without_properties_keeps_its_one_statement_path():
    cur = _Cursor()
    cur.executemany = MagicMock()
    eng, _ = _engine(cur)
    eng.bulk_create_edges([{"source_id": "a", "predicate": "R", "target_id": "b"}], auto_sync=False)
    cur.executemany.assert_called()
    assert _inserts(cur) == []
