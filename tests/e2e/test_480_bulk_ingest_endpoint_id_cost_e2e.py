"""4.8.0: the cost of the id row ``BulkIngestEdgesSQL`` gives each endpoint it creates, from a new namespace's first load.

``Graph.KG.EdgeScan.RegisterDefaultNode(..., pWithId=1)`` writes ``rdf_props (graph_id, s, 'id', s)`` for every node the
edge path inserts. Written as ``INSERT ... SELECT ... WHERE NOT EXISTS (SELECT 1 FROM rdf_props ...)``, the optimizer of
a namespace whose ``rdf_props`` statistics were taken near empty read ``idx_props_key`` for the subquery: every node's
``id`` row, for each insert. Measured on ivg-iris-enterprise, 10,000 nodes 500 a transaction: 7.6 ms a row on its
first 10,000, 16 ms on the next; a plain ``INSERT ... VALUES`` 37 us. The load of 10,000 edges ran at 779, 289 and 175
e/s on three runs in a row, each call slower than the last.

With the plain INSERT a row of the second load costs no more than a row of the first (GROWTH below). The floor is 10,000
e/s again in 4.9.0, for a namespace without the optional iFind index on ``rdf_props.val`` (``idx_props_val_ifind``),
which setup builds only for ``initialize_schema(property_text_index=True)``; a namespace this checkout sets up has none
(checked below). It was 5,000 in 4.8.0, whose setup built the index everywhere and the index files every id row. Measured
here, 500 rows a transaction, first load / second load:

    no id row (4.7.2) ................... 12,100-12,500 / 16,400-16,800 e/s
    id row, without idx_props_val_ifind . 10,300        / 13,500
    id row, with idx_props_val_ifind .... 6,200-7,700   / 8,100-8,400

The iFind upkeep is about 60 of the id row's 75 us an edge on the first load. By rows a transaction, after a first
load, with the iFind index: 250: 9,171 e/s, 500: 8,255, 1,000: 8,026, 2,000: 8,675, 5,000: 9,198, 10,000: 9,246;
without it 13,983, 14,163, 12,584, 14,195, 15,439, 16,119.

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
FLOOR = 10_000  # edges a second without idx_props_val_ifind, tests/e2e/test_stress_ingest.py's (4.9.0; 5,000 in 4.8.0)
#: The second load's cost a row over the first's, the most it may be. Each load writes the same rows (10,000 edges,
#: 10,100 new endpoints), so a write whose cost does not grow with the rows already there costs the same or less the
#: second time: measured 0.77 and 0.78 with the plain INSERT (four runs), 0.74 with no id row, 0.76 without the iFind
#: index. The NOT EXISTS read every id row there: 2.71 and 2.70 (790 then 291 e/s; 779 then 289). 1.5 is about twice
#: the plain INSERT's, for a host busier during the second load than the first, and well under the quadratic's 2.7.
#: It compares the run with itself, so the parallel gate keeps it while it skips the floor.
GROWTH = 1.5
#: Seconds a row of each load, by load
COST: dict = {}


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


def _ingest(native, edges) -> int:
    from iris_vector_graph.schema import _call_classmethod_large

    landed = 0
    for i in range(0, len(edges), BATCH):
        chunk = json.dumps(edges[i:i + BATCH])
        landed += int(str(_call_classmethod_large(native, "Graph.KG.EdgeScan", "BulkIngestEdgesSQL", chunk, "THR")))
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


def _timed(native, pfx: str) -> float:
    edges = _edges(pfx)
    t0 = time.perf_counter()
    landed = _ingest(native, edges)
    seconds = time.perf_counter() - t0
    assert landed == EDGES
    COST[pfx] = seconds / EDGES
    return EDGES / seconds


def _floor(rate: float, run: str) -> None:
    print(f"BulkIngestEdgesSQL {run} load: {rate:.0f} e/s, {BATCH} edges a call")  # shown with -s or -rP
    if os.environ.get("IVG_GATE_PARALLEL") == "1":
        # as test_stress_ingest: a wall-clock bound means nothing on a host shared with the other shards' containers
        pytest.skip(f"throughput bound not checked under the parallel gate (IVG_GATE_PARALLEL=1; {run} {rate:.0f} e/s)")
    assert rate > FLOOR, (
        f"{run} BulkIngestEdgesSQL load {rate:.0f} e/s, {BATCH} edges a call; expected > {FLOOR}"
    )


def _has_property_text_index(conn) -> bool:
    return bool(_rows(
        conn,
        "SELECT INDEX_NAME FROM INFORMATION_SCHEMA.INDEXES WHERE TABLE_SCHEMA = 'Graph_KG' AND TABLE_NAME = 'rdf_props' "
        "AND INDEX_NAME = 'idx_props_val_ifind'",
    ))


def test_the_first_load_in_a_new_namespace_writes_every_id_and_keeps_the_floor(namespace, native):
    # 4.9.0: setup without property_text_index=True builds no iFind index on property values, the floor's premise
    assert not _has_property_text_index(namespace), "a new namespace has idx_props_val_ifind; setup built it unasked"
    rate = _timed(native, "thr1")
    _assert_every_endpoint_has_its_id(namespace, "thr1")
    _floor(rate, "first")


def test_a_row_of_the_second_load_costs_no_more_than_one_of_the_first_and_it_keeps_the_floor(namespace, native):
    assert "thr1" in COST, "the first load did not run: this compares the second load with it"
    rate = _timed(native, "thr2")
    _assert_every_endpoint_has_its_id(namespace, "thr2")
    growth = COST["thr2"] / COST["thr1"]
    assert growth < GROWTH, (
        f"a row of the second load cost {growth:.2f}x one of the first ({COST['thr1'] * 1e6:.0f} us, then "
        f"{COST['thr2'] * 1e6:.0f}); expected < {GROWTH}: the write's cost grows with the rows already there"
    )
    _floor(rate, "second")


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
