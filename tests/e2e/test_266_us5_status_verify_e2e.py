"""Spec 266 T060, live: ``status().typed_storage`` (FR-015, US5 scenario 4) and ``verify_graph()``'s three drift kinds
with their repair (FR-016, data-model.md "Validation").

* ``status().typed_storage`` is ``{"on", "classes_typed", "markers": {graph: n}}``: typed storage on, the deployed
  classes this release's, and per graph the number of markers (one per node value, one per relationship leaf). The
  counts are checked as the change a known set of writes makes: a string ``'true'`` and a string ``'[1, 2]'`` on a
  node (one marker each, data-model.md "Markers"), a string ``'0.95'`` and a float NaN on one relationship (two leaves
  of one row marker), and a plain string ``'abc'`` (no marker).
* ``marker_contradicts_value``: a marker whose kind the stored bytes cannot hold. Planted straight into the global:
  ``F`` over the text ``'abc'``, ``I`` over ``'x1'``, ``L`` over ``'[1, 2'``, and a relationship leaf marked ``F`` whose
  JSON is the string ``"abc"``.
* ``marker_without_row``: a node marker and a relationship marker at keys no row holds.
* ``classes_not_typed``: ``^IVG.Typed("fingerprint")`` differs from the deployed classes' (a 4.8.0 redeploy's effect,
  as test_266_marker_hygiene_e2e simulates it).

The repair, ``prune_type_markers(graph, dry_run=False)``, kills exactly the markers the first two kinds name and keeps
every other one; its dry run counts them and changes nothing; ``initialize_schema()`` is the third kind's repair.
"""

from __future__ import annotations


import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us5 as u5
from tests.e2e.helpers import typed_markers as tm

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U5")]

P = "u5sv_"
G = "g266u5sv"
A, B, C = P + "a", P + "b", P + "c"
NUL = "\x00"


@pytest.fixture(scope="module")
def conn():
    c = u5.connect()
    u5.wipe(c, P)
    yield c
    u5.wipe(c, P)
    c.close()


@pytest.fixture()
def eng(conn):
    u5.wipe(conn, P)
    yield u5.engine(conn)
    u5.wipe(conn, P)


def _drift(report, kind):
    return [d for d in report["drift"] if d["kind"] == kind]


@pytest.mark.parametrize("graph", ["", G], ids=["default", "named"])
def test_status_counts_each_graphs_markers(eng, graph):
    before = eng.status().typed_storage
    assert before["on"] is True and before["classes_typed"] is True, before
    eng.create_node(A, labels=["T266U5"], properties={"s": "true", "l": "[1, 2]", "plain": "abc"},
                    graph=graph or None)
    eng.create_node(B, labels=["T266U5"], graph=graph or None)
    assert eng.create_edge(A, "T266U5R", B, qualifiers={"s": "0.95"}, graph=graph or None)
    # create_edge refuses a NaN (R9, as 4.8.0); a Cypher SET stores it, marked F
    use = f"USE GRAPH '{graph}' " if graph else ""
    eng.execute_cypher(use + "MATCH (a {node_id: $a})-[r:T266U5R]->() SET r.f = 0.0 / 0", {"a": A},
                       raise_on_error=True)
    after = eng.status().typed_storage
    added = after["markers"].get(graph, 0) - before["markers"].get(graph, 0)
    assert added == 4, (before, after)
    others = {g: n for g, n in after["markers"].items() if g != graph}
    assert others == {g: n for g, n in before["markers"].items() if g != graph}


def test_status_says_when_the_classes_are_not_the_typed_ones(eng, conn):
    nat = u5.native(conn)
    saved = nat.get("^IVG.Deploy", "fingerprint")
    nat.set("4.8.0-classes", "^IVG.Deploy", "fingerprint")
    try:
        status = eng.status()
        typed = status.typed_storage
        assert typed is not None, (status.unknown, status.errors)
        assert typed["on"] is True and typed["classes_typed"] is False, typed
    finally:
        nat.set(saved, "^IVG.Deploy", "fingerprint")


@pytest.fixture()
def planted(eng, conn):
    """Rows and markers in graph G: legitimate markers, contradicting ones, and markers without a row."""
    nat = u5.native(conn)
    eng.create_node(A, labels=["T266U5"], properties={"ok": "true", "f": "abc", "i": "x1", "l": "[1, 2"}, graph=G)
    eng.create_node(B, labels=["T266U5"], graph=G)
    assert eng.create_edge(A, "T266U5R", B, qualifiers={"ok": "0.95", "bad": "abc"}, graph=G)
    assert tm.prop_marker(nat, G, A, "ok") == "S"
    # contradicting: a kind the stored text cannot hold
    for key, letter in (("f", "F"), ("i", "I"), ("l", "L")):
        nat.set(letter, tm.PROP, G, A, key)
    pairs = tm.qual_marker(nat, G, A, "T266U5R", B, 0)
    assert pairs == [("ok", "S")], pairs
    set_qual(nat, G, A, "T266U5R", B, 0, [("ok", "S"), ("bad", "F")])
    # without a row
    nat.set("S", tm.PROP, G, C, "gone")
    set_qual(nat, G, C, "T266U5R", A, 0, [("w", "S")])
    return nat


def set_qual(nat, graph, s, p, o, ekey, pairs):
    """A relationship marker, as Graph.KG.TypedStore stores one: ``$LB(leaf, kind, ...)`` at the row's key."""
    import iris

    lst = iris.IRISList()
    for leaf, kind in pairs:
        lst.add(leaf)
        lst.add(kind)
    nat.set(lst.getBuffer(), tm.QUAL, tm.sub(graph), s, p, o, tm.sub(ekey))


def test_verify_reports_a_marker_that_contradicts_its_value(planted, eng):
    report = eng.verify_graph(G)
    found = _drift(report, "marker_contradicts_value")
    # one entry per marker global: f, i, l on the node; "bad" on the relationship
    assert {d["store"]: d["count"] for d in found} == {"^IVG.PropType": 3, "^IVG.QualType": 1}, found
    assert all("prune_type_markers" in d["detail"] for d in found), found
    assert not report["ok"]


def test_verify_reports_a_marker_without_a_row(planted, eng):
    found = _drift(eng.verify_graph(G), "marker_without_row")
    # the node marker at "gone" and the relationship marker of C's row
    assert {d["store"]: d["count"] for d in found} == {"^IVG.PropType": 1, "^IVG.QualType": 1}, found
    assert all("prune_type_markers" in d["detail"] for d in found), found


def test_the_default_graph_reports_no_drift_of_another_graph(planted, eng):
    report = eng.verify_graph(None)
    assert not _drift(report, "marker_contradicts_value") and not _drift(report, "marker_without_row"), report


def test_the_repairs_dry_run_counts_and_changes_nothing(planted, eng, conn):
    digest = (ns262.global_digest(planted, tm.PROP), ns262.global_digest(planted, tm.QUAL))
    got = eng.prune_type_markers(G)
    assert got == {"would_prune": {"marker_contradicts_value": 4, "marker_without_row": 2}, "graph": G}, got
    assert (ns262.global_digest(planted, tm.PROP), ns262.global_digest(planted, tm.QUAL)) == digest


def test_the_repair_kills_what_it_names_and_keeps_the_rest(planted, eng):
    nat = planted
    got = eng.prune_type_markers(G, dry_run=False)
    assert got == {"pruned": {"marker_contradicts_value": 4, "marker_without_row": 2}, "graph": G}, got
    for key in ("f", "i", "l"):
        assert tm.prop_marker(nat, G, A, key) is None, key
    assert tm.prop_marker(nat, G, A, "ok") == "S"
    assert tm.qual_marker(nat, G, A, "T266U5R", B, 0) == [("ok", "S")]
    assert tm.prop_marker(nat, G, C, "gone") is None
    assert tm.qual_marker(nat, G, C, "T266U5R", A, 0) is None
    report = eng.verify_graph(G)
    assert not _drift(report, "marker_contradicts_value") and not _drift(report, "marker_without_row"), report
    rows = eng.execute_cypher(f"USE GRAPH '{G}' MATCH (a {{node_id: $a}})-[r]->() RETURN a.ok, r.ok",
                              {"a": A}, raise_on_error=True).rows
    assert rows == [["true", "0.95"]], rows


def test_verify_reports_classes_that_are_not_the_typed_ones(eng, conn):
    nat = u5.native(conn)
    saved = nat.get("^IVG.Deploy", "fingerprint")
    nat.set("4.8.0-classes", "^IVG.Deploy", "fingerprint")
    try:
        (d,) = _drift(eng.verify_graph(None), "classes_not_typed")
        assert d["store"] == "^IVG.Typed" and "initialize_schema()" in d["detail"], d
    finally:
        nat.set(saved, "^IVG.Deploy", "fingerprint")
    assert not _drift(eng.verify_graph(None), "classes_not_typed")
