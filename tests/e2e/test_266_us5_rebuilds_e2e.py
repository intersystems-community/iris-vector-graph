"""Spec 266 T063, live: the steps that rebuild rows under new keys leave no marker behind (research.md R8,
data-model.md "Lifecycle"), and every existing delete path takes the markers of what it deletes (AGENTS.md: a new
dimension gets a case per existing write and delete path).

**Rebuilds.** A 3.2.0 install (the release's own code, tests/e2e/helpers/typed_upgrade.py) keeps ``rdf_edges`` in a
3.2.0 class (4.9.0's ``initialize_schema()`` rescues it into a rebuilt table) and has no ``graph_id`` on ``rdf_props``
(``upgrade_to_4_0_0()``'s re-key gives each row its node's graph, the graph move). Markers are planted at the keys those
rows had: a relationship marker of a default-graph edge (the rescue gives the row ekey 0, so the marker's key is
retired), a node marker at a key no row holds, and a node marker of ``n5``'s ``name`` (``n5`` has an edge in ``acme``;
its property row stays in the default graph). 3.2.0 writes no marker; these stand for markers a rebuild leaves behind.
After the upgrade (``initialize_schema()``, ``upgrade_to_4_0_0()``, ``initialize_schema()``) no marker is left without a
row (``verify_graph()`` in each graph), the retired keys hold none, the marker whose row is still there is kept, the four
triggers are declared, and a typed write and an UPDATE after the rebuild set and kill a marker.

**Delete paths.** On that upgraded namespace each path deletes a node value marked ``S`` (the string ``'true'``) and a
relationship leaf marked ``S`` (the string ``'0.95'``), and the markers are gone: ``delete_node``,
``delete_nodes_by_prefix``, ``delete_edge``, ``erase_graph``, ``drop_graph``, Cypher ``DETACH DELETE``, ``DELETE r``,
``REMOVE n.p``, ``SET n.p = null``, ``SET n = {}``, ``REMOVE r.p``, ``SET r.p = null``, and ``erase_all`` last.

Namespace IVG_NS_IVG470U5L (a name only: built here and dropped at the end).
"""

from __future__ import annotations

import os

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e.helpers import typed_markers as tm
from tests.e2e.helpers import typed_upgrade as tu

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U5L")]

NS = os.environ.get("IVG_NS_IVG470U5L", "")
NUL = "\x00"
TRIGGERS = {"ivg_typed_props_upd", "ivg_typed_props_del", "ivg_typed_edges_upd", "ivg_typed_edges_del"}


def _plant(nat):
    import iris

    nat.set("S", tm.PROP, NUL, "n1", "name")       # a default-graph row: graph_id '' after the re-key
    nat.set("S", tm.PROP, NUL, "n5", "name")       # n5's property row stays in the default graph
    nat.set("S", tm.PROP, NUL, "n5", "gone")       # a key no row holds
    lst = iris.IRISList()
    lst.add("weight")
    lst.add("S")
    nat.set(lst.getBuffer(), tm.QUAL, NUL, "n1", "knows", "n2", NUL)   # 3.2.0's rows have no ekey: the rescue gives them 0


@pytest.fixture(scope="module")
def upgraded():
    import make_scratch_namespace  # scripts/dev, on the path through ns262

    from iris_vector_graph import IRISGraphEngine
    from iris_vector_graph.migrations import upgrade_to_4_0_0

    tu.build("v3.2.0", NS)
    conn = ns262.connect(NS)
    try:
        nat = ns262.native(conn)
        _plant(nat)
        eng = IRISGraphEngine(conn, embedding_dimension=tu.DIM, namespace=NS, native_cypher=False)
        first = eng.initialize_schema()
        report = upgrade_to_4_0_0(conn)
        assert report.blocked == (), report.blocked
        eng = IRISGraphEngine(conn, embedding_dimension=tu.DIM, namespace=NS, native_cypher=False)
        second = eng.initialize_schema()
        yield {"conn": conn, "nat": nat, "engine": eng, "first": first, "second": second}
    finally:
        conn.close()
        make_scratch_namespace.drop(NS)


def _drift(report, kind):
    return [d for d in report["drift"] if d["kind"] == kind]


@pytest.mark.parametrize("graph", [None, "acme"], ids=["default", "acme"])
def test_no_marker_is_left_without_a_row_after_the_rebuilds(upgraded, graph):
    report = upgraded["engine"].verify_graph(graph)
    assert not _drift(report, "marker_without_row"), report["drift"]


def test_the_retired_keys_hold_no_marker(upgraded):
    nat = upgraded["nat"]
    assert tm.qual_marker(nat, NUL, "n1", "knows", "n2", NUL) is None
    assert tm.prop_marker(nat, NUL, "n5", "gone") is None


def test_a_marker_whose_row_is_still_there_is_kept(upgraded):
    assert tm.prop_marker(upgraded["nat"], NUL, "n5", "name") == "S"


def test_the_triggers_are_declared_after_the_rebuilds(upgraded):
    assert upgraded["second"]["typed_storage"]["on"] is True, upgraded["second"]["typed_storage"]
    # the class dictionary's trigger names are the SQL names without the underscores
    names = {n.lower() for _, n in tu.whole_snapshot(upgraded["conn"])["triggers"]}
    assert {t.replace("_", "") for t in TRIGGERS} <= names, names


def test_a_typed_write_and_an_update_after_the_rebuilds_set_and_kill_a_marker(upgraded):
    eng, nat, conn = upgraded["engine"], upgraded["nat"], upgraded["conn"]
    eng.create_node("u5rb_w", labels=["T266U5"], properties={"p": "true"})
    assert tm.prop_marker(nat, "", "u5rb_w", "p") == "S"
    cur = conn.cursor()
    cur.execute("UPDATE Graph_KG.rdf_props SET val = val WHERE s = 'u5rb_w' AND \"key\" = 'p'")
    conn.commit()
    assert tm.prop_marker(nat, "", "u5rb_w", "p") is None


# ------------------------------------------------------------------------------------------------- delete paths

GD = "g266u5del"


def _write(eng, n, graph=None):
    a, b = n + "_a", n + "_b"
    eng.create_node(a, labels=["T266U5"], properties={"p": "true", "q": "x"}, graph=graph)
    eng.create_node(b, labels=["T266U5"], graph=graph)
    assert eng.create_edge(a, "T266U5R", b, qualifiers={"p": "0.95", "q": "x"}, graph=graph)
    return a, b


def _cy(eng, q, a, b, graph=None):
    use = f"USE GRAPH '{graph}' " if graph else ""
    eng.execute_cypher(use + q, {"a": a, "b": b}, raise_on_error=True)


PATHS = {
    "delete_node": (lambda e, a, b, g: e.delete_node(a, graph=g or ""), True, True),
    "delete_nodes_by_prefix": (lambda e, a, b, g: e.delete_nodes_by_prefix(a[:-2], graph=g), True, True),
    "delete_edge": (lambda e, a, b, g: e.delete_edge(a, "T266U5R", b, graph=g), False, True),
    "erase_graph": (lambda e, a, b, g: e.erase_graph(g), True, True),
    "drop_graph": (lambda e, a, b, g: e.drop_graph(g), True, True),
    "cypher_detach_delete": (lambda e, a, b, g: _cy(e, "MATCH (n {node_id: $a}) DETACH DELETE n", a, b, g),
                             True, True),
    "cypher_delete_rel": (lambda e, a, b, g: _cy(e, "MATCH ({node_id: $a})-[r:T266U5R]->({node_id: $b}) DELETE r",
                                                  a, b, g), False, True),
    "cypher_remove_prop": (lambda e, a, b, g: _cy(e, "MATCH (n {node_id: $a}) REMOVE n.p", a, b, g), True, False),
    "cypher_set_prop_null": (lambda e, a, b, g: _cy(e, "MATCH (n {node_id: $a}) SET n.p = null", a, b, g),
                             True, False),
    "cypher_set_map_empty": (lambda e, a, b, g: _cy(e, "MATCH (n {node_id: $a}) SET n = {}", a, b, g), True, False),
    "cypher_remove_rel_prop": (lambda e, a, b, g: _cy(
        e, "MATCH ({node_id: $a})-[r:T266U5R]->({node_id: $b}) REMOVE r.p", a, b, g), False, True),
    "cypher_set_rel_prop_null": (lambda e, a, b, g: _cy(
        e, "MATCH ({node_id: $a})-[r:T266U5R]->({node_id: $b}) SET r.p = null", a, b, g), False, True),
}
#: the graph each path deletes in: the graph-wide ones in a graph of their own
_GRAPH = {"erase_graph": GD, "drop_graph": GD}


@pytest.mark.parametrize("path", sorted(PATHS))
def test_a_delete_path_takes_the_markers_of_what_it_deletes(upgraded, path):
    eng, nat = upgraded["engine"], upgraded["nat"]
    graph = _GRAPH.get(path)
    n = "u5del_" + path
    a, b = _write(eng, n, graph)
    assert tm.prop_marker(nat, graph, a, "p") == "S"
    assert tm.qual_marker(nat, graph, a, "T266U5R", b, 0) == [("p", "S")]
    fn, node_side, rel_side = PATHS[path]
    fn(eng, a, b, graph)
    if node_side:
        assert tm.prop_marker(nat, graph, a, "p") is None, path
    if rel_side:
        assert tm.qual_marker(nat, graph, a, "T266U5R", b, 0) is None, path
    report = eng.verify_graph(graph)
    assert not _drift(report, "marker_without_row"), (path, report["drift"])


def test_erase_all_takes_every_marker(upgraded):
    eng, nat = upgraded["engine"], upgraded["nat"]
    _write(eng, "u5del_all")
    _write(eng, "u5del_allg", GD)
    eng.erase_all()
    assert sum(eng.status().typed_storage["markers"].values()) == 0
    assert nat.nextSubscript(False, tm.PROP, "") in (None, "")
    assert nat.nextSubscript(False, tm.QUAL, "") in (None, "")
