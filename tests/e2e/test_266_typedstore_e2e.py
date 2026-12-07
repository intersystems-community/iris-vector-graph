"""Spec 266 T006: ``Graph.KG.TypedStore`` sets, reads and kills type markers by a row's natural key.

The markers are globals keyed by each row's natural key (data-model.md, "Markers"): ``^IVG.PropType(graph_id, s, key)``
holds a node property's kind letter and ``^IVG.QualType(graph_id, s, p, o_id, ekey)`` a relationship's ``$LB(leaf, kind,
...)``. A NULL or ``''`` subscript (the default graph, a NULL ekey) is stored as ``$Char(0)``. Every case reads the
globals back with tests/e2e/helpers/typed_markers.py, which does not go through the class.

Needs the scratch namespace named by ``IVG_NAMESPACE`` (the gate's RAG namespace), with this checkout's classes deployed.
"""

from __future__ import annotations

import pytest

from tests.e2e import ns460alt as alt
from tests.e2e.helpers import typed_markers as tm

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v266ts_"
G = "g266ts"
GRAPHS = pytest.mark.parametrize("graph", ["", G], ids=["default", "named"])
TS = "Graph.KG.TypedStore"


@pytest.fixture(scope="module")
def native():
    import iris

    conn = alt.connect()
    n = iris.createIRIS(conn)
    tm.kill_markers_for(n, P)
    yield n
    tm.kill_markers_for(n, P)
    conn.close()


@pytest.fixture()
def nat(native):
    tm.kill_markers_for(native, P)
    yield native
    tm.kill_markers_for(native, P)


def call(native, method, *args):
    """The method's answer; the Native API hands an empty string back as None."""
    value = native.classMethodValue(TS, method, *args)
    return "" if value is None else value


@GRAPHS
def test_a_node_marker_is_set_read_and_killed_by_its_natural_key(nat, graph):
    assert str(call(nat, "SetProp", graph, P + "n1", "flag", "S")) == "1"
    assert tm.prop_marker(nat, graph, P + "n1", "flag") == "S"
    assert str(call(nat, "GetProp", graph, P + "n1", "flag")) == "S"
    # another key of the same node, and the same key of another node, hold none
    assert tm.prop_marker(nat, graph, P + "n1", "other") is None
    assert tm.prop_marker(nat, graph, P + "n2", "flag") is None
    assert str(call(nat, "GetProp", graph, P + "n2", "flag")) == ""
    assert str(call(nat, "KillProp", graph, P + "n1", "flag")) == "1"
    assert tm.prop_marker(nat, graph, P + "n1", "flag") is None
    assert str(call(nat, "GetProp", graph, P + "n1", "flag")) == ""


def test_the_default_graph_is_one_subscript_however_it_is_spelled(nat):
    """NULL arrives in a class method as "", '' from SQL as $Char(0): both are the default graph's $Char(0)."""
    call(nat, "SetProp", "", P + "d", "k", "S")
    assert int(nat.isDefined(tm.PROP, tm.NUL, P + "d", "k")) % 10 == 1
    assert str(call(nat, "GetProp", tm.NUL, P + "d", "k")) == "S"
    call(nat, "SetProp", tm.NUL, P + "d", "k", "L")
    assert str(call(nat, "GetProp", "", P + "d", "k")) == "L"
    call(nat, "KillProp", tm.NUL, P + "d", "k")
    assert tm.prop_marker(nat, "", P + "d", "k") is None


def test_graphs_hold_their_own_markers(nat):
    call(nat, "SetProp", "", P + "x", "k", "S")
    call(nat, "SetProp", G, P + "x", "k", "M")
    assert (tm.prop_marker(nat, "", P + "x", "k"), tm.prop_marker(nat, G, P + "x", "k")) == ("S", "M")
    call(nat, "KillProp", G, P + "x", "k")
    assert (tm.prop_marker(nat, "", P + "x", "k"), tm.prop_marker(nat, G, P + "x", "k")) == ("S", None)


@pytest.mark.parametrize("kind", list(tm.KINDS))
def test_every_kind_letter_is_stored(nat, kind):
    call(nat, "SetProp", G, P + "k", "v", kind)
    assert tm.prop_marker(nat, G, P + "k", "v") == kind


@pytest.mark.parametrize("bad", ["X", "SS", "s", "string"])
def test_an_unknown_kind_is_refused_and_nothing_is_stored(nat, bad):
    with pytest.raises(Exception, match="IVGTypedKind"):
        call(nat, "SetProp", G, P + "bad", "v", bad)
    assert tm.prop_marker(nat, G, P + "bad", "v") is None


def test_setting_no_kind_kills_the_marker(nat):
    call(nat, "SetProp", G, P + "e", "v", "S")
    call(nat, "SetProp", G, P + "e", "v", "")
    assert tm.prop_marker(nat, G, P + "e", "v") is None


@GRAPHS
def test_a_relationship_marker_holds_its_leaves_sorted_by_leaf(nat, graph):
    s, o = P + "a", P + "b"
    assert str(call(nat, "SetQualJson", graph, s, "R", o, 0, '{"w":"F","s":"S"}')) == "1"
    assert tm.qual_marker(nat, graph, s, "R", o, 0) == [("s", "S"), ("w", "F")]
    assert str(call(nat, "GetQualLeaf", graph, s, "R", o, 0, "s")) == "S"
    assert str(call(nat, "GetQualLeaf", graph, s, "R", o, 0, "w")) == "F"
    assert str(call(nat, "GetQualLeaf", graph, s, "R", o, 0, "other")) == ""
    # the row at another ekey, and the reverse direction, are other rows
    assert tm.qual_marker(nat, graph, s, "R", o, 1) is None
    assert tm.qual_marker(nat, graph, o, "R", s, 0) is None
    assert str(call(nat, "GetQualLeaf", graph, s, "R", o, 1, "s")) == ""
    call(nat, "KillQual", graph, s, "R", o, 0)
    assert tm.qual_marker(nat, graph, s, "R", o, 0) is None


def test_a_relationship_marker_as_a_list_reads_back_the_same(nat):
    """SetQual takes the $LB itself; GetQual answers it (read through the globals as bytes)."""
    import iris

    lst = iris.IRISList()
    for item in ("w", "F", "a", "S"):
        lst.add(item)
    call(nat, "SetQual", G, P + "a", "R", P + "b", 3, lst.getBuffer())
    assert tm.qual_marker(nat, G, P + "a", "R", P + "b", 3) == [("a", "S"), ("w", "F")]
    assert iris.IRISList(nat.classMethodBytes(TS, "GetQual", G, P + "a", "R", P + "b", 3)).to_list() == [
        "a", "S", "w", "F"]


def test_a_null_ekey_is_its_own_subscript(nat):
    """ekey is NOT NULL now; a row an older install left NULL still keys its marker, at $Char(0), not at 0."""
    call(nat, "SetQualJson", G, P + "a", "R", P + "b", "", '{"w":"F"}')
    assert int(nat.isDefined(tm.QUAL, G, P + "a", "R", P + "b", tm.NUL)) % 10 == 1
    assert tm.qual_marker(nat, G, P + "a", "R", P + "b", 0) is None


@pytest.mark.parametrize("bad", ['{"w":"X"}', '{"w":""}', "[1,2]", "not json"])
def test_a_relationship_marker_with_an_unknown_kind_is_refused(nat, bad):
    with pytest.raises(Exception, match="IVGTyped"):
        call(nat, "SetQualJson", G, P + "a", "R", P + "b", 0, bad)
    assert tm.qual_marker(nat, G, P + "a", "R", P + "b", 0) is None


def test_an_empty_relationship_marker_kills_it(nat):
    call(nat, "SetQualJson", G, P + "a", "R", P + "b", 0, '{"w":"F"}')
    call(nat, "SetQualJson", G, P + "a", "R", P + "b", 0, "{}")
    assert tm.qual_marker(nat, G, P + "a", "R", P + "b", 0) is None


def test_kill_graph_kills_that_graphs_markers_only(nat):
    call(nat, "SetProp", G, P + "n", "k", "S")
    call(nat, "SetQualJson", G, P + "a", "R", P + "b", 0, '{"w":"F"}')
    call(nat, "SetProp", "", P + "n", "k", "S")
    call(nat, "SetQualJson", "", P + "a", "R", P + "b", 0, '{"w":"F"}')
    call(nat, "KillGraph", G)
    assert tm.prop_marker(nat, G, P + "n", "k") is None
    assert tm.qual_marker(nat, G, P + "a", "R", P + "b", 0) is None
    assert tm.prop_marker(nat, "", P + "n", "k") == "S"
    assert tm.qual_marker(nat, "", P + "a", "R", P + "b", 0) == [("w", "F")]


def test_batch_kills_by_key_answer_how_many_were_there(nat):
    call(nat, "SetProp", G, P + "n1", "k", "S")
    call(nat, "SetProp", G, P + "n2", "k", "S")
    killed = call(nat, "KillPropKeys", G, f'[["{P}n1","k"],["{P}n3","k"]]')
    assert int(killed) == 1
    assert tm.prop_marker(nat, G, P + "n1", "k") is None
    assert tm.prop_marker(nat, G, P + "n2", "k") == "S"
    call(nat, "SetQualJson", G, P + "a", "R", P + "b", 0, '{"w":"F"}')
    assert int(call(nat, "KillQualKeys", G, f'[["{P}a","R","{P}b",0],["{P}a","R","{P}c",0]]')) == 1
    assert tm.qual_marker(nat, G, P + "a", "R", P + "b", 0) is None


def test_the_namespace_is_typed_once_setup_ran(nat):
    """initialize_schema() turned typed storage on and recorded the deployed classes' fingerprint."""
    assert str(nat.get("^IVG.Typed", "on")) == "1"
    assert str(nat.get("^IVG.Typed", "fingerprint")) == str(nat.get("^IVG.Deploy", "fingerprint"))
    assert str(call(nat, "Deployed")) == "1"
    nat.classMethodVoid(TS, "CheckDeployed")  # does not raise


def test_a_deploy_of_other_classes_makes_typed_writes_refuse(nat):
    """A 4.8.0 initialize_schema() reinstalls its classes and records their fingerprint; TypedStore stays (unknown
    classes are left in place), and its check then fails with the text the engine maps to IVGSchemaError."""
    saved = nat.get("^IVG.Deploy", "fingerprint")
    try:
        nat.set("another-release", "^IVG.Deploy", "fingerprint")
        assert str(call(nat, "Deployed")) == "0"
        with pytest.raises(Exception, match="ivg_typed_classes_not_deployed: run initialize_schema()"):
            nat.classMethodVoid(TS, "CheckDeployed")
    finally:
        nat.set(saved, "^IVG.Deploy", "fingerprint")
    assert str(call(nat, "Deployed")) == "1"
