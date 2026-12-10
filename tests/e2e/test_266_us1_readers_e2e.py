"""Spec 266 T022 (US1): every node reader of inventory 1c answers a stored value its marker types as the value written.

The values are stored as a 4.9.0 writer leaves them, written here without depending on which writer sets markers
(T024-T027): ``create_node`` stores the bytes, and ``Graph.KG.TypedStore.SetProp`` sets the marker
``typed_kinds.node_marker`` names, so a stored ``'true'``, ``'[1, 2]'``, ``'{"a": 1}'`` and ``"\\u0000"`` carry the
marker "S" and the boolean, list, map and ``''`` carry none. Each reader then reads each value in the default graph and
in a named graph: the SC-001 matrix's readers (tests/e2e/typed266_matrix.py, REST and Bolt included) and GraphQL's
``cypher`` field. The expected answer is openCypher's for the value written (tests/fixtures/typed_values.py), never a
reader's output.

    IVG_NS_IVG470TUS=IVG470U3 pytest tests/e2e/test_266_us1_readers_e2e.py
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict

import pytest

from iris_vector_graph import typed_export, typed_kinds
from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_matrix as mx
from tests.fixtures.typed_values import CASE_BY_ID, ORACLE

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TUS")]

NS = os.environ.get("IVG_NS_IVG470TUS", "")
#: the US1 cases: the strings a marker types, the other kinds they could be mistaken for, and numbers as a guard
CASES = ("str_true", "str_false", "str_list", "str_map", "str_nul", "str_empty", "str_char1", "str_40_list",
         "str_1", "str_True", "bool_true", "bool_false", "list_12", "list_empty", "map_a1", "map_empty", "int_1",
         "float_1_0", "float_0_95")
GRAPHS = (None, "g266")


def _write_marked(ctx: mx.Ctx, graph, nid: str, value: Any) -> None:
    """The bytes create_node stores, and the marker a 4.9.0 writer sets beside them."""
    if not ctx.engine.create_node(nid, labels=[mx.LABEL], properties={"p": value}, graph=graph):
        raise RuntimeError(f"create_node({nid!r}) answered False")
    marker = typed_kinds.node_marker(typed_kinds._kind_of(value), value)
    if marker:
        ctx.engine._iris_obj().classMethodValue("Graph.KG.TypedStore", "SetProp", graph or "", nid, "p", marker)


WRITER = mx.Writer("US1M", "node", "create_node bytes + TypedStore.SetProp marker", _write_marked, GRAPHS, CASES)


def _graphql_reader(world: mx.World, writer: mx.Writer, graph, ids) -> Dict[str, Any]:
    """GraphQL's ``cypher`` field, ``RETURN n.p``: the rows as JSON (gql/resolvers.py serialize_value)."""
    from fastapi.testclient import TestClient

    from iris_vector_graph.gql import create_app

    client = world.__dict__.setdefault("_gql", TestClient(create_app(world.sql_engine)))
    use = f"USE GRAPH '{graph}' " if graph else ""
    query = "query($q: String!, $p: JSON) { cypher(query: $q, parameters: $p) { columns rows } }"
    out: Dict[str, Any] = {}
    for i in ids:
        resp = client.post("/graphql", json={"query": query, "variables": {
            "q": use + f"MATCH (n) WHERE n.node_id IN $ids RETURN n.node_id, n.{writer.key}", "p": {"ids": [i]}}})
        data = resp.json()
        if resp.status_code != 200 or data.get("errors"):
            out[i] = mx.ReadFailed(json.dumps(data.get("errors") or resp.text)[:300])
            continue
        rows = data["data"]["cypher"]["rows"]
        out[i] = rows[0][1] if len(rows) == 1 else mx.EntityMissing(f"{len(rows)} rows")
    return out


def _cypher_api_reader(world, writer, graph, ids):
    """REST as inventory 1c names it: cypher_api's POST /api/cypher, which answers `execute_cypher`'s rows, on this
    run's engine. (api.main's router runs the translated SQL itself and answers the raw rows, marks and all, on any
    namespace: outside spec 266, in the findings.)"""
    from fastapi.testclient import TestClient

    from iris_vector_graph import cypher_api

    client = TestClient(cypher_api.app)
    with cypher_api._engine_lock:
        before, cypher_api._engine_cache = cypher_api._engine_cache, world.sql_engine
    world.rest = lambda: client
    try:
        return mx._rest("node")(world, writer, graph, ids)
    finally:
        del world.rest
        with cypher_api._engine_lock:
            cypher_api._engine_cache = before


READERS = list(mx.READERS["node"]) + [
    mx.Reader("graphql", "node", "GraphQL cypher, RETURN n.p", _graphql_reader),
    mx.Reader("cypher_api", "node", "REST POST /api/cypher (cypher_api), RETURN n.p", _cypher_api_reader),
]


def _connect():
    import iris

    from iris_vector_graph import IRISGraphEngine

    conn = iris.connect("localhost", ns262.PORT, NS, "_SYSTEM", "SYS")
    return (conn, IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_route_ms=0),
            IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_cypher=False))


@pytest.fixture(scope="module")
def world():
    import tests.e2e.test_266_matrix_e2e as matrix_e2e
    from tests.e2e.test_266_matrix_e2e import _bolt_driver_factory

    matrix_e2e.NS = NS  # the Bolt server's engines open the namespace that module names; this run's is IVG_NS_IVG470TUS
    conn, engine, sql_engine = _connect()
    assert engine._typed_storage, f"{NS} does not store typed values: run initialize_schema() there"
    w = mx.World(ns=NS, conn=conn, tag=mx.run_id(), engine=engine, sql_engine=sql_engine)
    make_bolt, bolt_state = _bolt_driver_factory()
    w.bolt_factory = make_bolt
    w.connect = _connect
    ctx = mx.Ctx(engine=engine, conn=conn, ns=NS, tag=w.tag)
    for graph in GRAPHS:
        sink = f"{w.tag}{'n' if graph else 'd'}_{WRITER.id}_sink"
        assert engine.create_node(sink, labels=["T266S"], graph=graph)
        for case_id in CASES:
            eid = mx.entity(w.tag, WRITER, graph, case_id)
            _write_marked(ctx, graph, eid, CASE_BY_ID[case_id].value)
            assert engine.create_edge(eid, mx.LINK, sink, graph=graph)
    conn.commit()
    w.__dict__["_answers"] = {}
    yield w
    if w._bolt is not None:
        w._bolt.close()
    if "loop" in bolt_state:
        bolt_state["loop"].call_soon_threadsafe(bolt_state["loop"].stop)
    conn.close()


def _answer(world: mx.World, reader: mx.Reader, graph, case_id: str):
    key = (reader.id, graph)
    answers = world.__dict__["_answers"]
    if key not in answers:
        ids = [mx.entity(world.tag, WRITER, graph, c) for c in CASES]
        try:
            answers[key] = reader.fn(world, WRITER, graph, ids)
        except Exception as ex:  # the reader as a whole fails: every cell reads the failure
            answers[key] = {i: mx.ReadFailed(f"{type(ex).__name__}: {ex}"[:300]) for i in ids}
    return answers[key].get(mx.entity(world.tag, WRITER, graph, case_id), mx.NO_ROW)


#: Cells that fail for a reason outside this task, each a strict xfail naming it (a cell that starts to pass fails).
KNOWN = {
    **{(r, "str_nul"): "IRIS's JSON functions spell SQL's '' ($Char(0)) as \"\\u0000\", so the engine reads \"\\u0000\" "
       "inside a list or map as '' (_decode_empty_json_strings, 4.6.0 R274) and the string NUL there cannot be told "
       "from '' (KNOWN_ISSUES entry, spec 266 T077)" for r in ("collect", "properties", "map_element")},
}


def _cells():
    for reader in READERS:
        for graph in GRAPHS:
            if graph not in reader.graphs:
                continue
            for case_id in CASES:
                why = KNOWN.get((reader.id, case_id))
                marks = [pytest.mark.xfail(strict=True, reason=why)] if why else []
                yield pytest.param(reader, graph, case_id, marks=marks,
                                   id=f"{reader.id}-{case_id}-{'named' if graph else 'default'}")


def _export_form(case_id: str):
    """What export_graph_ndjson writes for the case's value (spec 266 US5, contracts/python-api.md): a value stored
    with a marker as `{"$ivg_type": kind, "value": ...}`, any other as itself (4.8.0's bytes). The marker is the one
    this file's writer sets (`typed_kinds.node_marker`), the value openCypher's (ORACLE), the rule `typed_export`'s."""
    value = CASE_BY_ID[case_id].value
    return typed_export.export_value(ORACLE[case_id].value, typed_kinds.node_marker(typed_kinds._kind_of(value), value))


@pytest.mark.parametrize("reader, graph, case_id", list(_cells()))
def test_a_reader_answers_the_value_written(world, reader, graph, case_id):
    got = _answer(world, reader, graph, case_id)
    wrapped = _export_form(case_id)
    if reader.id == "export_ndjson" and isinstance(wrapped, dict):
        assert (type(got), got) == (dict, wrapped), f"export_ndjson, {graph or 'default'}: {got!r}, not {wrapped!r}"
        return
    mx.judge(got, ORACLE[case_id], reader, f"{reader.id}, {graph or 'default'}")
