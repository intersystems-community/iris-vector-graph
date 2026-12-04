"""4.8.0: two things a LlamaIndex property-graph store built on IVG found, read back from a live namespace.

1. ``IRISGraphEngine.close()``: an engine from ``from_connect`` holds the connection it opened and, after its first
   Native API call, a second one (``_native_conn``). ``close()`` ends both server processes; before it there was no
   ``close()``, and the second one stayed until the client process ended.
2. A node an edge write creates implicitly has the ``id`` property ``create_node`` gives every node, in the edge's
   graph, on every structural write path that registers endpoints: ``create_edge``, ``bulk_create_edges``,
   ``store_edge`` and ``bulk_ingest_edges`` (server side and the SQL path). Asserted as the ``rdf_props`` row, a Cypher
   ``{id: ...}`` match, and ``properties(n)``. A temporal edge's endpoints stay bare, so that a purge can retire them.

    IVG_NS_IVG470LXE=IVG470LXE1 pytest tests/e2e/test_480_llx_engine_e2e.py

The namespace is a scratch one with IVG installed for ``Graph_KG`` (scripts/dev/make_scratch_namespace.py).
"""

from __future__ import annotations

import dataclasses
import json
import os
import time
import uuid

import pytest

from tests.e2e import reading_role460 as rr
from tests.e2e import scratch_vars

NS = os.environ.get("IVG_NS_IVG470LXE", "")

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not rr.container_running(), reason=f"{rr.CONTAINER} is not running"),
    scratch_vars.requires("IVG_NS_IVG470LXE"),
]

CREDENTIALS = dict(hostname="localhost", port=rr.PORT, namespace=NS, username="_SYSTEM", password="SYS")


def _connect():
    import iris

    return iris.connect("localhost", rr.PORT, NS, "_SYSTEM", "SYS")


@pytest.fixture
def conn():
    c = _connect()
    yield c
    c.close()


@pytest.fixture
def engine(conn):
    from iris_vector_graph import IRISGraphEngine

    return IRISGraphEngine(conn, embedding_dimension=rr.DIM, namespace=NS)


# ---------------------------------------------------------------------------------------------------- 1. close()


def _real_create_iris():
    """``iris.createIRIS`` as the driver has it. tests/conftest.py's session fixture replaces it with
    ``_safe_createIRIS``, under which ``_iris_obj`` opens no connection of its own; that wrapper keeps the original
    in its closure."""
    import iris

    f = iris.createIRIS
    if getattr(f, "__name__", "") != "_safe_createIRIS":
        return f
    for cell in f.__closure__ or ():
        value = cell.cell_contents
        if callable(value) and getattr(value, "__name__", "") == "createIRIS":
            return value
    raise AssertionError("tests/conftest.py's _safe_createIRIS no longer holds the driver's createIRIS")


def _processes(observer) -> int:
    """Server processes in NS, the observer's own included."""
    cur = observer.cursor()
    cur.execute("SELECT COUNT(*) FROM %SYS.ProcessQuery WHERE NameSpace = ?", [NS])
    n = int(cur.fetchone()[0])
    cur.close()
    return n


def _settles_at(observer, want: int, seconds: float = 15.0) -> int:
    deadline = time.monotonic() + seconds
    n = _processes(observer)
    while n != want and time.monotonic() < deadline:
        time.sleep(0.25)
        n = _processes(observer)
    return n


def test_close_ends_both_server_processes(conn, monkeypatch):
    import iris

    from iris_vector_graph import EngineClosedError, IRISGraphEngine

    monkeypatch.setattr(iris, "createIRIS", _real_create_iris())
    before = _settles_at(conn, _processes(conn), 2.0)
    eng = IRISGraphEngine.from_connect(**CREDENTIALS, embedding_dimension=rr.DIM)
    eng._iris_obj()  # the Native API connection, opened on first use
    assert eng._native_conn is not None
    assert _settles_at(conn, before + 2) == before + 2
    eng.close()
    assert _settles_at(conn, before) == before
    with pytest.raises(EngineClosedError):
        eng.execute_cypher("MATCH (n) RETURN count(n)")
    assert _processes(conn) == before  # the refused call opened nothing


def test_with_closes_on_leaving_and_a_callers_connection_stays_open(conn, monkeypatch):
    import iris

    from iris_vector_graph import IRISGraphEngine

    monkeypatch.setattr(iris, "createIRIS", _real_create_iris())
    before = _processes(conn)
    with IRISGraphEngine.from_connect(**CREDENTIALS, embedding_dimension=rr.DIM) as eng:
        eng._iris_obj()
        assert _settles_at(conn, before + 2) == before + 2
    assert _settles_at(conn, before) == before

    mine = _connect()
    try:
        with IRISGraphEngine(mine, embedding_dimension=rr.DIM, namespace=NS):
            pass
        cur = mine.cursor()
        cur.execute("SELECT 1")
        assert cur.fetchone()[0] == 1  # still open: the caller's
    finally:
        mine.close()


# ------------------------------------------------------------------------------------- 2. implicit endpoints' id


def _id_rows(conn, node: str, graph) -> list:
    cur = conn.cursor()
    cur.execute(
        "SELECT val FROM Graph_KG.rdf_props WHERE COALESCE(graph_id, '') = ? AND s = ? AND \"key\" = 'id'",
        [graph or "", node],
    )
    out = [r[0] for r in cur.fetchall()]
    cur.close()
    return out


def _cypher(engine, query: str, graph, params) -> list:
    prefix = f"USE GRAPH '{graph}' " if graph else ""
    result = engine.execute_cypher(prefix + query, params, raise_on_error=True)
    return [list(r) for r in result["rows"]]


def _props_of(engine, node: str, graph) -> dict:
    [[props]] = _cypher(engine, "MATCH (n {node_id: $x}) RETURN properties(n) AS p", graph, {"x": node})
    return json.loads(props) if isinstance(props, str) else dict(props)


def _assert_has_its_id(conn, engine, node: str, graph) -> None:
    """The row in the graph, and Cypher's answers. A query with no USE GRAPH reads every graph, so for the default
    graph a node of that id in a named graph is a second row; such a node's Cypher answers are read in its named
    graph by the caller."""
    assert _id_rows(conn, node, graph) == [node]
    if graph is None and _id_rows(conn, node, "g480lxe"):
        return  # the default graph's row is checked above; the named graph's answers by its own call
    assert _cypher(engine, "MATCH (n {id: $x}) RETURN n.node_id AS id", graph, {"x": node}) == [[node]]
    assert _props_of(engine, node, graph).get("id") == node


def _u() -> str:
    return f"lxe{uuid.uuid4().hex[:10]}"


GRAPHS = [None, "g480lxe"]


@pytest.mark.parametrize("graph", GRAPHS)
def test_create_edge(conn, engine, graph):
    u = _u()
    assert engine.create_edge(f"{u}a", "R480", f"{u}b", graph=graph) is True
    for node in (f"{u}a", f"{u}b"):
        _assert_has_its_id(conn, engine, node, graph)


@pytest.mark.parametrize("graph", GRAPHS)
def test_bulk_create_edges(conn, engine, graph):
    u = _u()
    edges = [dict(source_id=f"{u}a{i}", predicate="R480", target_id=f"{u}a{i + 1}") for i in range(3)]
    assert engine.bulk_create_edges(edges, graph=graph) == 3
    for i in range(4):
        _assert_has_its_id(conn, engine, f"{u}a{i}", graph)


def test_bulk_create_edges_per_edge_graph_keys(conn, engine):
    u = _u()
    engine.bulk_create_edges(
        [dict(source_id=f"{u}a", predicate="R480", target_id=f"{u}b", graph="g480lxe"),
         dict(source_id=f"{u}a", predicate="R480", target_id=f"{u}b")]
    )
    for graph in GRAPHS:
        for node in (f"{u}a", f"{u}b"):
            _assert_has_its_id(conn, engine, node, graph)


@pytest.mark.parametrize("graph", GRAPHS)
def test_store_edge(conn, engine, graph):
    u = _u()
    engine.store_edge(f"{u}a", "R480", f"{u}b", graph=graph)
    for node in (f"{u}a", f"{u}b"):
        _assert_has_its_id(conn, engine, node, graph)


def test_bulk_ingest_edges_server_side(conn, engine):
    assert engine.capabilities.objectscript_deployed
    u = _u()
    assert engine.bulk_ingest_edges([(f"{u}a", f"{u}b"), (f"{u}b", f"{u}c")], predicate="R480") == 2
    for node in (f"{u}a", f"{u}b", f"{u}c"):
        _assert_has_its_id(conn, engine, node, None)


def test_bulk_ingest_edges_sql_path(conn, engine):
    engine.capabilities = dataclasses.replace(engine.capabilities, objectscript_deployed=False)
    u = _u()
    assert engine.bulk_ingest_edges([(f"{u}a", f"{u}b")], predicate="R480") == 1
    for node in (f"{u}a", f"{u}b"):
        _assert_has_its_id(conn, engine, node, None)


def _assert_bare(conn, node: str, graph) -> None:
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM Graph_KG.nodes WHERE COALESCE(graph_id, '') = ? AND node_id = ?",
                [graph or "", node])
    assert int(cur.fetchone()[0]) == 1
    cur.execute("SELECT COUNT(*) FROM Graph_KG.rdf_props WHERE COALESCE(graph_id, '') = ? AND s = ?",
                [graph or "", node])
    assert int(cur.fetchone()[0]) == 0
    cur.close()


# A temporal edge's endpoints stay bare: purge_raw_before(retire_bare_nodes=True) and erase_bare_nodes retire a node
# with no label and no property once its edges are gone (tests/e2e/test_temporal_bare_nodes_e2e.py), and an id would
# keep it forever.


@pytest.mark.parametrize("graph", GRAPHS)
def test_create_edge_temporal_leaves_its_endpoints_bare(conn, engine, graph):
    u = _u()
    assert engine.create_edge_temporal(f"{u}a", "R480T", f"{u}b", timestamp=1_700_000_000, graph=graph)
    for node in (f"{u}a", f"{u}b"):
        _assert_bare(conn, node, graph)


@pytest.mark.parametrize("graph", GRAPHS)
def test_bulk_create_edges_temporal_leaves_its_endpoints_bare(conn, engine, graph):
    u = _u()
    edges = [dict(s=f"{u}a", p="R480T", o=f"{u}b", ts=1_700_000_000),
             dict(s=f"{u}b", p="R480T", o=f"{u}c", ts=1_700_000_001)]
    assert int(engine.bulk_create_edges_temporal(edges, graph=graph)) == 2
    for node in (f"{u}a", f"{u}b", f"{u}c"):
        _assert_bare(conn, node, graph)


@pytest.mark.parametrize("graph", GRAPHS)
def test_a_temporal_structural_row_leaves_its_endpoints_bare(conn, graph):
    """Spec 246's opt-in mode: the temporal edge owns a structural row it writes through create_edge."""
    from iris_vector_graph import IRISGraphEngine

    eng = IRISGraphEngine(conn, embedding_dimension=rr.DIM, namespace=NS, temporal_structural_rows=True)
    u = _u()
    assert eng.create_edge_temporal(f"{u}a", "R480S", f"{u}b", timestamp=1_700_000_000, graph=graph)
    for node in (f"{u}a", f"{u}b"):
        _assert_bare(conn, node, graph)


@pytest.mark.parametrize("graph", GRAPHS)
def test_an_endpoint_that_exists_keeps_its_properties(conn, engine, graph):
    u = _u()
    assert engine.create_node(f"{u}a", labels=["L480"], properties={"id": "own", "name": "n"}, graph=graph)
    engine.create_edge(f"{u}a", "R480", f"{u}b", graph=graph)
    assert _id_rows(conn, f"{u}a", graph) == ["own"]
    assert _props_of(engine, f"{u}a", graph) == {"id": "own", "name": "n"}
    _assert_has_its_id(conn, engine, f"{u}b", graph)


def test_the_id_is_written_in_the_edges_graph_only(conn, engine):
    u = _u()
    engine.create_edge(f"{u}a", "R480", f"{u}b", graph="g480lxe")
    assert _id_rows(conn, f"{u}a", None) == []
    # no USE GRAPH reads every graph: the one node is the named graph's
    assert _cypher(engine, "MATCH (n {id: $x}) RETURN n.node_id AS id", None, {"x": f"{u}a"}) == [[f"{u}a"]]
    _assert_has_its_id(conn, engine, f"{u}a", "g480lxe")
