"""4.9.0 item 11, the reads a pair at one ekey gets wrong: two rdf_edges rows with the same unique key.

``BulkLoader.load_edges(..., skip_existing=False)`` (``INSERT %NOINDEX %NOCHECK``) over a triple already loaded writes
a second row at ekey 0, so both rows carry one (s, p, o_id, graph_id, ekey) key, which u_spo_graph_ekey is declared
unique on. Once the table is tuned (``TUNE TABLE``, which IRIS also runs on its own), a statement that looks the triple
up by s, p and o_id goes through that index and reaches one of the two rows. On a fresh namespace the same statements
reach both (measured on ivg-iris-enterprise, IRIS 2026.3, 2026-12-06), so the setup here tunes the table first.

Each case asserts the right answer and is a strict xfail with the answer it gets. They stay whatever the bulk route
becomes: a namespace a release before 4.9.0 loaded may hold such pairs. ``verify_graph()`` reports them (kind
``duplicate``, read from the data map), and the repair is deleting the extra row by ``%ID`` and rebuilding the indexes
(tests/e2e/test_490_dup_triple_e2e.py).

Needs the scratch namespace named by ``IVG_NAMESPACE`` (IVG470*), with this checkout's classes deployed.
"""

from __future__ import annotations

import json

import pytest

from iris_vector_graph.bulk_loader import BulkLoader
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472dp_"  # the world's reset removes ids that start v472
A, B = P + "alice", P + "bob"
REL = "KNOWS"
G = "g472dp"


def _rows(w):
    """The pair's rows, read from the data map: what is there, whatever a plan reaches."""
    return len(w.sql(f"SELECT %ID FROM %IGNOREINDEX * {w.schema}.rdf_edges WHERE s = ?", [A]))


@pytest.fixture()
def pw(world, request):  # noqa: F811  (the imported fixture)
    """(world, graph) with the pair written as the bulk loader wrote it before 4.9.0, the indexes rebuilt and the
    table tuned."""
    graph = request.param
    world.reset()
    w = world
    for n in (A, B):
        w.engine.create_node(n, graph=graph or None)
    sql = "INSERT{} INTO {}.rdf_edges (s, p, o_id, qualifiers, graph_id, ekey) VALUES (?, ?, ?, ?, ?, 0)"
    for since, hint in (("2020", ""), ("2021", " %NOINDEX %NOCHECK")):
        w.sql(sql.format(hint, w.schema), [A, REL, B, json.dumps({"since": since}), graph])
        w.conn.commit()
    rebuilt = BulkLoader(w.conn, schema=w.schema).rebuild_all_indices()
    assert all(rebuilt.values()), rebuilt
    w.sql(f"TUNE TABLE {w.schema}.rdf_edges")
    w.conn.commit()
    assert _rows(w) == 2
    try:
        yield w, graph
    finally:
        # out the way it went in: a DELETE through the indexes may reach one row
        w.sql(f"DELETE %NOINDEX FROM {w.schema}.rdf_edges WHERE %NOINDEX s = ?", [A])
        w.conn.commit()
        rebuilt = BulkLoader(w.conn, schema=w.schema).rebuild_all_indices()
        assert all(rebuilt.values()), rebuilt
        w.reset()


def _xfail(answer):
    return pytest.mark.xfail(strict=True, reason=f"a one-ekey pair on a tuned table: {answer}")


#: both graphs; Cypher reads and writes the default graph, so its cases take that one
BOTH = pytest.mark.parametrize("pw", ["", G], ids=["default", "named"], indirect=True)
DEFAULT = pytest.mark.parametrize("pw", [""], ids=["default"], indirect=True)


@BOTH
@_xfail("the lookup through u_spo_graph_ekey counts 1")
def test_an_sql_count_of_the_triple_counts_both_rows(pw):
    w, graph = pw
    got = w.sql(
        f"SELECT COUNT(*) FROM {w.schema}.rdf_edges WHERE s = ? AND p = ? AND o_id = ? AND graph_id = ?",
        [A, REL, B, graph],
    )
    assert got[0][0] == 2


@BOTH
@_xfail("one row is left")
def test_an_sql_delete_of_the_triple_deletes_both_rows(pw):
    w, graph = pw
    w.sql(f"DELETE FROM {w.schema}.rdf_edges WHERE s = ? AND p = ? AND o_id = ? AND graph_id = ?", [A, REL, B, graph])
    w.conn.commit()
    assert _rows(w) == 0


@BOTH
@_xfail("one row is left")
def test_the_engine_delete_edge_deletes_both_rows(pw):
    w, graph = pw
    w.engine.delete_edge(A, REL, B, graph=graph or None)
    assert _rows(w) == 0


@DEFAULT
@_xfail("one row is left")
def test_a_cypher_delete_of_the_relationship_deletes_both_rows(pw):
    w, graph = pw
    w.engine.execute_cypher(
        f"MATCH (a {{id: $a}})-[r:{REL}]->(b {{id: $b}}) DELETE r", {"a": A, "b": B}, raise_on_error=True
    )
    assert _rows(w) == 0


@DEFAULT
@_xfail("count(r) answers 1")
def test_a_cypher_count_of_the_relationships_counts_both_rows(pw):
    w, graph = pw
    res = w.engine.execute_cypher(
        f"MATCH (a)-[r:{REL}]->(b) WHERE a.id = $a RETURN count(r)", {"a": A}, raise_on_error=True
    )
    assert res.rows[0][0] == 2
