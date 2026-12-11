"""Spec 266 T036: what the Python relationship writers send to IRIS, on a fake connection.

The stored leaves are ``typed_kinds.rel_write``'s; the row's marker is set after the write, on the writer's cursor
(``CY_SET_QUAL_T``), only when a leaf needs an override, and an update keeps a kept leaf's override, read through
``CY_RPROP_T``. What IRIS stores is the e2e files' (tests/e2e/test_266_us2_edge_writers_e2e.py); these pin the
statements, so a writer that stops sending the marker fails here without a container.
"""

from __future__ import annotations

import json
import math
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.engine import IRISGraphEngine
from iris_vector_graph.typed_kinds import rel_marked_text, rel_write


@pytest.mark.parametrize("quals, leaves, marks", [
    ({"p": 0.95}, {"p": 0.95}, {}),
    ({"p": "0.95"}, {"p": "0.95"}, {"p": "S"}),
    ({"p": "1"}, {"p": "1"}, {"p": "S"}),
    ({"p": ".95"}, {"p": ".95"}, {}),
    ({"p": "true"}, {"p": "true"}, {"p": "S"}),
    ({"p": "[1, 2]"}, {"p": "[1, 2]"}, {"p": "S"}),
    ({"p": "NAN"}, {"p": "NAN"}, {}),
    ({"p": math.nan}, {"p": "NAN"}, {"p": "F"}),
    ({"p": -math.inf}, {"p": "-INF"}, {"p": "F"}),
    ({"p": None, "q": 1}, {"q": 1}, {}),
    ({"p": [1, 2], "q": {"a": True}}, {"p": [1, 2], "q": {"a": True}}, {}),
    ({"p": (1, 2)}, {"p": (1, 2)}, {}),
])
def test_rel_write(quals, leaves, marks):
    assert rel_write(quals) == (leaves, marks)


@pytest.mark.parametrize("text, mark", [("\x01S0.95", "S"), ("\x01DNAN", "F"), ("0.95", None), ("", None), (None, None)])
def test_rel_marked_text(text, mark):
    assert rel_marked_text(text) == mark


def _engine(select_rows=None, rprop=None, ekeys=None):
    """An engine whose cursor answers `select_rows` for the row lookup, `rprop` for each CY_RPROP_T read and
    `ekeys` ({row id: ekey}) for a row's ekey."""
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.rowcount = 1
    state = {"last": "", "params": None}

    def execute(sql, params=None):
        state["last"], state["params"] = str(sql), params

    def fetchall():
        return list(select_rows or [])

    def fetchone():
        if "CY_RPROP_T" in state["last"]:
            return (rprop,)
        if "INFORMATION_SCHEMA.COLUMNS" in state["last"]:
            return (1,)
        if state["last"].startswith("SELECT ekey"):
            return ((ekeys or {}).get(state["params"][0], 0),)
        return None

    cur.execute.side_effect = execute
    cur.fetchall.side_effect = fetchall
    cur.fetchone.side_effect = fetchone
    eng = IRISGraphEngine(conn, store=MagicMock())
    eng._adjacency_indexed_cached = True
    return eng, cur


def _calls(cur, needle):
    return [c.args for c in cur.execute.call_args_list if needle in str(c.args[0])]


def test_create_edge_marks_an_ambiguous_string_after_its_insert():
    eng, cur = _engine()
    assert eng.create_edge("a", "R", "b", qualifiers={"p": "0.95", "q": 2}, graph="g") is True
    insert = _calls(cur, "INSERT INTO")[-1]
    assert json.loads(insert[1][3]) == {"p": "0.95", "q": 2}
    (marker,) = _calls(cur, "CY_SET_QUAL_T")
    assert marker[1] == ["g", "a", "R", "b", "0", json.dumps({"p": "S"})]
    order = [str(c.args[0]) for c in cur.execute.call_args_list]
    assert order.index(marker[0]) > order.index(insert[0])


def test_create_edge_with_native_leaves_sends_no_marker():
    eng, cur = _engine()
    eng.create_edge("a", "R", "b", qualifiers={"p": 0.95, "q": "abc", "r": [1]})
    assert _calls(cur, "CY_SET_QUAL_T") == []


def test_a_merge_keeps_a_kept_leafs_override_and_marks_the_written_one():
    eng, cur = _engine(select_rows=[(7, json.dumps({"a": "0.95", "b": 1}))], rprop="\x01S0.95")
    cur.rowcount = 0  # the guarded insert found the row
    assert eng.create_edge("x", "R", "y", qualifiers={"b": "true"}, on_exists="merge") is False
    (update,) = _calls(cur, "UPDATE")
    assert json.loads(update[1][0]) == {"a": "0.95", "b": "true"}
    (read,) = _calls(cur, "CY_RPROP_T")
    assert read[1] == ["a", 7]
    (marker,) = _calls(cur, "CY_SET_QUAL_T")
    assert json.loads(marker[1][5]) == {"a": "S", "b": "S"}


def test_a_merge_leaves_an_unmarked_kept_leaf_unmarked():
    """A 4.8.0 row's '0.95' (no marker, so it reads as the float) is not marked by a write of another leaf."""
    eng, cur = _engine(select_rows=[(7, json.dumps({"a": "0.95", "b": 1}))], rprop="0.95")
    cur.rowcount = 0
    eng.create_edge("x", "R", "y", qualifiers={"b": 2}, on_exists="merge")
    assert _calls(cur, "CY_SET_QUAL_T") == []


def test_a_replace_reads_no_old_override():
    eng, cur = _engine(select_rows=[(7, json.dumps({"a": "0.95"}))], rprop="\x01S0.95")
    cur.rowcount = 0
    eng.create_edge("x", "R", "y", qualifiers={"b": 1}, on_exists="replace")
    assert _calls(cur, "CY_RPROP_T") == [] and _calls(cur, "CY_SET_QUAL_T") == []
    assert json.loads(_calls(cur, "UPDATE")[0][1][0]) == {"b": 1}


def test_a_merge_with_none_removes_the_leaf():
    eng, cur = _engine(select_rows=[(7, json.dumps({"a": 1, "b": 2}))])
    cur.rowcount = 0
    eng.create_edge("x", "R", "y", qualifiers={"a": None}, on_exists="merge")
    assert json.loads(_calls(cur, "UPDATE")[0][1][0]) == {"b": 2}


def test_set_edge_weight_stores_the_number_and_keeps_the_other_overrides():
    eng, cur = _engine(select_rows=[(7, json.dumps({"a": "1", "weight": "0.95"}))], rprop="\x01S1", ekeys={7: 3})
    assert eng.set_edge_weight("x", "R", "y", 1) is True
    (update,) = _calls(cur, "UPDATE")
    assert update[1][0] == json.dumps({"a": "1", "weight": 1})
    (marker,) = _calls(cur, "CY_SET_QUAL_T")
    assert marker[1] == ["", "x", "R", "y", "3", json.dumps({"a": "S"})]


def test_set_edge_weight_nan_is_marked_on_every_row():
    eng, cur = _engine(select_rows=[(7, None), (8, None)], ekeys={7: 0, 8: 1})
    eng.set_edge_weight("x", "R", "y", math.nan)
    assert [json.loads(u[1][0]) for u in _calls(cur, "UPDATE")] == [{"weight": "NAN"}] * 2
    assert [(m[1][4], m[1][5]) for m in _calls(cur, "CY_SET_QUAL_T")] == [("0", '{"weight": "F"}'),
                                                                           ("1", '{"weight": "F"}')]


def test_bulk_create_edges_marks_each_inserted_edge():
    eng, cur = _engine()
    eng._ensure_edge_endpoints = lambda *a, **k: None
    eng.sync = lambda *a, **k: None  # the ^KG sync after the batch is not what this pins
    import iris_vector_graph._engine.nodes_edges as ne

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ne, "missing_rows", lambda *a, **k: [])
        eng.bulk_create_edges([{"source_id": "a", "predicate": "R", "target_id": "b", "qualifiers": {"p": "1"}},
                               {"source_id": "c", "predicate": "R", "target_id": "d", "qualifiers": {"p": 1}}])
    assert [m[1][:6] for m in _calls(cur, "CY_SET_QUAL_T")] == [["", "a", "R", "b", "0", '{"p": "S"}']]


def test_bulk_loader_sets_markers_after_the_load():
    """The row markers go through the IVG Schema's Set_Markers procedure, one call for the batch (B4: SQL, not the
    Native API, so a loader holding SQL privileges only loads; test_266_bulk_loader_sql_markers)."""
    from iris_vector_graph import bulk_loader as bl

    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.fetchall.return_value = []
    cur.fetchone.return_value = (0,)
    loader = bl.BulkLoader(conn)
    loader._executemany_batched = lambda c, sql, params, label="", **k: len(params)
    loader._register_endpoints = lambda c, e: 0
    loader._may_skip_triggers = lambda c: False
    loader.load_edges([("a", "R", "b", {"p": "0.95"}), ("c", "R", "d", {"p": math.inf}), ("e", "R", "f", {"p": 2})])
    calls = [c.args[1] for c in cur.execute.call_args_list if ".Set_Markers(" in c.args[0]]
    assert [(c[0], c[1], json.loads(c[2]) if c[2] else c[2]) for c in calls] == [
        ("edges", "", [["a", "R", "b", 0, {"p": "S"}], ["c", "R", "d", 0, {"p": "F"}]]),
        ("edges", "", "")]  # the last call drops the load's row-id floor


def test_bulk_loader_refuses_nan_inside_a_list_before_writing():
    from iris_vector_graph import bulk_loader as bl

    conn = MagicMock()
    loader = bl.BulkLoader(conn)
    with pytest.raises(ValueError, match="inside a list or map"):
        loader.load_edges([("a", "R", "b", {"p": [math.nan]})])
    assert conn.cursor.return_value.execute.call_args_list == []
