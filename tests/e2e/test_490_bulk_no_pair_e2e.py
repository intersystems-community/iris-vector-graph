"""4.9.0 item 11, the bulk route: ``BulkLoader.load_edges`` makes no second row for a triple its graph holds.

Outside multigraph mode a triple has one row. ``load_edges(..., skip_existing=False)`` skipped the read of the graph's
triples, and with ``use_noindex=True`` its ``INSERT %NOINDEX %NOCHECK`` wrote a second row: at ekey 0 beside a held
ekey-0 row (one unique key for two rows, tests/e2e/test_490_one_ekey_pair_reads_e2e.py), or at ekey 0 beside a row
an earlier release let in at ekey 1. Every path reads the held triples now (from the data map, so rows an earlier
``%NOINDEX`` load wrote are seen before the indexes are rebuilt), and skips and counts a held triple, as it does a
duplicate inside the call: ``stats["skipped"]``.

The rows are read from the data map (``%IGNOREINDEX *``), the default and a named graph, both insert hints. The last
case puts a ceiling on what the read costs: a load into a graph that holds four times as many edges costs at most
``PER_HELD_S`` a held edge more than the same load into an empty graph, and runs at ``FLOOR`` edges a second or more.

Needs the scratch namespace named by ``IVG_NAMESPACE`` (IVG470*), with this checkout's classes deployed.
"""

from __future__ import annotations

import json
import time

import pytest

from iris_vector_graph.bulk_loader import BulkLoader
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472bk_"  # the world's reset removes ids that start v472
A, B = P + "alice", P + "bob"
REL = "KNOWS"
G = "g472bk"
GRAPHS = pytest.mark.parametrize("graph", ["", G], ids=["default", "named"])
HINTS = pytest.mark.parametrize("use_noindex", [True, False], ids=["noindex-nocheck", "plain-insert"])


@pytest.fixture()
def bw(world):  # noqa: F811  (the imported fixture)
    world.reset()
    try:
        yield world
    finally:
        # a row in no index is reached only from the data map
        world.sql(f"DELETE %NOINDEX FROM {world.schema}.rdf_edges WHERE %NOINDEX s LIKE ?", [P + "%"])
        world.conn.commit()
        rebuilt = BulkLoader(world.conn, schema=world.schema).rebuild_all_indices()
        assert all(rebuilt.values()), rebuilt
        world.reset()


def _rows(w, graph, src=A):
    rows = w.sql(
        f"SELECT ekey, qualifiers FROM %IGNOREINDEX * {w.schema}.rdf_edges WHERE s = ? AND COALESCE(graph_id, '') = ?",
        [src, graph],
    )
    return sorted((int(e or 0), json.loads(q)["since"] if q else None) for e, q in rows)


def _loader(w, graph):
    return BulkLoader(w.conn, schema=w.schema, graph=graph or None)


def _rebuild(w):
    rebuilt = BulkLoader(w.conn, schema=w.schema).rebuild_all_indices()
    assert all(rebuilt.values()), rebuilt


@GRAPHS
@HINTS
def test_a_second_load_of_a_held_triple_makes_no_second_row_at_one_ekey(bw, graph, use_noindex):
    first = _loader(bw, graph).load_edges([(A, REL, B, {"since": "2020"})], use_noindex=use_noindex)
    assert (first["edges"], first["skipped"]) == (1, 0)
    # no rebuild in between: the first load's row may be in no index yet
    second = _loader(bw, graph).load_edges(
        [(A, REL, B, {"since": "2021"})], use_noindex=use_noindex, skip_existing=False
    )
    assert (second["edges"], second["skipped"]) == (0, 1)
    _rebuild(bw)
    assert _rows(bw, graph) == [(0, "2020")]


@GRAPHS
@HINTS
def test_a_triple_held_at_ekey_1_takes_no_row_at_ekey_0(bw, graph, use_noindex):
    """A row a release before 4.9.0 let in at ekey 1 outside multigraph mode (the INSERT refuses one now, so it is
    written here %NOINDEX %NOCHECK %NOTRIGGER, as such a namespace may hold it): the loader's row at ekey 0 would make a pair."""
    for n in (A, B):
        bw.engine.create_node(n, graph=graph or None)
    bw.sql(
        f"INSERT %NOINDEX %NOCHECK %NOTRIGGER INTO {bw.schema}.rdf_edges (s, p, o_id, qualifiers, graph_id, ekey) "
        "VALUES (?, ?, ?, ?, ?, 1)",
        [A, REL, B, json.dumps({"since": "2019"}), graph],
    )
    bw.conn.commit()
    _rebuild(bw)
    stats = _loader(bw, graph).load_edges([(A, REL, B, {"since": "2021"})], use_noindex=use_noindex, skip_existing=False)
    assert (stats["edges"], stats["skipped"]) == (0, 1)
    _rebuild(bw)
    assert _rows(bw, graph) == [(1, "2019")]


@GRAPHS
@HINTS
def test_two_equal_triples_in_one_call_make_one_row(bw, graph, use_noindex):
    stats = _loader(bw, graph).load_edges(
        [(A, REL, B, {"since": "2020"}), (A, REL, B, {"since": "2021"}), (A, "LIKES", B, {"since": "2022"})],
        use_noindex=use_noindex,
        skip_existing=False,
    )
    assert (stats["edges"], stats["skipped"]) == (2, 1)
    _rebuild(bw)
    rows = bw.sql(
        f"SELECT p, qualifiers FROM %IGNOREINDEX * {bw.schema}.rdf_edges WHERE s = ? AND COALESCE(graph_id, '') = ?",
        [A, graph],
    )
    assert sorted((p, json.loads(q)["since"]) for p, q in rows) == [("KNOWS", "2020"), ("LIKES", "2022")]


@GRAPHS
def test_the_skipped_count_adds_the_held_and_the_repeated(bw, graph):
    loader = _loader(bw, graph)
    loader.load_edges([(A, REL, B, None), (A, "LIKES", B, None)])
    edges = [(A, REL, B, None), (A, REL, B, None), (A, "LIKES", B, None), (A, "OWES", B, None), (A, "OWES", B, None)]
    stats = _loader(bw, graph).load_edges(edges, skip_existing=False)
    # KNOWS and LIKES are held (3 rows of the call), OWES is new once and repeated once
    assert (stats["edges"], stats["skipped"]) == (1, 4)


#: Edges of the timed load, and the graph it goes into the second time holds HELD_TIMES as many.
TIMED = 20_000
HELD_TIMES = 4
#: What a held edge may add to the load, at most, in seconds. The read of the graph's triples grows with the graph, not
#: with the load: 80,000 held edges added 0.15-0.17 s to a 0.17-0.18 s load of 20,000 (about 2 us a held edge;
#: 2026-12-06, ivg-iris-enterprise, a tuned table). A read that probed per loaded row, or held every graph's triples,
#: shows as several times that.
PER_HELD_S = 8e-6
#: Edges a second, filtered, into the larger graph: an order of magnitude under the ~90,000 measured.
FLOOR = 5_000


def _edges(prefix, n, pred):
    k = n // 10 + 11
    return [(f"{prefix}n{i // 10}", pred, f"{prefix}n{(i // 10 + i % 10 + 1) % k}", None) for i in range(n)]


def test_the_read_of_the_held_triples_keeps_a_load_under_its_ceiling(bw):
    gx, gy = G + "x", G + "y"
    pre = P + "t"
    # the same load twice: into an empty graph, and into one holding HELD_TIMES as many edges
    t0 = time.perf_counter()
    empty = _loader(bw, gx).load_edges(_edges(pre, TIMED, "R1"), skip_existing=False)
    first = time.perf_counter() - t0
    # other nodes, so both timed loads register the same new endpoints
    held = _loader(bw, gy).load_edges(_edges(pre + "h", TIMED * HELD_TIMES, "R0"), skip_existing=False)
    assert held["edges"] == TIMED * HELD_TIMES
    _rebuild(bw)
    bw.sql(f"TUNE TABLE {bw.schema}.rdf_edges")
    bw.conn.commit()
    t0 = time.perf_counter()
    into_held = _loader(bw, gy).load_edges(_edges(pre, TIMED, "R1"), skip_existing=False)
    second = time.perf_counter() - t0
    assert (empty["edges"], into_held["edges"], into_held["skipped"]) == (TIMED, TIMED, 0)
    print(f"\ntimed load: {first:.3f} s into an empty graph, {second:.3f} s into {TIMED * HELD_TIMES:,} held edges")
    try:
        per_held = (second - first) / (TIMED * HELD_TIMES)
        assert per_held <= PER_HELD_S, f"{second:.2f} s into {TIMED * HELD_TIMES:,} held edges, {first:.2f} s into none"
        assert TIMED / second >= FLOOR, f"{TIMED / second:,.0f} e/s"
    finally:
        # %NOINDEX leaves the edges' index entries, which the nodes' foreign-key check reads, so the nodes go %NOCHECK
        # too; the fixture's teardown rebuilds every index
        for g in (gx, gy):
            for table in ("rdf_edges", "rdf_props", "nodes"):
                bw.sql(f"DELETE %NOINDEX %NOCHECK FROM {bw.schema}.{table} WHERE %NOINDEX graph_id = ?", [g])
        bw.conn.commit()
