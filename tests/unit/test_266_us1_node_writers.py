"""Spec 266 T024/T025 (US1): what the Python node writers bind in a typed namespace, and that elsewhere they bind as
4.8.0 does. The stored bytes and markers themselves are tests/e2e/test_266_us1_node_writers_e2e.py's.

An engine on a MagicMock connection is no IRIS connection, so it writes untyped; the typed branch is pinned by
setting the engine's flag (``_typed_on``) explicitly, never by a fake raising.
"""

from __future__ import annotations

import json
import math
from unittest.mock import MagicMock

import numpy as np
import pytest

from iris_vector_graph import prop_values, typed_kinds
from iris_vector_graph._engine.nodes_edges import _server_loader_node
from iris_vector_graph.engine import IRISGraphEngine
from iris_vector_graph.schema import GraphSchema
from iris_vector_graph.typed_writes import node_mark, val_params, val_sql
from tests.fixtures.typed_values import CASES

#: Strings 4.8.0 reads as another kind, and values whose bytes say their kind
MARKED = {"true": "S", "false": "S", "[1, 2]": "S", '{"a": 1}': "S", "\x00": "S", "\x01N5": "S"}
UNMARKED = {"": "", "x": "", "30": "", "0.95": "", "True": "", "[1, 2": "", True: "", 30: "", 2.5: "", None: "",
            "[]x": ""}


@pytest.mark.parametrize("value, mark", [*MARKED.items(), *UNMARKED.items()], ids=repr)
def test_node_mark(value, mark):
    assert node_mark(value) == mark


@pytest.mark.parametrize("case", [c for c in CASES if c.id.startswith("str_")], ids=lambda c: c.id)
def test_node_mark_is_the_data_model_rule_for_every_string_kind(case):
    assert node_mark(case.value) == (typed_kinds.node_marker("string", case.value) or "")


def test_a_list_or_map_value_carries_no_marker():
    """Stored as its JSON text, which 4.8.0 reads as the list or map it is."""
    assert node_mark([1, 2]) == node_mark({"a": 1}) == ""


def test_val_sql_and_params():
    assert val_sql("RAG", False) == "?" and val_params(False, "g", "s", "k", "true", "true") == ["true"]
    assert val_sql("RAG", True) == "RAG.CY_MARK_PROP_T(?, ?, ?, ?, ?)"
    assert val_params(True, None, "s", "k", "true", "true") == ["", "s", "k", "S", "true"]
    assert val_params(True, "g", "s", "k", True, "true") == ["g", "s", "k", "", "true"]
    assert val_params(True, "g", "s", "k", 30, 30) == ["g", "s", "k", "", 30]


def test_the_typed_bulk_template_is_the_plain_one_with_the_value_marked():
    plain = GraphSchema.get_bulk_insert_sql("rdf_props_with_graph")
    typed = GraphSchema.get_bulk_insert_sql("rdf_props_with_graph_typed")
    assert typed == plain.replace("SELECT ?, ?, ?, ? WHERE", "SELECT ?, ?, ?, Graph_KG.CY_MARK_PROP_T(?, ?, ?, ?, ?) WHERE")
    assert typed.count("?") == 11


def test_the_server_loader_sends_markers_only_in_a_typed_namespace():
    node = {"id": "true", "properties": {"a": "true", "b": True, "c": "x", "d": [1]}}
    assert "markers" not in _server_loader_node(node)
    sent = _server_loader_node(node, typed=True)
    assert sent["markers"] == {"id": "S", "a": "S"}
    assert sent["props"] == {"id": "true", "a": "true", "b": "true", "c": "x", "d": "[1]"}
    assert _server_loader_node({"id": "n"}, typed=True)["markers"] == {}  # sent empty: the class kills stale ones
    json.dumps(sent)


# --------------------------------------------------------------------------- the engine's writers


def _engine(typed):
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value = cursor
    cursor.fetchone.return_value = (4,)
    cursor.fetchall.return_value = []
    cursor.description = []
    cursor.rowcount = 1
    engine = IRISGraphEngine(conn, embedding_dimension=4)
    if typed is not None:
        engine.__dict__["_typed_on"] = typed
    cursor.execute.reset_mock()
    cursor.executemany.reset_mock()
    return engine, cursor


def _props_calls(cursor):
    out = []
    for call in cursor.execute.call_args_list + cursor.executemany.call_args_list:
        sql = " ".join(str(call.args[0]).split()) if call.args else ""
        if "INSERT" in sql and "rdf_props" in sql:
            out.append((sql, call.args[1] if len(call.args) > 1 else None))
    return out


def test_an_engine_on_a_connection_that_is_not_iris_writes_untyped():
    engine, _ = _engine(None)
    assert engine._typed_writes() is False


def test_create_node_marks_each_value_in_a_typed_namespace():
    engine, cursor = _engine(True)
    cursor.executemany.side_effect = lambda sql, rows: setattr(cursor, "rowcount", len(rows))
    assert engine.create_node("n", properties={"a": "true", "b": True}, graph="g")
    (sql, rows), = _props_calls(cursor)
    assert "CY_MARK_PROP_T(?, ?, ?, ?, ?)" in sql
    by_key = {r[2]: r for r in rows}
    assert by_key["a"][:8] == ["g", "n", "a", "g", "n", "a", "S", "true"]
    assert by_key["b"][:8] == ["g", "n", "b", "g", "n", "b", "", "true"]
    assert by_key["id"][3:8] == ["g", "n", "id", "", "n"]


def test_create_node_writes_as_480_in_an_untyped_namespace():
    engine, cursor = _engine(False)
    cursor.executemany.side_effect = lambda sql, rows: setattr(cursor, "rowcount", len(rows))
    assert engine.create_node("n", properties={"a": "true"}, graph="g")
    (sql, rows), = _props_calls(cursor)
    assert "CY_MARK_PROP_T" not in sql
    assert {r[2]: r[3] for r in rows} == {"a": "true", "id": "n"}


def test_store_node_marks_each_value_in_a_typed_namespace():
    engine, cursor = _engine(True)
    engine.store_node("n", properties={"a": "true", "b": 30})
    calls = _props_calls(cursor)
    marked = {p[2]: p for sql, p in calls if "VALUES" in sql}
    assert all("CY_MARK_PROP_T" in sql for sql, _ in calls)
    assert marked["a"] == ["", "n", "a", "", "n", "a", "S", "true"]
    assert marked["b"] == ["", "n", "b", "", "n", "b", "", 30]


# --------------------------------------------------------------------------- the server loaders' typed twins (FR-026)


@pytest.mark.parametrize("typed, expected", [(True, ("Graph.KG.TypedNodeWrite", "BulkIngestNodesSQLT")),
                                             (False, ("Graph.KG.EdgeScan", "BulkIngestNodesSQL"))])
def test_bulk_create_nodes_server_path_calls_the_typed_twin_in_a_typed_namespace(monkeypatch, typed, expected):
    from iris_vector_graph import schema as schema_mod
    from iris_vector_graph.capabilities import IRISCapabilities

    from iris_vector_graph._engine import nodes_edges

    engine, _ = _engine(typed)
    engine.capabilities = IRISCapabilities(objectscript_deployed=True)
    engine.__dict__["_typed_on"] = typed  # setting the capabilities clears the flag (engine.capabilities): pin it again
    monkeypatch.setattr(nodes_edges, "_ledger_check", lambda *a: None)  # no ledger on a fake connection
    monkeypatch.setattr(engine, "_iris_obj", lambda: MagicMock())
    monkeypatch.setattr(engine, "_check_nodes_written", lambda *a: None)
    monkeypatch.setattr(engine, "_tune_after_write", lambda *a: None)
    calls = []
    monkeypatch.setattr(schema_mod, "_call_classmethod_large",
                        lambda obj, cls, method, payload, *rest: calls.append((cls, method, json.loads(payload))) or 1)
    assert engine.bulk_create_nodes([{"id": "n", "properties": {"a": "true"}}]) == ["n"]
    (cls, method, payload), = calls
    assert (cls, method) == expected
    assert ("markers" in payload[0]) is typed


@pytest.mark.parametrize("typed, expected", [(True, ("Graph.KG.TypedNodeWrite", "BulkIngestEdgesSQLT")),
                                             (False, ("Graph.KG.EdgeScan", "BulkIngestEdgesSQL"))])
def test_bulk_ingest_edges_server_path_calls_the_typed_twin_in_a_typed_namespace(monkeypatch, typed, expected):
    from iris_vector_graph import schema as schema_mod
    from iris_vector_graph.capabilities import IRISCapabilities

    from iris_vector_graph._engine import nodes_edges

    engine, _ = _engine(typed)
    engine.capabilities = IRISCapabilities(objectscript_deployed=True)
    engine.__dict__["_typed_on"] = typed  # setting the capabilities clears the flag (engine.capabilities): pin it again
    monkeypatch.setattr(nodes_edges, "_ledger_check", lambda *a: None)  # no ledger on a fake connection
    monkeypatch.setattr(engine, "_iris_obj", lambda: MagicMock())
    calls = []
    monkeypatch.setattr(schema_mod, "_call_classmethod_large",
                        lambda obj, cls, method, *rest: calls.append((cls, method)) or 1)
    assert engine.bulk_ingest_edges([("a", "b")], auto_sync=False) == 1
    assert calls == [expected]


@pytest.mark.parametrize("typed", [True, False])
def test_a_fhir_rebuild_kills_the_projected_keys_markers_in_a_typed_namespace(monkeypatch, typed):
    engine, _ = _engine(typed)
    native = MagicMock()
    native.classMethodValue.side_effect = lambda cls, method, *a: '{"status": "ok"}' if cls == "Graph.KG.FHIRGraph" else 0
    monkeypatch.setattr(engine, "_iris_obj", lambda: native)
    assert engine.fhir_graph_rebuild("fhir:NS:X") == {"status": "ok"}
    calls = [c.args[:2] for c in native.classMethodValue.call_args_list]
    assert (("Graph.KG.TypedNodeWrite", "KillProjected") in calls) is typed


@pytest.mark.parametrize("value", [math.inf, -math.inf, math.nan, np.float64("inf"), np.float64("-inf"),
                                   np.float64("nan")], ids=repr)
def test_a_nan_or_infinity_is_marked_as_a_float(value):
    """prop_value stores NaN and the infinities as their text ('nan', 'inf', '-inf'), the text the string 'inf' is
    stored as; the marker F says it is the float, as it does for a float the ledger applies (data-model.md). Unmarked,
    typed comparisons read it as the string and `n.p < 1` missed a stored -inf (SC-002)."""
    assert prop_values.prop_value(value) in ("nan", "inf", "-inf")
    assert node_mark(value) == "F"


def test_a_finite_float_and_the_string_inf_carry_no_float_marker():
    assert node_mark(2.5) == node_mark(np.float64(2.5)) == node_mark("inf") == node_mark("-inf") == ""
