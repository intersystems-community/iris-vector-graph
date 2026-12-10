"""4.9.0 plan item 11: outside multigraph mode, one triple held by two rdf_edges rows, and a delete of one of them.

Outside multigraph mode a triple has one ^KG leaf and one ^NKG entry, whatever rows hold it. The unique key is
(s, p, o_id, graph_id, ekey), and two routes put a second row for a triple in:

- an SQL INSERT (or UPDATE) that names an ``ekey`` other than 0 in a graph that is not a multigraph;
- ``BulkLoader.load_edges(..., skip_existing=False)`` over a triple already loaded: its ``INSERT %NOINDEX %NOCHECK``
  skips the unique check, so both rows sit at ekey 0.

The write side: rdf_edges' row trigger ekey_outside_multigraph refuses an ekey other than 0 outside multigraph mode, for
an INSERT and an UPDATE, and so does the adjacency functional index (spec 252) where the trigger is not declared; a
multigraph takes it (the cases without the index: tests/e2e/test_490_ekey_trigger_e2e.py). A rebuild of the index over a namespace
that already holds such a row is not refused (the rows are the namespace's, and refusing would leave ^KG empty).

The delete side, for a namespace that already holds such a pair (written here the way the routes above wrote it before
the fix, ``INSERT %NOINDEX %NOCHECK``, and the indexes rebuilt): a delete of one row through the ledger (by statement
id), Cypher ``DELETE r`` or SQL ``DELETE`` leaves the triple in ^KG ("out" and "in", with the surviving row's weight),
in ^NKG and in the traversals, for the default and a named graph, with the adjacency index declared and with it dropped
(declared again after the case). ``engine.delete_edge`` removes both rows and the triple.

A pair at one ekey (``same-ekey``) shares one unique key, and what SQL answers about it depends on the plan: on a
tuned namespace a query through the indexes answered one of the two rows, so Cypher's walk, an SQL ``DELETE ... WHERE
s = ...`` and ``delete_edge`` may see one. Those cases therefore delete by ``%ID``, read the rows from the data map,
skip the Cypher route and walk, and hold ``delete_edge`` only to keeping ^KG in step with the rows it leaves. Their
repair is deleting the extra row by ``%ID`` and rebuilding the indexes (``BulkLoader.rebuild_all_indices()``).

``verify_graph`` reports such a pair as drift of kind ``duplicate`` on ``Graph_KG.rdf_edges``, and not as a missing
adjacency entry; a multigraph's parallel edges are neither. Deleting one of the two rows repairs it.

Needs the scratch namespace named by ``IVG_NAMESPACE`` (IVG470*), with this checkout's classes deployed.
"""

from __future__ import annotations

import json

import pytest

from iris_vector_graph.bulk_loader import BulkLoader
from iris_vector_graph.ledger import Changeset
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472dt_"  # the world's reset removes ids that start v472
A, B = P + "alice", P + "bob"
REL = "KNOWS"
G = "g472dt"
#: since -> weight of the two rows
WEIGHT = {"2020": 2.0, "2021": 3.0}


def _indexed(w):
    return str(w.native.classMethodValue("Graph.KG.Adjacency", "Indexed")) == "1"


def _restore_adjacency_index(w):
    from iris_vector_graph.schema import GraphSchema
    from iris_vector_graph.schema_name import SchemaCursor

    cur = SchemaCursor(w.conn.cursor(), w.schema)  # its setup SQL names the world's IVG Schema (RAG in the gate)
    try:
        GraphSchema.ensure_adjacency_index(cur)
    finally:
        cur.close()
    w.conn.commit()
    assert _indexed(w), "the adjacency index was not declared again"
    w.engine._adjacency_indexed_cached = None


@pytest.fixture()
def dw(world):  # noqa: F811  (the imported fixture)
    world.reset()
    assert _indexed(world), "the namespace must start with the adjacency index declared"
    for g in ("", G):
        assert not world.engine.is_multigraph(g or None), f"graph {g!r} must not be a multigraph"
    try:
        yield world
    finally:
        try:
            for g in ("", G):
                world.engine._graph_mode_forget(g or None)
                if world.engine.is_multigraph(g or None):
                    world.sql(f"DELETE FROM {world.schema}.rdf_edges WHERE s = ?", [A])
                    world.conn.commit()
                    world.engine.set_multigraph(g or None, False)
            world.reset()
        finally:
            if not _indexed(world):
                _restore_adjacency_index(world)


def _gkey(w, graph):
    return w.native.classMethodValue("Graph.KG.GraphKey", "ForIndex", graph)


def _nodes(w, graph):
    for n in (A, B):
        w.engine.create_node(n, graph=graph or None)


def _quals(since):
    return json.dumps({"since": since, "weight": str(WEIGHT[since])})


def _rows(w):
    rows = w.sql(f"SELECT ekey, qualifiers FROM %IGNOREINDEX * {w.schema}.rdf_edges WHERE s = ?", [A])
    return sorted((int(e or 0), json.loads(q)["since"]) for e, q in rows)


def _insert(w, graph, since, ekey=0, hint=""):
    w.sql(
        f"INSERT{hint} INTO {w.schema}.rdf_edges (s, p, o_id, qualifiers, graph_id, ekey) VALUES (?, ?, ?, ?, ?, ?)",
        [A, REL, B, _quals(since), graph, ekey],
    )
    w.conn.commit()


def _rebuild_indexes(w):
    """What the bulk loader's caller runs after a %NOINDEX load: every index of the four tables, the adjacency
    index's %BuildIndices among them (PurgeIndex, then InsertIndex for every row)."""
    rebuilt = BulkLoader(w.conn, schema=w.schema).rebuild_all_indices()
    assert all(rebuilt.values()), rebuilt


#: How a pair got into a namespace before the fix: the second row by the write the route made, %NOINDEX %NOCHECK
#: (the bulk loader's own INSERT), so no index refused it; then the indexes rebuilt, as the loader's caller does.
#: %NOTRIGGER too: rdf_edges' row trigger refuses the ekey-1 row now (tests/e2e/test_490_ekey_trigger_e2e.py).
LEGACY = {"ekey1": [(0, "2020"), (1, "2021")], "same-ekey": [(0, "2020"), (0, "2021")]}


def _put_legacy_pair(w, graph, how):
    _nodes(w, graph)
    _insert(w, graph, "2020")
    _insert(w, graph, "2021", ekey=LEGACY[how][1][0], hint=" %NOINDEX %NOCHECK %NOTRIGGER")
    _rebuild_indexes(w)


def _drop_adjacency_index(w):
    w.sql(f"DROP INDEX {w.schema}.rdf_edges.idx_edges_adj")
    w.conn.commit()
    assert not _indexed(w)
    w.engine._adjacency_indexed_cached = None  # the engine's probe answer, cached from before the drop
    assert w.engine._adjacency_indexed is False


def _setup(w, graph, how, indexed):
    if not indexed:
        _drop_adjacency_index(w)
    _put_legacy_pair(w, graph, how)
    if not indexed:
        # no index wrote ^KG for the rows: the rebuild does
        assert str(w.native.classMethodValue("Graph.KG.TraversalBuild", "BuildKG")) == "1"
    # ^NKG is maintained by the writers only once it is built
    assert str(w.native.classMethodValue("Graph.KG.TraversalBuild", "BuildNKG")) == "1"
    assert _rows(w) == LEGACY[how]
    seen = _seen(w, graph)
    assert seen["kg_out"] is not None and seen["kg_in"] is not None and seen["nkg"], f"before any delete: {seen}"
    if graph == "":
        # Cypher's walk answers one path per row; the ^KG walk reaches bob once
        assert _plan_free({"walk": seen["walk"], "bfs": seen["bfs"]}, how) == _plan_free(
            {"walk": [B, B], "bfs": True}, how
        ), f"before any delete: {seen}"


def _plan_free(seen, how):
    """``seen`` without Cypher's walk for a same-ekey pair, whose rows a plan may answer one of."""
    return {k: v for k, v in seen.items() if not (how == "same-ekey" and k == "walk")}


def _seen(w, graph):
    """Where the triple is: the ^KG out and in leaves (their weights, None when absent), ^NKG's out entry, and for the
    default graph a one-hop Cypher traversal from alice (one row per path) and whether the ^KG walk (khop,
    Graph.KG.Traversal.BFSFastJson) reaches bob."""
    nat = w.native
    k = _gkey(w, graph)

    def leaf(*sub):
        return float(nat.get("^KG", *sub)) if nat.isDefined("^KG", *sub) in (1, 11) else None

    si, oi, pi = nat.get("^NKG", "$NI", A), nat.get("^NKG", "$NI", B), nat.get("^NKG", "$LI", REL)
    nkg = None not in (si, oi, pi) and nat.isDefined("^NKG", -1, int(si), -(int(pi) + 1), int(oi)) in (1, 11)
    out = {"kg_out": leaf("out", k, A, REL, B), "kg_in": leaf("in", k, B, REL, A), "nkg": bool(nkg)}
    if graph == "":
        walk = w.engine.execute_cypher(
            f"MATCH (a {{id: $a}})-[:{REL}*1..1]->(b) RETURN b.id", {"a": A}, raise_on_error=True
        )
        out["walk"] = sorted(r[0] for r in walk.rows)
        out["bfs"] = B in w.engine.khop(A, hops=1)["nodes"]
    return out


def _survivor(graph, since):
    out = {"kg_out": WEIGHT[since], "kg_in": WEIGHT[since], "nkg": True}
    if graph == "":
        out.update(walk=[B], bfs=True)
    return out


GONE = {"kg_out": None, "kg_in": None, "nkg": False}


def _delete_ledger(w, graph, since):
    _ledger_delete(w, _ledger_ids(w)[since])


def _delete_cypher(w, graph, since):
    assert graph == "", "the Cypher route runs on the default graph"
    # spec 266 FR-014: the legacy rows' unmarked JSON "2021" reads as the number 2021, as 4.8.0's RETURN read it, and a
    # filter agrees with RETURN, so the row is matched by the number (openCypher: 2021 <> '2021')
    w.engine.execute_cypher(
        f"MATCH (a {{id: $a}})-[r:{REL}]->(b {{id: $b}}) WHERE r.since = {int(since)} DELETE r",
        {"a": A, "b": B},
        raise_on_error=True,
    )


def _row_id(w, since):
    """The %ID of the row since ``since``, read from the data map."""
    rows = w.sql(f"SELECT %ID, qualifiers FROM %IGNOREINDEX * {w.schema}.rdf_edges WHERE s = ?", [A])
    ids = [i for i, q in rows if json.loads(q)["since"] == since]
    assert len(ids) == 1, rows
    return ids[0]


def _delete_sql(w, graph, since):
    w.sql(f"DELETE FROM {w.schema}.rdf_edges WHERE %ID = ?", [_row_id(w, since)])
    w.conn.commit()


DELETE = {"ledger": _delete_ledger, "cypher": _delete_cypher, "sql": _delete_sql}

#: Cypher reads and writes the default graph; the named graph's cases go through the ledger and SQL. A same-ekey
#: pair's rows are answered by plan, so its cases skip the Cypher route.
CASES = [
    pytest.param(graph, how, indexed, route, id=f"{'named' if graph else 'default'}-{how}-"
                 f"{'indexed' if indexed else 'unindexed'}-{route}")
    for graph in ("", G)
    for how in LEGACY
    for indexed in (True, False)
    for route in DELETE
    if route != "cypher" or (graph == "" and how == "ekey1")
]


def _weightless(seen):
    """The answer with the leaves' weights replaced by whether they are there."""
    return {k: (v is not None) if k in ("kg_out", "kg_in") else v for k, v in seen.items()}


@pytest.mark.parametrize("graph, how, indexed, route", CASES)
def test_deleting_one_of_two_rows_of_a_triple_keeps_the_other_in_kg_nkg_and_traversal(dw, graph, how, indexed, route):
    _setup(dw, graph, how, indexed)
    DELETE[route](dw, graph, "2021")
    assert [s for _, s in _rows(dw)] == ["2020"]
    seen, survivor = _plan_free(_seen(dw, graph), how), _plan_free(_survivor(graph, "2020"), how)
    if indexed or route == "ledger":
        # a writer of ^KG saw the delete: the leaf carries the surviving row's weight, as a rebuild writes it
        assert seen == survivor
    else:
        # without the index an SQL or Cypher delete writes no ^KG at all: the leaf keeps the weight it had
        assert _weightless(seen) == _weightless(survivor)


def _ledger_ids(w):
    """{since: statement id} of the two rows, the ledger enabled over them."""
    w.engine.ledger.enable()
    by = {}
    for r in w.sql(f"SELECT * FROM {w.schema}.ledger_records(1, 1, 1, 100000)"):
        if r[3] == "rel" and r[2] == "set_qual" and r[5] == "since":
            by[r[8]] = r[4]
    assert sorted(by) == ["2020", "2021"], by
    return by


def _ledger_delete(w, stmt_id):
    cs = Changeset(actor="user:ada", actor_type="human")
    cs.delete_relationship(stmt_id=stmt_id)
    w.engine.ledger.commit(cs)


@pytest.mark.parametrize("graph", ["", G], ids=["default", "named"])
@pytest.mark.parametrize(
    "indexed, route",
    [(True, "sql"), (True, "ledger"), (False, "ledger")],
    ids=["indexed-sql", "indexed-ledger", "unindexed-ledger"],
)
def test_deleting_the_other_row_leaves_the_survivors_weight_and_the_last_delete_removes_the_triple(
    dw, graph, indexed, route
):
    _setup(dw, graph, "same-ekey", indexed)
    if route == "ledger":
        by = _ledger_ids(dw)

        def delete(since):
            _ledger_delete(dw, by[since])
    else:

        def delete(since):
            _delete_sql(dw, graph, since)

    delete("2020")
    assert [s for _, s in _rows(dw)] == ["2021"]
    assert _plan_free(_seen(dw, graph), "same-ekey") == _plan_free(_survivor(graph, "2021"), "same-ekey")
    delete("2021")
    assert _rows(dw) == []
    seen = _seen(dw, graph)
    assert {k: seen[k] for k in GONE} == GONE
    if route == "ledger":
        assert dw.engine.ledger.verify().result == "equal"


@pytest.mark.parametrize("graph", ["", G], ids=["default", "named"])
@pytest.mark.parametrize("how", list(LEGACY))
@pytest.mark.parametrize("indexed", [True, False], ids=["indexed", "unindexed"])
def test_the_engine_delete_edge_removes_both_rows_and_the_triple(dw, graph, how, indexed):
    _setup(dw, graph, how, indexed)
    dw.engine.delete_edge(A, REL, B, graph=graph or None)
    seen = _seen(dw, graph)
    if how == "same-ekey" and _rows(dw):
        # The DELETE reached the rows by plan and left one (seen on a tuned namespace). With the index, the
        # callback kept the triple for it; without, delete_edge removed it from ^KG itself, and verify_graph says so.
        assert len(_rows(dw)) == 1
        if indexed:
            assert seen["kg_out"] is not None and seen["kg_in"] is not None and seen["nkg"], seen
        else:
            assert _drift(dw, graph) == (0, [('^KG("in")', "missing", 1), ('^KG("out")', "missing", 1)])
        return
    assert _rows(dw) == []
    assert {k: seen[k] for k in GONE} == GONE
    if graph == "":
        assert (seen["walk"], seen["bfs"]) == ([], False)


# --------------------------------------------------------------------------- #
# verify_graph: a pair is reported, and deleting one row repairs it
# --------------------------------------------------------------------------- #


def _drift(w, graph):
    report = w.engine.verify_graph(graph or None)
    return report["ok"], sorted((d["store"], d["kind"], d["count"]) for d in report["drift"])


@pytest.mark.parametrize("graph", ["", G], ids=["default", "named"])
@pytest.mark.parametrize("how", list(LEGACY))
def test_verify_graph_reports_a_pair_as_a_duplicate_and_a_one_row_delete_repairs_it(dw, graph, how):
    _setup(dw, graph, how, True)
    assert _drift(dw, graph) == (0, [(f"{dw.schema}.rdf_edges", "duplicate", 1)])
    _delete_sql(dw, graph, "2021")
    if how == "same-ekey":
        _rebuild_indexes(dw)  # the unique key's entry named either row
    assert _drift(dw, graph) == (1, [])
    assert _seen(dw, graph) == _survivor(graph, "2020")


@pytest.mark.parametrize("graph", ["", G], ids=["default", "named"])
def test_verify_graph_finds_no_drift_in_a_multigraphs_parallel_edges(dw, graph):
    _nodes(dw, graph)
    dw.engine.set_multigraph(graph or None, True)
    _insert(dw, graph, "2020", ekey=0)
    _insert(dw, graph, "2021", ekey=1)
    assert _drift(dw, graph) == (1, [])


# --------------------------------------------------------------------------- #
# the write side: what refuses a second row outside multigraph mode
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("graph", ["", G], ids=["default", "named"])
def test_an_insert_naming_an_ekey_other_than_0_outside_multigraph_mode_is_refused(dw, graph):
    _nodes(dw, graph)
    _insert(dw, graph, "2020")
    with pytest.raises(Exception) as ei:
        _insert(dw, graph, "2021", ekey=1)
    dw.conn.rollback()
    assert "ekey_outside_multigraph" in str(ei.value), ei.value
    assert _rows(dw) == [(0, "2020")]
    assert _seen(dw, graph)["kg_out"] == WEIGHT["2020"]


@pytest.mark.parametrize("graph", ["", G], ids=["default", "named"])
def test_an_update_to_an_ekey_other_than_0_outside_multigraph_mode_is_refused(dw, graph):
    _nodes(dw, graph)
    _insert(dw, graph, "2020")
    with pytest.raises(Exception) as ei:
        dw.sql(f"UPDATE {dw.schema}.rdf_edges SET ekey = 1 WHERE s = ?", [A])
    dw.conn.rollback()
    assert "ekey_outside_multigraph" in str(ei.value), ei.value
    assert _rows(dw) == [(0, "2020")]
    assert _seen(dw, graph)["kg_out"] == WEIGHT["2020"]


@pytest.mark.parametrize("graph", ["", G], ids=["default", "named"])
def test_a_multigraph_takes_an_insert_naming_an_ekey(dw, graph):
    _nodes(dw, graph)
    dw.engine.set_multigraph(graph or None, True)
    _insert(dw, graph, "2020")
    _insert(dw, graph, "2021", ekey=1)
    assert _rows(dw) == [(0, "2020"), (1, "2021")]


def test_a_plain_second_insert_of_the_tuple_is_refused_by_the_unique_key(dw):
    _nodes(dw, "")
    sql = f"INSERT INTO {dw.schema}.rdf_edges (s, p, o_id, qualifiers, graph_id) VALUES (?, ?, ?, ?, '')"
    dw.sql(sql, [A, REL, B, _quals("2020")])
    dw.conn.commit()
    with pytest.raises(Exception) as ei:
        dw.sql(sql, [A, REL, B, _quals("2021")])
    dw.conn.rollback()
    assert "119" in str(ei.value) or "UNIQUE" in str(ei.value).upper(), ei.value
    assert _rows(dw) == [(0, "2020")]


def test_create_edge_twice_leaves_one_row(dw):
    _nodes(dw, "")
    dw.engine.create_edge(A, REL, B, qualifiers={"since": "2020"})
    dw.engine.create_edge(A, REL, B, qualifiers={"since": "2021"})
    assert _rows(dw) == [(0, "2020")]


def test_cypher_create_twice_leaves_one_row(dw):
    _nodes(dw, "")
    for since in ("2020", "2021"):
        dw.engine.execute_cypher(
            f"MATCH (a {{id: $a}}), (b {{id: $b}}) CREATE (a)-[:{REL} {{since: '{since}'}}]->(b)", {"a": A, "b": B}
        )
    assert _rows(dw) == [(0, "2020")]


def test_a_ledger_create_of_a_held_tuple_is_refused(dw):
    _nodes(dw, "")
    dw.engine.ledger.enable()
    cs = Changeset(actor="user:ada", actor_type="human")
    cs.create_relationship(A, REL, B, qualifiers={"since": "2020"})
    dw.engine.ledger.commit(cs)
    cs = Changeset(actor="user:ada", actor_type="human")
    cs.create_relationship(A, REL, B, qualifiers={"since": "2021"})
    with pytest.raises(Exception) as ei:
        dw.engine.ledger.commit(cs)
    assert "relationship_exists" in str(ei.value)
    assert _rows(dw) == [(0, "2020")]
