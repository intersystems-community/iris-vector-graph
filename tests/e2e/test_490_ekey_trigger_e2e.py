"""4.9.0 item 11, the write side without the adjacency index: an ekey other than 0 outside multigraph mode is refused
whether ``idx_edges_adj`` is declared or not.

Outside multigraph mode a triple has one row at ekey 0, and a row at ekey 1 beside it is a second row for the triple
(tests/e2e/test_490_dup_triple_e2e.py). The adjacency index refuses one in its callback, which runs only where the
index is declared and only for a write that maintains indexes. The row trigger ``ekey_outside_multigraph`` on
``rdf_edges`` (``GraphSchema.ensure_ekey_trigger``, run by schema setup) refuses it for every INSERT and UPDATE,
``%NOINDEX`` and ``%NOCHECK`` included, with or without the index; it fires before the index, so a refusal reads the
same either way: one SQLCODE and one message per statement kind, which each case compares across the two states.

Needs the scratch namespace named by ``IVG_NAMESPACE`` (IVG470*), with this checkout's classes deployed.
"""

from __future__ import annotations

import json
import re

import pytest

from iris_vector_graph.bulk_loader import BulkLoader
from iris_vector_graph.schema import GraphSchema
from iris_vector_graph.schema_name import SchemaCursor
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472et_"  # the world's reset removes ids that start v472
A, B = P + "alice", P + "bob"
REL = "KNOWS"
G = "g472et"
GRAPHS = pytest.mark.parametrize("graph", ["", G], ids=["default", "named"])

#: route -> the statement that writes a second row for (A, REL, B) at ekey 1; ``{t}`` is the table. The UPDATEs move
#: the triple's one row to ekey 1 (a second row once the INSERT after it lands at 0), the INSERTs add one beside it.
ROUTES = {
    "insert": "INSERT INTO {t} (s, p, o_id, qualifiers, graph_id, ekey) VALUES (?, ?, ?, ?, ?, 1)",
    "insert-noindex-nocheck": "INSERT %NOINDEX %NOCHECK INTO {t} (s, p, o_id, qualifiers, graph_id, ekey) "
    "VALUES (?, ?, ?, ?, ?, 1)",
    "update": "UPDATE {t} SET ekey = 1 WHERE s = ? AND COALESCE(graph_id, '') = ?",
    "update-noindex": "UPDATE %NOINDEX {t} SET ekey = 1 WHERE s = ? AND COALESCE(graph_id, '') = ?",
}


def _indexed(w):
    return str(w.native.classMethodValue("Graph.KG.Adjacency", "Indexed")) == "1"


def _cursor(w):
    """A cursor whose setup SQL names the world's IVG Schema (RAG in the gate's namespace), as initialize_schema's does."""
    return SchemaCursor(w.conn.cursor(), w.schema)


def _ensure_trigger(w):
    cur = _cursor(w)
    try:
        status = GraphSchema.ensure_ekey_trigger(cur)
    finally:
        cur.close()
    w.conn.commit()
    return status


def _set_indexed(w, on):
    if on and not _indexed(w):
        cur = _cursor(w)
        try:
            GraphSchema.ensure_adjacency_index(cur)
        finally:
            cur.close()
        w.conn.commit()
    elif not on and _indexed(w):
        w.sql(f"DROP INDEX {w.schema}.rdf_edges.idx_edges_adj")
        w.conn.commit()
    assert _indexed(w) is on
    w.engine._adjacency_indexed_cached = None


@pytest.fixture()
def tw(world):  # noqa: F811  (the imported fixture)
    world.reset()
    assert _indexed(world), "the namespace must start with the adjacency index declared"
    assert _ensure_trigger(world).get("ekey_trigger") in ("created", "present")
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
            _set_indexed(world, True)


def _rebuild(w):
    """A %NOINDEX row is in no index until this, and a WHERE through an index misses it."""
    rebuilt = BulkLoader(w.conn, schema=w.schema).rebuild_all_indices()
    assert all(rebuilt.values()), rebuilt


def _nodes(w, graph):
    for n in (A, B):
        w.engine.create_node(n, graph=graph or None)


def _insert(w, graph, since, ekey=0):
    w.sql(
        f"INSERT INTO {w.schema}.rdf_edges (s, p, o_id, qualifiers, graph_id, ekey) VALUES (?, ?, ?, ?, ?, ?)",
        [A, REL, B, json.dumps({"since": since}), graph, ekey],
    )
    w.conn.commit()


def _rows(w, graph):
    rows = w.sql(
        f"SELECT ekey, qualifiers FROM %IGNOREINDEX * {w.schema}.rdf_edges WHERE s = ? AND COALESCE(graph_id, '') = ?",
        [A, graph],
    )
    return sorted((int(e or 0), json.loads(q)["since"]) for e, q in rows)


def _write(w, graph, route):
    sql = ROUTES[route].format(t=f"{w.schema}.rdf_edges")
    params = [A, graph] if route.startswith("update") else [A, REL, B, json.dumps({"since": "2021"}), graph]
    w.sql(sql, params)
    w.conn.commit()


def _refusal(w, graph, route):
    """(SQLCODE, message) of the refused write, after which the graph holds its one row as it was."""
    with pytest.raises(Exception) as ei:
        _write(w, graph, route)
    w.conn.rollback()
    text = str(ei.value)
    code = re.search(r"SQLCODE: <(-?\d+)>", text)
    msg = re.search(r"%msg: <(.*)>\]", text, re.S)
    assert code and msg, text
    assert _rows(w, graph) == [(0, "2020")], f"{route} left a second row"
    return int(code.group(1)), msg.group(1)


@GRAPHS
@pytest.mark.parametrize("route", list(ROUTES))
def test_a_second_row_at_ekey_1_is_refused_alike_with_and_without_the_adjacency_index(tw, graph, route):
    _nodes(tw, graph)
    _insert(tw, graph, "2020")
    declared = _refusal(tw, graph, route)
    _set_indexed(tw, False)
    undeclared = _refusal(tw, graph, route)
    assert undeclared == declared
    code, msg = declared
    assert code == (-130 if route.startswith("insert") else -132), declared  # a BEFORE INSERT / UPDATE trigger failed
    graph_name = graph or "(default)"
    assert msg.startswith(f"ekey_outside_multigraph: graph {graph_name} is not a multigraph"), msg
    assert f"the row {A} -[{REL}]-> {B} has ekey 1" in msg, msg


@GRAPHS
@pytest.mark.parametrize("indexed", [True, False], ids=["indexed", "unindexed"])
def test_a_multigraph_takes_ekey_1_and_up_on_every_route(tw, graph, indexed):
    _set_indexed(tw, indexed)
    _nodes(tw, graph)
    tw.engine.set_multigraph(graph or None, True)
    _insert(tw, graph, "2020")
    _write(tw, graph, "insert")
    tw.sql(
        f"INSERT %NOINDEX %NOCHECK INTO {tw.schema}.rdf_edges (s, p, o_id, qualifiers, graph_id, ekey) "
        "VALUES (?, ?, ?, ?, ?, 2)",
        [A, REL, B, json.dumps({"since": "2022"}), graph],
    )
    tw.conn.commit()
    _rebuild(tw)
    tw.sql(
        f"UPDATE {tw.schema}.rdf_edges SET ekey = 3 WHERE s = ? AND COALESCE(graph_id, '') = ? AND ekey = 2",
        [A, graph],
    )
    tw.conn.commit()
    assert _rows(tw, graph) == [(0, "2020"), (1, "2021"), (3, "2022")]


@GRAPHS
@pytest.mark.parametrize("indexed", [True, False], ids=["indexed", "unindexed"])
def test_a_row_an_earlier_release_let_in_at_ekey_1_takes_a_qualifier_update(tw, graph, indexed):
    """Such a row (written here %NOTRIGGER, as an earlier release could) is the namespace's: an UPDATE that leaves its
    triple and ekey as they are is not refused, as the adjacency index does not refuse it."""
    _nodes(tw, graph)
    _insert(tw, graph, "2020")
    tw.sql(
        f"INSERT %NOINDEX %NOCHECK %NOTRIGGER INTO {tw.schema}.rdf_edges (s, p, o_id, qualifiers, graph_id, ekey) "
        "VALUES (?, ?, ?, ?, ?, 1)",
        [A, REL, B, json.dumps({"since": "2019"}), graph],
    )
    tw.conn.commit()
    _rebuild(tw)
    _set_indexed(tw, indexed)
    tw.sql(f"UPDATE {tw.schema}.rdf_edges SET qualifiers = ? WHERE s = ? AND COALESCE(graph_id, '') = ? AND ekey = 1",
           [json.dumps({"since": "2022"}), A, graph])
    tw.conn.commit()
    assert _rows(tw, graph) == [(0, "2020"), (1, "2022")]
    # the repair of such a pair: delete the extra row (the delete side keeps the triple, tests/e2e/test_490_dup_triple_e2e.py)
    tw.sql(f"DELETE FROM {tw.schema}.rdf_edges WHERE s = ? AND COALESCE(graph_id, '') = ? AND ekey = 1", [A, graph])
    tw.conn.commit()


def test_schema_setup_declares_the_trigger_once(tw):
    tw.sql(f"DROP TRIGGER ekey_outside_multigraph FROM {tw.schema}.rdf_edges")
    tw.conn.commit()
    assert _ensure_trigger(tw)["ekey_trigger"] == "created"
    assert _ensure_trigger(tw)["ekey_trigger"] == "present"
    cur = _cursor(tw)
    try:
        status = GraphSchema.ensure_indexes(cur)
    finally:
        cur.close()
    tw.conn.commit()
    assert status.get("ekey_trigger") == "present", status


# --------------------------------------------------------------------------- #
# the loader skips the trigger with %NOTRIGGER, and loads without the privilege
# --------------------------------------------------------------------------- #

def _make_loader_user(schema):
    """A user granted %NOINDEX, %NOCHECK and the table privileges the loader needs, but not %NOTRIGGER."""
    from tests.e2e import readers460

    readers460.drop("ET")
    role, user = readers460.names("ET")
    out = alt.session([
        f'set sc=##class(Security.Roles).Create("{role}","4.9.0 loader test",'
        f'"{readers460._database_resource()}:RW,%Service_SQL:U,%DB_IRISSYS:R")',
        'write "<<ROLE:",$system.Status.GetErrorText(sc),":ROLE>>",!',
        f'set sc=##class(Security.Users).Create("{user}","{role}","{readers460.PASSWORD}","4.9.0 loader test","{alt.NS}")',
        'write "<<USER:",$system.Status.GetErrorText(sc),":USER>>",!'], namespace="%SYS", allow_sys=True)
    assert alt.marked(out, "ROLE") == "" and alt.marked(out, "USER") == "", out
    grants = [f"GRANT %NOINDEX, %NOCHECK TO {role}"]
    grants += [f"GRANT SELECT, INSERT ON {schema}.{t} TO {role}" for t in ("rdf_edges", "nodes")]
    out = alt.session([f'set rs=##class(%SQL.Statement).%ExecDirect(,"{g}") write "<<G:",rs.%SQLCODE,":G>>",!'
                       for g in grants])
    assert out.count("<<G:0:G>>") == len(grants), out
    return user


@GRAPHS
def test_a_loader_user_without_the_notrigger_privilege_still_loads(tw, graph):
    import iris

    from tests.e2e import readers460

    _nodes(tw, graph)
    user = _make_loader_user(tw.schema)
    try:
        conn = iris.connect("localhost", alt.PORT, alt.NS, user, readers460.PASSWORD)
        try:
            cur = conn.cursor()
            with pytest.raises(Exception) as ei:  # the user holds no %NOTRIGGER: the hint alone is refused
                cur.execute(
                    f"INSERT %NOINDEX %NOCHECK %NOTRIGGER INTO {tw.schema}.rdf_edges (graph_id, s, p, o_id) "
                    f"SELECT graph_id, s, p, o_id FROM {tw.schema}.rdf_edges WHERE 1 = 0"
                )
            assert "-99" in str(ei.value), ei.value
            loader = BulkLoader(conn, schema=tw.schema, graph=graph or None)
            stats = loader.load_edges([(A, REL, B, {"since": "2020"})])
            assert loader._notrigger is False
            assert (stats["edges"], stats["skipped"]) == (1, 0)
        finally:
            conn.close()
    finally:
        readers460.drop("ET")
    _rebuild(tw)
    assert _rows(tw, graph) == [(0, "2020")]


def test_a_loader_holding_the_privilege_skips_the_trigger(tw):
    _nodes(tw, "")
    loader = BulkLoader(tw.conn, schema=tw.schema)
    assert loader.load_edges([(A, REL, B, {"since": "2020"})])["edges"] == 1
    assert loader._notrigger is True
    _rebuild(tw)
    assert _rows(tw, "") == [(0, "2020")]
