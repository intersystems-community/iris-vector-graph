"""4.9.0 plan item 7 (PR #14 claim 1): in multigraph mode, a ledger delete of one of two parallel edges keeps the other
one in the Adjacency Index, in ^NKG and in a traversal.

Two parallel statements (one source, predicate and target; ``ekey`` 0 and 1, told apart by ``since`` and by their
weights 2 and 3) are preloaded by SQL into a graph in multigraph mode, and the ledger is enabled over them: a ledger
``create_rel`` of a tuple that already holds a statement is refused (``relationship_exists``), so the genesis is the one
way the ledger takes both statements on. One is then deleted by its statement id through the ledger.

The survivor is read three ways: a Cypher variable-length traversal (the default graph only; it walks ^KG), the
Adjacency Index ^KG("out"/"in") with the survivor's weight on the leaf and no multigraph children left, and ^NKG. Then
the survivor is deleted too, and all three are empty.

Before the fix, LedgerApply.DeleteRelInternal killed the whole triple from ^KG after the row DELETE, although the row's
functional index (spec 252) had already moved the entry to the surviving edge: the survivor dropped out of traversal and
out of ^NKG with no error. Without the index (dropped for one case, declared again after it) the ledger keeps ^KG
itself, and removes the deleted row's own edge by its ekey.

Needs the scratch namespace named by ``IVG_NAMESPACE`` (IVG470*), with this checkout's classes deployed.
"""

from __future__ import annotations

import json

import pytest

from iris_vector_graph.ledger import Changeset
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472pm_"  # the world's reset removes ids that start v472
A, B = P + "alice", P + "bob"
REL = "KNOWS"
G = "g472pm"
#: ekey -> (since, weight)
ROWS = {0: ("2020", "2"), 1: ("2021", "3")}


def _indexed(w):
    return str(w.native.classMethodValue("Graph.KG.Adjacency", "Indexed")) == "1"


def _drop_adjacency_index(w):
    w.sql(f"DROP INDEX {w.schema}.rdf_edges.idx_edges_adj")
    w.conn.commit()
    assert not _indexed(w)


def _restore_adjacency_index(w):
    from iris_vector_graph.schema import GraphSchema
    from iris_vector_graph.schema_name import SchemaCursor

    # a SchemaCursor names the world's IVG Schema (RAG in the gate's namespace); a plain one asks about Graph_KG, which
    # that namespace lacks, so the index was never declared again
    cur = SchemaCursor(w.conn.cursor(), w.schema)
    try:
        GraphSchema.ensure_adjacency_index(cur)
    finally:
        cur.close()
    w.conn.commit()
    assert _indexed(w), "the adjacency index was not declared again"


@pytest.fixture(
    params=[("", True), (G, True), ("", False)],
    ids=["default-graph", "named-graph", "default-graph-unindexed"],
)
def mw(world, request):  # noqa: F811  (the imported fixture)
    """(world, graph). The unindexed case drops the adjacency functional index (spec 252) for the test, so the ledger
    keeps ^KG itself, and declares it again afterwards."""
    graph, indexed = request.param
    world.reset()
    assert _indexed(world), "the namespace must start with the adjacency index declared"
    if not indexed:
        _drop_adjacency_index(world)
    world.engine.set_multigraph(graph or None, True)
    try:
        yield world, graph
    finally:
        try:
            world.reset()
            world.engine.set_multigraph(graph or None, False)
        finally:
            if not indexed:
                _restore_adjacency_index(world)


def _gkey(w, graph):
    return w.native.classMethodValue("Graph.KG.GraphKey", "ForIndex", graph)


def _preload(w, graph):
    for n in (A, B):
        w.engine.create_node(n, graph=graph or None)
    for ekey, (since, weight) in ROWS.items():
        w.sql(
            f"INSERT INTO {w.schema}.rdf_edges (s, p, o_id, qualifiers, graph_id, ekey) VALUES (?, ?, ?, ?, ?, ?)",
            [A, REL, B, json.dumps({"since": since, "weight": weight}), graph, ekey],
        )
    w.conn.commit()
    if not _indexed(w):
        # no index wrote ^KG for the rows: the rebuild does, with the multigraph layout
        status = str(w.native.classMethodValue("Graph.KG.TraversalBuild", "BuildKG"))
        assert status == "1", status
    # ^NKG is maintained by the writers only once it is built
    status = str(w.native.classMethodValue("Graph.KG.TraversalBuild", "BuildNKG"))
    assert status == "1", status


def _enable(w):
    w.engine.ledger.enable()
    by = {}
    for r in w.sql(f"SELECT * FROM {w.schema}.ledger_records(1, 1, 1, 100000)"):
        # (seq, ordinal, op, kind, entity_id, attr, prior, prior_null, new, new_null, ...)
        if r[3] == "rel" and r[2] == "set_qual" and r[5] == "since":
            by[r[8]] = r[4]
    assert sorted(by) == ["2020", "2021"], by
    return by


def _delete(w, stmt_id):
    cs = Changeset(actor="user:ada", actor_type="human")
    cs.delete_relationship(stmt_id=stmt_id)
    w.engine.ledger.commit(cs)


def _rows(w):
    rows = w.sql(f"SELECT ekey, qualifiers FROM {w.schema}.rdf_edges WHERE s = ?", [A])
    return sorted((int(e), json.loads(q)["since"]) for e, q in rows)


def _kg(w, graph):
    """What the Adjacency Index holds for the triple: (out leaf, in leaf, out subscripts below the leaf)."""
    k = _gkey(w, graph)
    nat = w.native
    out_leaf = nat.get("^KG", "out", k, A, REL, B) if nat.isDefined("^KG", "out", k, A, REL, B) in (1, 11) else None
    in_leaf = nat.get("^KG", "in", k, B, REL, A) if nat.isDefined("^KG", "in", k, B, REL, A) in (1, 11) else None
    children = []
    sub = nat.nextSubscript(False, "^KG", "out", k, A, REL, B, "")
    while sub is not None:
        children.append(str(sub))
        sub = nat.nextSubscript(False, "^KG", "out", k, A, REL, B, sub)
    return (None if out_leaf is None else float(out_leaf), None if in_leaf is None else float(in_leaf), children)


def _nkg(w):
    """(out entry, in entry) of the triple in ^NKG; None for one that is not there."""
    nat = w.native
    si, oi = nat.get("^NKG", "$NI", A), nat.get("^NKG", "$NI", B)
    pi = nat.get("^NKG", "$LI", REL)
    if None in (si, oi, pi):
        return (None, None)
    si, oi, pl = int(si), int(oi), -(int(pi) + 1)
    out = nat.get("^NKG", -1, si, pl, oi) if nat.isDefined("^NKG", -1, si, pl, oi) in (1, 11) else None
    inn = nat.get("^NKG", -2, oi, pl, si) if nat.isDefined("^NKG", -2, oi, pl, si) in (1, 11) else None
    return (out, inn)


def _walk(w):
    """The nodes a one-hop variable-length traversal from alice reaches (the default graph), one row per path: a
    multigraph's parallel edges are paths of their own."""
    res = w.engine.execute_cypher(
        f"MATCH (a {{id: $a}})-[:{REL}*1..1]->(b) RETURN b.id", {"a": A}, raise_on_error=True
    )
    return sorted(r[0] for r in res.rows)


def test_both_parallel_edges_are_in_the_stores_before_any_delete(mw):
    w, graph = mw
    _preload(w, graph)
    _enable(w)
    assert _rows(w) == [(0, "2020"), (1, "2021")]
    # the leaf holds the lowest ekey's weight; one child per edge and the live count
    assert _kg(w, graph) == (2.0, 2.0, ["0", "1", "#"])
    assert _nkg(w) != (None, None)
    if graph == "":
        assert _walk(w) == [B, B], "one path per parallel edge"


@pytest.mark.parametrize("gone, kept", [(1, 0), (0, 1)], ids=["delete-ekey1", "delete-ekey0"])
def test_a_ledger_delete_of_one_parallel_edge_keeps_the_other_in_kg_nkg_and_traversal(mw, gone, kept):
    w, graph = mw
    _preload(w, graph)
    by = _enable(w)
    _delete(w, by[ROWS[gone][0]])

    assert _rows(w) == [(kept, ROWS[kept][0])]
    survivor_weight = float(ROWS[kept][1])
    # back to one edge: a bare leaf with the survivor's weight, as Put writes it
    assert _kg(w, graph) == (survivor_weight, survivor_weight, [])
    out, inn = _nkg(w)
    assert out is not None and inn is not None, "the survivor dropped out of ^NKG"
    if graph == "":
        assert _walk(w) == [B]
    assert w.engine.ledger.verify().result == "equal"

    # the second delete empties all three
    _delete(w, by[ROWS[kept][0]])
    assert _rows(w) == []
    assert _kg(w, graph) == (None, None, [])
    assert _nkg(w) == (None, None)
    if graph == "":
        assert _walk(w) == []
    assert w.engine.ledger.verify().result == "equal"
