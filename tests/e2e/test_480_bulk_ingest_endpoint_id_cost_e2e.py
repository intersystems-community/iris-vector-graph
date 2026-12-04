"""4.8.0: the id row ``BulkIngestEdgesSQL`` gives each endpoint it creates is cheap, from the first load in a new namespace.

``Graph.KG.EdgeScan.RegisterDefaultNode(..., pWithId=1)`` writes ``rdf_props (graph_id, s, 'id', s)`` for every node the
edge path inserts. Written as ``INSERT ... SELECT ... WHERE NOT EXISTS (SELECT 1 FROM rdf_props ...)``, the optimizer of
a namespace whose ``rdf_props`` statistics were taken near empty read ``idx_props_key`` for the subquery: every node's
``id`` row, for each insert. Measured on ivg-iris-enterprise, 10,000 nodes 500 a transaction: 7.6 ms a row on its
first 10,000, 16 ms on the next; a plain ``INSERT ... VALUES`` 37 us. The load of 10,000 edges ran at 779, 289 and 175
e/s on three runs in a row, each call slower than the last.

With the plain INSERT the calls take the same time from the first to the last. The floor is a separate matter: the
first and second loads here ran at about 6,300 and 8,200 e/s, 12,100 and 16,400 with no id row, and 10,300 and 13,500
with the id row but without the optional iFind index on ``rdf_props.val`` (``idx_props_val_ifind``), whose upkeep is
most of the id row's cost (about 60 of its 75 us an edge on the first load).

The file's own namespace, made anew with this checkout's tables and classes, so the first run is the first load
there; dropped at the end:

    IVG_NS_IVG470THR=IVG470THR1 pytest tests/e2e/test_480_bulk_ingest_endpoint_id_cost_e2e.py
"""

from __future__ import annotations

import json
import os
import time

import pytest

from tests.e2e import ns262, scratch_vars

NS = os.environ.get("IVG_NS_IVG470THR", "")

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470THR")]

EDGES = 10_000
BATCH = 500
FLOOR = 10_000  # edges a second, tests/e2e/test_stress_ingest.py's


@pytest.fixture(scope="module")
def namespace():
    import make_scratch_namespace  # scripts/dev, on the path through ns262

    ns262.recreate(NS)
    make_scratch_namespace.install_ivg(NS)
    conn = ns262.connect(NS)
    try:
        yield conn
    finally:
        conn.close()
        make_scratch_namespace.drop(NS)


@pytest.fixture(scope="module")
def native(namespace):
    import iris

    return iris.createIRIS(namespace)


def _ingest(native, edges, seconds=None) -> int:
    """Edges landed; `seconds` gets each call's wall time."""
    from iris_vector_graph.schema import _call_classmethod_large

    landed = 0
    for i in range(0, len(edges), BATCH):
        chunk = json.dumps(edges[i:i + BATCH])
        t0 = time.perf_counter()
        landed += int(str(_call_classmethod_large(native, "Graph.KG.EdgeScan", "BulkIngestEdgesSQL", chunk, "THR")))
        if seconds is not None:
            seconds.append(time.perf_counter() - t0)
    return landed


def _edges(pfx: str) -> list:
    # 100 sources and 10,000 targets: 10,100 endpoints, about one new node an edge
    return [{"s": f"{pfx}:s{i % 100}", "p": "THR", "o": f"{pfx}:t{i}"} for i in range(EDGES)]


def _one(conn, sql: str, *params):
    cur = conn.cursor()
    cur.execute(sql, list(params))
    # the values are read before close: a DataRow dies with its cursor
    out = [int(v) for v in cur.fetchone()]
    cur.close()
    return out


def _rows(conn, sql: str, *params) -> list:
    cur = conn.cursor()
    cur.execute(sql, list(params))
    rows = [tuple(r) for r in cur.fetchall()]
    cur.close()
    return rows


def _assert_every_endpoint_has_its_id(conn, pfx: str) -> None:
    """Each of the 10,100 endpoints: a node row in the default graph, one id row, its value the node id."""
    like = f"{pfx}:%"
    assert _one(conn, "SELECT COUNT(*) FROM Graph_KG.nodes WHERE graph_id = '' AND node_id LIKE ?", like) == [10_100]
    assert _one(
        conn,
        "SELECT COUNT(*), COUNT(DISTINCT s) FROM Graph_KG.rdf_props WHERE graph_id = '' AND \"key\" = 'id' AND s LIKE ?",
        like,
    ) == [10_100, 10_100]
    assert _one(
        conn,
        "SELECT COUNT(*) FROM Graph_KG.rdf_props WHERE graph_id = '' AND \"key\" = 'id' AND s LIKE ? AND val = s",
        like,
    ) == [10_100]
    assert _one(conn, "SELECT COUNT(*) FROM Graph_KG.rdf_props WHERE s LIKE ? AND \"key\" <> 'id'", like) == [0]
    assert _one(conn, "SELECT COUNT(*) FROM Graph_KG.rdf_edges WHERE graph_id = '' AND s LIKE ?", like) == [EDGES]


def _timed(native, pfx: str) -> tuple:
    edges = _edges(pfx)
    calls: list = []
    t0 = time.perf_counter()
    landed = _ingest(native, edges, calls)
    rate = EDGES / (time.perf_counter() - t0)
    assert landed == EDGES
    return rate, _assert_flat(calls)


def _assert_flat(calls: list) -> None:
    """Each call writes as many rows as the one before it, so it takes about as long. A write whose cost grows with
    the rows already there fails this on any host, the parallel gate's included: it compares the run with itself.
    The NOT EXISTS above, on a new namespace: 155 ms for the second call, 1,144 for the twentieth, the last calls
    4.6 times the first ones."""
    first = sorted(calls[1:5])[1:3]  # the first call also registers the 100 sources
    last = sorted(calls[-4:])[1:3]
    ratio = sum(last) / sum(first)
    assert ratio < 3, f"the last calls took {ratio:.1f}x the first ones ({[round(c * 1000) for c in calls]} ms)"
    return ratio


def _floor(rate: float, ratio: float, run: str) -> None:
    if os.environ.get("IVG_GATE_PARALLEL") == "1":
        # as test_stress_ingest: a wall-clock bound means nothing on a host shared with the other shards' containers
        pytest.skip(f"throughput bound not checked under the parallel gate (IVG_GATE_PARALLEL=1; {run} {rate:.0f} e/s)")
    assert rate > FLOOR, (
        f"{run} BulkIngestEdgesSQL load {rate:.0f} e/s, {BATCH} edges a call (last calls {ratio:.1f}x the first); "
        f"expected > {FLOOR}"
    )


def test_the_first_load_in_a_new_namespace_writes_every_id_and_keeps_the_floor(namespace, native):
    rate, ratio = _timed(native, "thr1")
    _assert_every_endpoint_has_its_id(namespace, "thr1")
    _floor(rate, ratio, "first")


def test_a_second_load_keeps_the_floor(namespace, native):
    rate, ratio = _timed(native, "thr2")
    _assert_every_endpoint_has_its_id(namespace, "thr2")
    _floor(rate, ratio, "second")


def test_an_endpoint_already_there_is_left_as_it_is(namespace, native):
    from iris_vector_graph import IRISGraphEngine

    engine = IRISGraphEngine(namespace, namespace=NS)
    engine.create_node("thr3:full", labels=["Kept"], properties={"name": "kept"})
    cur = namespace.cursor()
    # a node with no property row, and an id row whose node an SQL DELETE removed (rdf_props has no foreign key)
    cur.execute("INSERT INTO Graph_KG.nodes (node_id, graph_id) VALUES ('thr3:bare', '')")
    cur.execute("INSERT INTO Graph_KG.rdf_props (graph_id, s, \"key\", val) VALUES ('', 'thr3:orphan', 'id', 'left')")
    cur.close()
    before = _rows(namespace, "SELECT s, \"key\", val FROM Graph_KG.rdf_props WHERE s = 'thr3:full' ORDER BY \"key\"")
    assert before == [("thr3:full", "id", "thr3:full"), ("thr3:full", "name", "kept")]

    edges = [
        {"s": "thr3:full", "p": "THR", "o": "thr3:new"},
        {"s": "thr3:bare", "p": "THR", "o": "thr3:orphan"},
        {"s": "thr3:new", "p": "THR", "o": "thr3:full"},
    ]
    assert _ingest(native, edges) == 3

    props = _rows(namespace, "SELECT s, \"key\", val FROM Graph_KG.rdf_props WHERE s LIKE 'thr3:%' ORDER BY s, \"key\"")
    assert props == [
        ("thr3:full", "id", "thr3:full"),
        ("thr3:full", "name", "kept"),
        ("thr3:new", "id", "thr3:new"),
        # the id row already there is kept, and the INSERT it refused did not stop the edge
        ("thr3:orphan", "id", "left"),
    ]
    nodes = _rows(namespace, "SELECT node_id FROM Graph_KG.nodes WHERE graph_id = '' AND node_id LIKE 'thr3:%' ORDER BY node_id")
    assert nodes == [("thr3:bare",), ("thr3:full",), ("thr3:new",), ("thr3:orphan",)]
    assert _one(namespace, "SELECT COUNT(*) FROM Graph_KG.rdf_edges WHERE graph_id = '' AND s LIKE 'thr3:%'") == [3]
