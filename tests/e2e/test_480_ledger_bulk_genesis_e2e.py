"""4.7.3: an untouched ledger verifies "equal" over edges `BulkLoader.load_edges` wrote.

NOT RUN when written: it needs a container and a scratch namespace (IVG_NAMESPACE, an IVG470LB* name works), and the
class `Graph.KG.LedgerGenesis` redeployed first (the fix is ObjectScript).

`load_edges` inserts `%NOINDEX %NOCHECK`: the edge row is in the table's data and in none of its indexes. The genesis
read `rdf_edges ORDER BY s, p, o_id, graph_id`, which IRIS answers from the unique key `(s, p, o_id, graph_id, ekey)`,
so it recorded none of them; verify() reads the data and found them. Each case here loads the edges and does NOT
rebuild the indexes before the ledger is enabled (that is the state the defect needs).

IRIS changes and deletes a row through its indexes: an UPDATE or DELETE of a bulk-loaded row whose index entries were
never written touches 0 rows, and `WHERE s LIKE ...` does not see it either. So the helpers read ids and rows with a
data scan (`FROM %IGNOREINDEX *`), the cases that change or delete a row rebuild the indexes first (after the ledger is
enabled, so the genesis still read the unindexed state) and assert the one row they touched, and the cleanup rebuilds,
deletes and then asserts by a data scan that no `v472` edge is left.

The cases reuse the fixtures of test_472_ledger_verify_graph_e2e (the same scratch namespace, `World`, ledger reset
before and after each case, ids starting `v472`).
"""

from __future__ import annotations

import json

import pytest

from iris_vector_graph.bulk_loader import BulkLoader
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

G = "g480"

BULK = [
    ("v472b1", "R480", "v472b2", {"w": 1.25, "n": 2, "s": "x"}),
    ("v472b2", "R480", "v472b3", {"w": 0.5}),
    ("v472b3", "R480", "v472b1", None),
    ("v472b1", "R480B", "v472b3", {"flag": True, "nest": {"a": [1, 2.5]}}),
]


def _scan(w):
    """Every `v472` edge row, id first, read from the table's data and no index (`%IGNOREINDEX *`: a query that selects
    only indexed columns is answered from the unique key, which the bulk rows are not in)."""
    rows = w.sql(f"SELECT %ID, s, p, o_id, graph_id, qualifiers FROM %IGNOREINDEX * {w.schema}.rdf_edges")
    return [r for r in rows if r[1].startswith("v472")]


def _rebuild(w):
    results = BulkLoader(w.conn, schema=w.schema).rebuild_all_indices()
    assert all(results.values()), results


def _purge_edges(w):
    """Delete every `v472` edge, bulk-loaded or not, and assert by a data scan that none is left."""
    if _scan(w):
        _rebuild(w)  # a DELETE reaches a row through its indexes
    w.sql(f"DELETE FROM {w.schema}.rdf_edges WHERE s LIKE 'v472%'")
    w.conn.commit()
    assert _scan(w) == []


def _change_one_row(w, sql, params):
    """Run an UPDATE or DELETE that must touch exactly one bulk-loaded row. The indexes are rebuilt first (the ledger is
    already enabled, so the genesis read the unindexed state); the row count is the statement's own."""
    _rebuild(w)
    cur = w.conn.cursor()
    try:
        cur.execute(sql, params)
        touched = cur.rowcount
    finally:
        cur.close()
    w.conn.commit()
    assert touched == 1


@pytest.fixture()
def bw(world):  # noqa: F811
    """The 472 world, reset before and after, with the `v472` edges (bulk-loaded rows included) deleted and checked by
    a data scan on both sides of each case."""
    _purge_edges(world)  # before the reset: its guard fails on any row left, and a bulk row is left until this runs
    world.reset()
    try:
        yield world
    finally:
        _purge_edges(world)
        world.reset()


def _bulk_load(w, edges=BULK, graph=None):
    loader = BulkLoader(w.conn, schema=w.schema, graph=graph)
    stats = loader.load_edges(edges, use_noindex=True, skip_existing=False)
    assert stats["edges"] == len(edges) and stats["noindex"] is True
    return stats


def _edge_ids(w):
    """{(s, p, o_id): %ID} of the data's `v472` edges."""
    return {(s, p, o): rid for rid, s, p, o, _g, _q in _scan(w)}


def _edge_rows(w):
    """Every `v472` edge row as the data holds it, without the id."""
    return sorted(tuple("" if v is None else str(v) for v in r[1:]) for r in _scan(w))


def _genesis_creates(w):
    """{(s, p, o): statement id} of the genesis's create_rel records."""
    rows = w.sql(f"SELECT * FROM {w.schema}.ledger_records(1, 1, 1, 5000)")
    out = {}
    for r in rows:
        if r[2] == "create_rel" and r[3] == "rel":
            t = json.loads(r[8])
            if t["s"].startswith("v472"):
                out[(t["s"], t["p"], t["o"])] = r[4]
    return out


def test_1_bulk_loaded_edges_are_in_the_genesis_and_verify_is_equal(bw):
    w = bw
    _bulk_load(w)
    before = _edge_rows(w)
    assert len(before) == len(BULK)  # the data holds them

    w.engine.ledger.enable()

    assert sorted(_genesis_creates(w)) == sorted((s, p, o) for s, p, o, _ in BULK)
    report = w.verify()
    assert (report.result, report.differences) == ("equal", [])
    assert _edge_rows(w) == before  # enable and verify wrote no table row


def test_2_a_qualifier_changed_outside_the_ledger_is_a_difference_naming_that_edge(bw):
    w = bw
    _bulk_load(w)
    w.engine.ledger.enable()
    assert w.verify().result == "equal"

    rid = _edge_ids(w)[("v472b2", "R480", "v472b3")]
    _change_one_row(w, f"UPDATE {w.schema}.rdf_edges SET qualifiers = ? WHERE %ID = ?", ['{"w": 0.75}', rid])
    assert [r[5] for r in _scan(w) if r[0] == rid] == ['{"w": 0.75}']

    report = w.verify()
    stmt = _genesis_creates(w)[("v472b2", "R480", "v472b3")]
    assert report.result == "diverges"
    assert [(d.entity_kind, d.entity_id, d.attr, d.before, d.after) for d in report.differences] == [
        # spec 266 FR-019: a typed genesis records a float as repr(float), "0.5" (4.8.0's genesis wrote IRIS's ".5";
        # a 4.8.0 chain keeps it and verifies: tests/e2e/test_266_us5_ledger_upgrade_e2e.py)
        ("rel", stmt, "qual:w", "0.5", "0.75")
    ]


def test_3_an_edge_deleted_outside_the_ledger_is_a_difference_naming_that_edge(bw):
    w = bw
    _bulk_load(w)
    w.engine.ledger.enable()
    assert w.verify().result == "equal"

    rid = _edge_ids(w)[("v472b3", "R480", "v472b1")]
    _change_one_row(w, f"DELETE FROM {w.schema}.rdf_edges WHERE %ID = ?", [rid])
    assert ("v472b3", "R480", "v472b1") not in _edge_ids(w) and len(_edge_ids(w)) == len(BULK) - 1

    report = w.verify()
    assert report.result == "diverges"
    assert len(report.differences) == 1
    d = report.differences[0]
    assert (d.entity_kind, d.attr) == ("rel", "")
    assert {k: d.rel_info[k] for k in ("s", "p", "o")} == {"s": "v472b3", "p": "R480", "o": "v472b1"}


def test_4_an_edge_bulk_loaded_after_enable_is_a_difference_adoption_records_it(bw):
    w = bw
    _bulk_load(w, BULK[:2])
    w.engine.ledger.enable()
    assert w.verify().result == "equal"

    _bulk_load(w, [BULK[2]])
    report = w.verify()
    assert report.result == "diverges"
    assert [(d.entity_kind, d.attr, d.rel_info["s"], d.rel_info["o"]) for d in report.differences] == [
        ("rel", "", "v472b3", "v472b1")
    ]
    w.verify(adopt=True)
    assert w.verify().result == "equal"


def test_5_a_graph_with_bulk_loaded_and_cypher_written_edges_verifies_equal(bw):
    w = bw
    for n in ("v472m1", "v472m2", "v472m3"):
        w.engine.create_node(n)
    w.engine.create_edge("v472m1", "R480M", "v472m2", qualifiers={"w": 0.5, "n": 1})
    w.engine.execute_cypher(
        "MATCH (a {id: $a}), (b {id: $b}) CREATE (a)-[:R480M {w: 0.25}]->(b)",
        {"a": "v472m2", "b": "v472m3"},
        raise_on_error=True,
    )
    _bulk_load(w, [("v472m3", "R480M", "v472m1", {"w": 2.5}), ("v472m1", "R480N", "v472m3", None)])
    expected = {
        ("v472m1", "R480M", "v472m2"),
        ("v472m2", "R480M", "v472m3"),
        ("v472m3", "R480M", "v472m1"),
        ("v472m1", "R480N", "v472m3"),
    }
    assert set(_edge_ids(w)) == expected  # all four are in the data

    w.engine.ledger.enable()

    assert set(_genesis_creates(w)) == expected
    report = w.verify()
    assert (report.result, report.differences) == ("equal", [])

    rid = _edge_ids(w)[("v472m3", "R480M", "v472m1")]  # change a bulk-loaded one; the others stay equal
    _change_one_row(w, f"UPDATE {w.schema}.rdf_edges SET qualifiers = ? WHERE %ID = ?", ['{"w": 3.5}', rid])
    assert [r[5] for r in _scan(w) if r[0] == rid] == ['{"w": 3.5}']
    assert [(d.attr, d.before, d.after) for d in w.verify().differences] == [("qual:w", "2.5", "3.5")]


def test_6_a_named_graphs_bulk_loaded_edges_verify_equal(bw):
    w = bw
    _bulk_load(w, BULK, graph=G)
    w.engine.ledger.enable()
    report = w.verify()
    assert (report.result, report.differences) == ("equal", [])
    rels = [rec for rec in w.records() if rec[1] == "create_rel"]
    assert len(rels) == len(BULK) and all(rec[5] == G for rec in rels)
