"""4.9.0 item 3a: an edge write updates the edge that is there (``on_exists``), and ``bulk_create_edges`` stores
``weight`` and ``qualifiers``, read back from a live namespace.

Found by a LlamaIndex property-graph store built on IVG: ``create_edge`` left an existing edge as it was, and
``bulk_create_edges`` refused ``weight`` and ``qualifiers``, so a relation's properties could not be upserted.

Each case asserts the database after the call: the row's ``qualifiers`` in ``rdf_edges``, the weight the Adjacency
Index keeps in ``^KG("out"/"in")``, and the same values through Cypher's ``r.<key>``. The known answers are written
here by hand from the call's contract: ``merge`` is Cypher's ``SET r += {...}`` and ``replace`` is ``SET r = {...}``.

The cases run in the default graph and in a named one, and in multigraph mode (spec 234), where "the edge that is
there" is the triple's row at edge key 0, the one ``create_edge`` writes: a parallel edge at key 1 keeps its
properties and its own ``^KG`` weight. One case drops the adjacency functional index (spec 252), where ``create_edge``
writes ``^KG`` itself, and declares it again afterwards. A bulk call whose update meets a row another connection has
locked raises, and leaves none of the batch: rows, endpoint nodes and updates.

    IVG_NS_IVG470ADP=IVG470A1 pytest tests/e2e/test_490_edge_update_e2e.py

The namespace is a scratch one with IVG installed for ``Graph_KG`` (scripts/dev/make_scratch_namespace.py).
"""

from __future__ import annotations

import json
import os
import uuid

import pytest

from tests.e2e import reading_role460 as rr
from tests.e2e import scratch_vars

NS = os.environ.get("IVG_NS_IVG470ADP", "")

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not rr.container_running(), reason=f"{rr.CONTAINER} is not running"),
    scratch_vars.requires("IVG_NS_IVG470ADP"),
]

R = "ADP490"
NAMED = "g490adp"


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


@pytest.fixture
def tag(conn):
    """A prefix for this test's node ids; its rows are deleted afterwards, in every graph."""
    t = "adp" + uuid.uuid4().hex[:8]
    yield t
    cur = conn.cursor()
    try:
        for table, col in (("rdf_edges", "s"), ("rdf_props", "s"), ("rdf_labels", "s"), ("nodes", "node_id")):
            cur.execute(f"DELETE FROM Graph_KG.{table} WHERE {col} %STARTSWITH ?", [t])
        conn.commit()
    finally:
        cur.close()


def _sql(conn, sql, params=()):
    cur = conn.cursor()
    try:
        cur.execute(sql, list(params))
        rows = [tuple(r) for r in cur.fetchall()] if sql.lstrip().upper().startswith("SELECT") else []
    finally:
        cur.close()
    conn.commit()
    return rows


def _rows(conn, s, o, graph):
    """``{ekey: qualifiers dict or None}`` of the triple's rows in ``graph``."""
    rows = _sql(
        conn,
        "SELECT ekey, qualifiers FROM Graph_KG.rdf_edges WHERE s = ? AND p = ? AND o_id = ? AND graph_id = ? "
        "ORDER BY ekey",
        [s, R, o, graph or ""],
    )
    return {int(k): (json.loads(q) if q else None) for k, q in rows}


def _kg(conn, *subs):
    """The ``^KG`` node's value as a float, None when it holds none."""
    import iris

    obj = iris.createIRIS(conn)
    if obj.isDefined("^KG", *subs) not in (1, 11):
        return None
    return float(obj.getString("^KG", *subs))


def _key(graph):
    from iris_vector_graph._validate import graph_index_key

    return graph_index_key(graph)


def _weights(conn, s, o, graph):
    """The edge's ``^KG`` weight, out and in."""
    g = _key(graph)
    return _kg(conn, "out", g, s, R, o), _kg(conn, "in", g, o, R, s)


def _cypher_props(engine, s, o, graph):
    q = "MATCH (a {node_id: $s})-[r:" + R + "]->(b {node_id: $o}) RETURN r.since AS since, r.note AS note, r.weight AS w"
    if graph:
        q = f"USE GRAPH '{graph}' " + q
    return engine.execute_cypher(q, {"s": s, "o": o}).rows


@pytest.fixture(params=[None, NAMED], ids=["default-graph", "named-graph"])
def graph(request, tag):
    g = request.param
    return f"{g}{tag}" if g else None


# ------------------------------------------------------------------------------------------------ create_edge


def test_create_edge_default_leaves_the_edge_and_merge_and_replace_update_it(engine, conn, tag, graph):
    a, b = tag + "a", tag + "b"
    assert engine.create_edge(a, R, b, weight=1.0, qualifiers={"since": 2019, "note": "x"}, graph=graph) is True
    # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
    first = {0: {"since": 2019, "note": "x", "weight": 1.0}}
    assert _rows(conn, a, b, graph) == first

    # the default: the edge stays as it is
    assert engine.create_edge(a, R, b, weight=5.0, qualifiers={"since": 2024}, graph=graph) is False
    assert _rows(conn, a, b, graph) == first
    assert _weights(conn, a, b, graph) == (1.0, 1.0)

    # merge: Cypher's SET r += {since: 2024, weight: 2.5}
    assert engine.create_edge(a, R, b, weight=2.5, qualifiers={"since": 2024}, graph=graph, on_exists="merge") is False
    # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
    assert _rows(conn, a, b, graph) == {0: {"since": 2024, "note": "x", "weight": 2.5}}
    assert _weights(conn, a, b, graph) == (2.5, 2.5)
    assert _cypher_props(engine, a, b, graph) == [[2024, "x", 2.5]]

    # replace: Cypher's SET r = {note: 'y'}; with no weight the traversal cost is 1.0
    assert engine.create_edge(a, R, b, qualifiers={"note": "y"}, graph=graph, on_exists="replace") is False
    assert _rows(conn, a, b, graph) == {0: {"note": "y"}}
    assert _weights(conn, a, b, graph) == (1.0, 1.0)
    assert _cypher_props(engine, a, b, graph) == [[None, "y", None]]


def test_the_update_stays_in_its_graph(engine, conn, tag):
    """The same triple in the default graph and in a named one: an update of one leaves the other."""
    a, b, g = tag + "a", tag + "b", NAMED + tag
    engine.create_edge(a, R, b, weight=1.0, qualifiers={"note": "default"})
    engine.create_edge(a, R, b, weight=1.0, qualifiers={"note": "named"}, graph=g)
    engine.create_edge(a, R, b, weight=9.0, graph=g, on_exists="merge")
    # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
    assert _rows(conn, a, b, None) == {0: {"note": "default", "weight": 1.0}}
    # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
    assert _rows(conn, a, b, g) == {0: {"note": "named", "weight": 9.0}}
    assert _weights(conn, a, b, None) == (1.0, 1.0)
    assert _weights(conn, a, b, g) == (9.0, 9.0)


@pytest.fixture
def multigraph(engine, graph, conn, tag):
    """``graph`` in multigraph mode for the test; its rows are deleted before the mode goes off."""
    engine.set_multigraph(graph, True)
    try:
        yield graph
    finally:
        _sql(conn, "DELETE FROM Graph_KG.rdf_edges WHERE s %STARTSWITH ?", [tag])
        engine.set_multigraph(graph, False)


def _parallel(conn, a, b, graph, since, weight):
    """A parallel edge at ekey 1, as a multigraph Cypher CREATE writes it."""
    _sql(
        conn,
        "INSERT INTO Graph_KG.rdf_edges (s, p, o_id, graph_id, ekey, qualifiers) VALUES (?, ?, ?, ?, 1, ?)",
        [a, R, b, graph or "", json.dumps({"since": since, "weight": weight})],
    )


def test_in_a_multigraph_the_update_is_the_edge_at_key_0_and_a_parallel_edge_keeps_its_own(engine, conn, tag, multigraph):
    graph = multigraph
    a, b = tag + "a", tag + "b"
    engine.create_edge(a, R, b, weight=1.0, qualifiers={"since": "2019"}, graph=graph)
    _parallel(conn, a, b, graph, "2021", "3.0")
    g = _key(graph)
    assert _kg(conn, "out", g, a, R, b, 1) == 3.0  # two edges: the triple's ^KG node has one child per ekey

    assert engine.create_edge(a, R, b, weight=7.0, qualifiers={"note": "x"}, graph=graph, on_exists="merge") is False
    # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
    assert _rows(conn, a, b, graph) == {
        0: {"since": "2019", "note": "x", "weight": 7.0},
        1: {"since": "2021", "weight": "3.0"},
    }
    assert _kg(conn, "out", g, a, R, b, 0) == 7.0
    assert _kg(conn, "out", g, a, R, b, 1) == 3.0
    assert _kg(conn, "out", g, a, R, b) == 7.0  # the leaf: the lowest ekey's weight
    assert _kg(conn, "in", g, b, R, a, 1) == 3.0

    engine.create_edge(a, R, b, graph=graph, on_exists="replace")
    assert _rows(conn, a, b, graph) == {0: None, 1: {"since": "2021", "weight": "3.0"}}
    assert _kg(conn, "out", g, a, R, b, 0) == 1.0


def test_in_a_multigraph_with_no_edge_at_key_0_the_call_creates_it(engine, conn, tag, multigraph):
    graph = multigraph
    a, b = tag + "a", tag + "b"
    engine.create_edge(a, R, b, qualifiers={"since": "2019"}, graph=graph)
    _parallel(conn, a, b, graph, "2021", "3.0")
    _sql(conn, "DELETE FROM Graph_KG.rdf_edges WHERE s = ? AND p = ? AND ekey = 0", [a, R])
    assert engine.create_edge(a, R, b, weight=2.0, graph=graph, on_exists="merge") is True
    # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
    assert _rows(conn, a, b, graph) == {0: {"weight": 2.0}, 1: {"since": "2021", "weight": "3.0"}}


def test_without_the_adjacency_index_create_edge_writes_the_new_weight_to_kg(engine, conn, tag):
    """The adjacency functional index dropped for the test: create_edge keeps ^KG by hand, and declares it again."""
    from iris_vector_graph.schema import GraphSchema

    a, b = tag + "a", tag + "b"
    engine.create_edge(a, R, b, weight=1.0)
    _sql(conn, "DROP INDEX Graph_KG.rdf_edges.idx_edges_adj")
    try:
        eng = type(engine)(conn, embedding_dimension=rr.DIM, namespace=NS)  # a fresh engine probes the index again
        assert eng._adjacency_indexed is False
        eng.create_edge(a, R, b, weight=6.0, on_exists="merge")
        # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
        assert _rows(conn, a, b, None) == {0: {"weight": 6.0}}
        assert _weights(conn, a, b, None) == (6.0, 6.0)
    finally:
        cur = conn.cursor()
        try:
            GraphSchema.ensure_adjacency_index(cur)
        finally:
            cur.close()
        conn.commit()
    assert type(engine)(conn, embedding_dimension=rr.DIM, namespace=NS)._adjacency_indexed is True


# ------------------------------------------------------------------------------------------ bulk_create_edges


def test_bulk_stores_the_qualifiers_and_weight_and_merge_updates_the_edges_there(engine, conn, tag, graph):
    a, b, c, d = (tag + x for x in "abcd")
    engine.create_edge(a, R, d, weight=1.0, qualifiers={"since": 2019, "note": "old"}, graph=graph)
    batch = [
        # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
        {"source_id": a, "predicate": R, "target_id": b, "qualifiers": {"since": 2020}, "weight": 2.0},
        {"source_id": a, "predicate": R, "target_id": c, "qualifiers": {"note": "c"}},
        # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
        {"source_id": a, "predicate": R, "target_id": d, "qualifiers": {"since": 2024}, "weight": 4.0},
    ]
    # the default leaves the edge that is there
    assert engine.bulk_create_edges(batch, graph=graph, auto_sync=False) == 3
    # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
    assert _rows(conn, a, b, graph) == {0: {"since": 2020, "weight": 2.0}}
    assert _rows(conn, a, c, graph) == {0: {"note": "c"}}
    # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
    assert _rows(conn, a, d, graph) == {0: {"since": 2019, "note": "old", "weight": 1.0}}
    assert _weights(conn, a, b, graph) == (2.0, 2.0)
    assert _weights(conn, a, c, graph) == (1.0, 1.0)
    assert _cypher_props(engine, a, b, graph) == [[2020, None, 2.0]]

    assert engine.bulk_create_edges(batch, graph=graph, auto_sync=False, on_exists="merge") == 3
    # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
    assert _rows(conn, a, d, graph) == {0: {"since": 2024, "note": "old", "weight": 4.0}}
    assert _weights(conn, a, d, graph) == (4.0, 4.0)

    assert engine.bulk_create_edges(batch[2:], graph=graph, auto_sync=False, on_exists="replace") == 1
    # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
    assert _rows(conn, a, d, graph) == {0: {"since": 2024, "weight": 4.0}}


def test_bulk_each_edges_own_graph_key_wins(engine, conn, tag):
    a, b, g = tag + "a", tag + "b", NAMED + tag
    engine.bulk_create_edges(
        [
            {"source_id": a, "predicate": R, "target_id": b, "qualifiers": {"note": "named"}, "graph": g},
            {"source_id": a, "predicate": R, "target_id": b, "qualifiers": {"note": "default"}},
        ],
        auto_sync=False,
    )
    assert _rows(conn, a, b, g) == {0: {"note": "named"}}
    assert _rows(conn, a, b, None) == {0: {"note": "default"}}


def test_bulk_merge_in_a_multigraph_updates_key_0_only(engine, conn, tag, multigraph):
    graph = multigraph
    a, b = tag + "a", tag + "b"
    engine.create_edge(a, R, b, weight=1.0, graph=graph)
    _parallel(conn, a, b, graph, "2021", "3.0")
    engine.bulk_create_edges(
        # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
        [{"source_id": a, "predicate": R, "target_id": b, "weight": 8.0}], graph=graph, auto_sync=False,
        on_exists="merge",
    )
    # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
    assert _rows(conn, a, b, graph) == {0: {"weight": 8.0}, 1: {"since": "2021", "weight": "3.0"}}
    g = _key(graph)
    assert (_kg(conn, "out", g, a, R, b, 0), _kg(conn, "out", g, a, R, b, 1)) == (8.0, 3.0)


def test_bulk_a_failure_part_way_leaves_nothing_of_the_batch(engine, conn, tag, graph):
    """Another connection holds a lock on the third edge's row: the merge's UPDATE of it fails (lock timeout) after
    the first two edges and their endpoint nodes are written in the call's transaction. All of it is rolled back."""
    import iris

    a, b, c, d = (tag + x for x in "abcd")
    engine.create_edge(a, R, d, weight=1.0, qualifiers={"note": "old"}, graph=graph)
    before = {
        "edges": _sql(conn, "SELECT s, p, o_id, graph_id FROM Graph_KG.rdf_edges WHERE s %STARTSWITH ?", [tag]),
        "nodes": _sql(conn, "SELECT node_id, graph_id FROM Graph_KG.nodes WHERE node_id %STARTSWITH ?", [tag]),
        "kg": _weights(conn, a, d, graph),
    }
    other = iris.connect("localhost", rr.PORT, NS, "_SYSTEM", "SYS")
    hold = other.cursor()
    try:
        hold.execute("START TRANSACTION")
        hold.execute(
            "UPDATE Graph_KG.rdf_edges SET qualifiers = qualifiers WHERE s = ? AND p = ? AND o_id = ? AND graph_id = ?",
            [a, R, d, graph or ""],
        )
        with pytest.raises(Exception) as raised:  # bulk_create_edges re-raises IRIS's own error after its rollback
            engine.bulk_create_edges(
                [
                    # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
                    {"source_id": a, "predicate": R, "target_id": b, "weight": 2.0},
                    {"source_id": c, "predicate": R, "target_id": b, "qualifiers": {"note": "new"}},
                    # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
                    {"source_id": a, "predicate": R, "target_id": d, "weight": 9.0},
                ],
                graph=graph,
                auto_sync=False,
                on_exists="merge",
            )
        assert "lock" in str(raised.value).lower(), raised.value
    finally:
        hold.execute("ROLLBACK")
        hold.close()
        other.close()
    after = {
        "edges": _sql(conn, "SELECT s, p, o_id, graph_id FROM Graph_KG.rdf_edges WHERE s %STARTSWITH ?", [tag]),
        "nodes": _sql(conn, "SELECT node_id, graph_id FROM Graph_KG.nodes WHERE node_id %STARTSWITH ?", [tag]),
        "kg": _weights(conn, a, d, graph),
    }
    assert after == before
    # spec 266 FR-002, FR-004: IVG stores a float weight as a JSON number (4.8.0 wrote its text)
    assert _rows(conn, a, d, graph) == {0: {"note": "old", "weight": 1.0}}
    assert _weights(conn, a, b, graph) == (None, None)
