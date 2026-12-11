"""4.8.0 (spec 265 story 2): "could not look" is a value. Live.

Needs a scratch namespace for IVG_NAMESPACE (an IVG470UL-style name made by scripts/dev/make_scratch_namespace.py) with
these classes deployed first, because the commit path is ObjectScript: Graph.KG.LedgerApply, Graph.KG.Ledger,
Graph.KG.LedgerGenesis. Reuses the world of test_472_ledger_verify_graph_e2e (the ledger reset before and after each
case, ids starting `v472`).

The answers are written by hand from what each case built, never read from the ledger's own output: the state roots are
computed here by the independent implementation of the published construction (tests/unit/test_480_ledger_state_root),
and the live tables are read through SQL.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.ledger import Changeset
from iris_vector_graph.ledger import state_root as SR
from iris_vector_graph.ledger.errors import ChangesetOperationError, NodeNotFoundError
from iris_vector_graph.ledger.state_root import UNREADABLE
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)
from tests.unit.test_480_ledger_state_root import _ref_root

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472"


@pytest.fixture()
def w(world):  # noqa: F811
    world.reset()
    yield world
    world.reset()


def _commit(w, build, actor="user:ada"):
    cs = Changeset(actor=actor, actor_type="human")
    build(cs)
    return w.engine.ledger.commit(cs).revision


def _state(w, rev):
    return w.engine.ledger.reconstruct(rev.revision_id)


def _props(w, nid):
    return {
        k: ("" if v is None else v)
        for k, v in w.sql(f'SELECT "key", val FROM {w.schema}.rdf_props WHERE s = ? AND "key" <> \'id\'', [nid])
    }


def _labels(w, nid):
    return sorted(r[0] for r in w.sql(f"SELECT label FROM {w.schema}.rdf_labels WHERE s = ?", [nid]))


def _node_rows(w, nid):
    return w.sql(f"SELECT node_id FROM {w.schema}.nodes WHERE node_id = ?", [nid])


def _quals(w, s, p, o):
    import json

    rows = w.sql(f"SELECT qualifiers FROM {w.schema}.rdf_edges WHERE s = ? AND p = ? AND o_id = ?", [s, p, o])
    assert len(rows) <= 1
    return None if not rows else json.loads(rows[0][0] or "{}")


def _tuple(s, p, o, g=None):
    import json

    return json.dumps({"graph": g, "o": o, "p": p, "s": s}, sort_keys=True, separators=(",", ":"))


# --------------------------------------------------------------------------- #
# the spec's independent test: a value, the empty string, unreadable, absent
# --------------------------------------------------------------------------- #


def test_1_four_items_are_four_different_things_in_reconstruct_the_tables_the_root_and_the_listing(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    _commit(w, lambda c: c.create_node(n, None, {"gone": "y"}))
    rev = _commit(
        w,
        lambda c: (
            c.set_property(n, "value", "x"),
            c.set_property(n, "empty", ""),
            c.mark_property_unreadable(n, "unreadable", "timeout", detail="no answer"),
            c.remove_property(n, "gone"),
        ),
    )
    state = _state(w, rev)
    props = state.nodes[n].props
    assert props["value"] == "x"
    assert props["empty"] == "" and props["empty"] is not UNREADABLE
    assert props["unreadable"] is UNREADABLE
    assert "gone" not in props
    # the tables hold values only: the unreadable item has no row, the empty string has one
    assert _props(w, n) == {"value": "x", "empty": ""}
    # the root of the final state, by the independent implementation, and the four roots differ
    want = _ref_root({n: ([], {"value": "x", "empty": "", "unreadable": SR.UNREADABLE})}, {})
    assert led.state_root(rev.revision_id) == want
    # the server's listing of what is unreadable now equals the replay's
    assert led.unreadable_items() == [
        {"attr": "prop:unreadable", "detail": "no answer", "id": n, "kind": "node", "reason": "timeout", "seq": rev.seq}
    ]
    assert state.unreadable_items() == [("node", n, "prop:unreadable")]


def test_2_a_revision_whose_only_change_is_an_item_becoming_unreadable_is_a_normal_revision(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    first = _commit(w, lambda c: c.create_node(n, None, {"k": "v"}))
    rev = _commit(w, lambda c: c.mark_property_unreadable(n, "k", "refused"))
    assert rev.seq == first.seq + 1 and rev.op_count == 1 and rev.kind == "changeset"
    [r] = led.get_revision(rev.revision_id).records
    assert (r.op, r.entity_kind, r.entity_id, r.attr) == ("mark_unreadable", "node", n, "prop:k")
    assert (r.prior, r.prior_unreadable, r.unreadable_reason, r.unreadable_detail) == ("v", False, "refused", None)
    # the earlier state is still there: reconstruct at the first revision has the value
    assert _state(w, first).nodes[n].props == {"k": "v"}
    assert _state(w, rev).nodes[n].props == {"k": UNREADABLE}
    assert _props(w, n) == {}  # the live view shows it absent


def test_3_verify_is_equal_with_the_chain_intact_when_the_store_shows_an_unreadable_item_as_absent(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    _commit(w, lambda c: c.create_node(n, ["L"], {"a": "1", "b": "2"}))
    _commit(w, lambda c: (c.mark_property_unreadable(n, "a", "error"), c.mark_labels_unreadable(n, "timeout")))
    report = w.verify()
    assert (report.result, report.differences) == ("equal", [])
    assert report.chain.intact and report.ok
    assert _labels(w, n) == []  # the label set could not be read: no live labels


def test_4_a_live_value_where_the_ledger_says_unreadable_is_a_divergence_and_adoption_resolves_it(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    _commit(w, lambda c: c.create_node(n, None, {"k": "v"}))
    mark = _commit(w, lambda c: c.mark_property_unreadable(n, "k", "unavailable"))
    # a write outside the ledger puts a value where the ledger says it could not be read
    w.sql(f"INSERT INTO {w.schema}.rdf_props (s, \"key\", val, graph_id) VALUES (?, ?, ?, '')", [n, "k", "outside"])
    w.conn.commit()
    report = w.verify()
    assert report.result == "diverges"
    [d] = [d for d in report.differences if d.attr == "prop:k"]
    assert d.before is UNREADABLE and d.after == "outside"
    report = w.verify(adopt=True)
    assert report.adoption_revision is not None
    [r] = [r for r in led.get_revision(report.adoption_revision.revision_id).records if r.attr == "k"]
    assert (r.op, r.new, r.prior_unreadable) == ("set_prop", "outside", True)
    assert "adoption" in r.flags
    assert w.verify().result == "equal"
    assert _state(w, led.head()).nodes[n].props == {"k": "outside"}
    assert led.unreadable_items() == []
    assert _state(w, mark).nodes[n].props == {"k": UNREADABLE}  # the earlier state stays in history


# --------------------------------------------------------------------------- #
# resolving (scenarios 4 and 5)
# --------------------------------------------------------------------------- #


def test_5_a_value_set_on_an_unreadable_property_resolves_it_and_a_remove_resolves_it_to_absent(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    _commit(w, lambda c: c.create_node(n, None, {"set": "1", "drop": "2"}))
    unread = _commit(
        w, lambda c: (c.mark_property_unreadable(n, "set", "error"), c.mark_property_unreadable(n, "drop", "error"))
    )
    rev = _commit(w, lambda c: (c.set_property(n, "set", "new"), c.remove_property(n, "drop")))
    recs = {r.attr: r for r in led.get_revision(rev.revision_id).records}
    assert (recs["set"].op, recs["set"].prior, recs["set"].new, recs["set"].prior_unreadable) == ("set_prop", None, "new", True)
    assert (recs["drop"].op, recs["drop"].new, recs["drop"].prior_unreadable) == ("remove_prop", None, True)
    assert _state(w, rev).nodes[n].props == {"set": "new"}
    assert _props(w, n) == {"set": "new"}
    assert _state(w, unread).nodes[n].props == {"set": UNREADABLE, "drop": UNREADABLE}
    assert led.unreadable_items() == []
    # a second set is an ordinary one: no flag
    rev2 = _commit(w, lambda c: c.set_property(n, "set", "newer"))
    [r2] = led.get_revision(rev2.revision_id).records
    assert not r2.prior_unreadable and r2.prior == "new"
    assert w.verify().ok


def test_6_marking_an_unreadable_item_again_records_nothing_and_a_new_reason_is_not_a_change(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    _commit(w, lambda c: c.create_node(n, None, {"k": "v"}))
    _commit(w, lambda c: c.mark_property_unreadable(n, "k", "timeout"))
    before = led.head()
    rev = _commit(w, lambda c: (c.mark_property_unreadable(n, "k", "refused"), c.set_property(n, "other", "1")))
    # only the set_prop is a record: marking again, with any reason, changed nothing (FR-037)
    recs = led.get_revision(rev.revision_id).records
    assert [(r.op, r.attr) for r in recs] == [("set_prop", "other")]
    assert led.unreadable_items()[0]["reason"] == "timeout" and led.unreadable_items()[0]["seq"] == before.seq


def test_7_the_server_refuses_a_reason_outside_the_closed_set_and_the_marks_it_cannot_apply(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    _commit(w, lambda c: c.create_node(n, None, {"k": "v"}))
    head = led.head()
    cs = Changeset(actor="a", actor_type="human")
    cs.ops.append({"op": "mark_unreadable", "item": "prop", "id": n, "key": "k", "reason": "lost"})
    with pytest.raises(ChangesetOperationError, match="unknown_unreadable_reason"):
        led.commit(cs)
    cs = Changeset(actor="a", actor_type="human")
    cs.mark_property_unreadable(f"{P}absent", "k", "error")
    with pytest.raises(NodeNotFoundError, match="v472absent"):
        led.commit(cs)
    assert led.head().revision_id == head.revision_id  # nothing was recorded
    assert _props(w, n) == {"k": "v"}


# --------------------------------------------------------------------------- #
# whole nodes
# --------------------------------------------------------------------------- #


def test_8_a_node_that_could_not_be_read_leaves_the_tables_and_stays_in_the_ledger_until_resolved(w):
    led = w.engine.ledger
    led.enable()
    n, other = f"{P}n", f"{P}o"
    made = _commit(w, lambda c: (c.create_node(n, ["L"], {"k": "v"}), c.create_node(other)))
    rev = _commit(w, lambda c: c.mark_node_unreadable(n, "unavailable"))
    assert _node_rows(w, n) == [] and _props(w, n) == {} and _labels(w, n) == []
    state = _state(w, rev)
    assert state.nodes[n].unreadable
    assert led.state_root(rev.revision_id) == _ref_root({n: SR.UNREADABLE, other: ([], {})}, {})
    [r] = led.get_revision(rev.revision_id).records
    assert (r.op, r.attr, r.prior) == ("mark_unreadable", "", '{"labels":["L"],"props":{"k":"v"}}')
    assert w.verify().ok
    # a property set on it is recorded and kept; it stays unreadable (plan-unreadable-with-state.md, rule 2)
    kept = _commit(w, lambda c: c.set_property(n, "k2", "v"))
    assert _props(w, n) == {"k2": "v"} and _state(w, kept).nodes[n].unreadable
    assert _state(w, kept).nodes[n].props == {"k2": "v"}
    assert w.verify().ok
    # removing a property it does not hold is still refused: being unreadable does not make a property known
    with pytest.raises(ChangesetOperationError, match="property_not_present"):
        led.commit(Changeset(actor="a", actor_type="human").remove_property(n, "never"))
    # a node that could not be read and was never known is unreadable too
    ghost = _commit(w, lambda c: c.mark_node_unreadable(f"{P}ghost", "error"))
    assert _state(w, ghost).nodes[f"{P}ghost"].unreadable
    # upsert states it again; the earlier state is still history
    res = _commit(w, lambda c: c.upsert_node(n, ["M"], {"k": "back"}))
    assert _node_rows(w, n) != [] and _props(w, n) == {"k": "back", "k2": "v"} and _labels(w, n) == ["M"]
    first = led.get_revision(res.revision_id).records[0]
    assert (first.op, first.prior_unreadable) == ("create_node", True)
    assert not _state(w, res).nodes[n].unreadable
    assert _state(w, made).nodes[n].props == {"k": "v"} and _state(w, rev).nodes[n].unreadable
    # deleting an unreadable node resolves it to absent
    gone = _commit(w, lambda c: c.delete_node(f"{P}ghost"))
    [d] = led.get_revision(gone.revision_id).records
    assert (d.op, d.prior_unreadable) == ("delete_node", True)
    assert f"{P}ghost" not in _state(w, gone).nodes
    assert led.unreadable_items() == []


def test_9_a_node_with_live_relationships_cannot_be_marked_until_they_are_gone_or_marked(w):
    led = w.engine.ledger
    led.enable()
    a, b = f"{P}a", f"{P}b"
    _commit(w, lambda c: (c.create_node(a), c.create_node(b), c.create_relationship(a, "KNOWS", b)))
    with pytest.raises(ChangesetOperationError, match="node_has_relationships"):
        led.commit(Changeset(actor="a", actor_type="human").mark_node_unreadable(a, "error"))
    assert _node_rows(w, a) != []


def test_10_the_label_set_that_could_not_be_read_is_resolved_by_an_upsert_that_names_labels(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    _commit(w, lambda c: c.create_node(n, ["A", "B"], {"k": "v"}))
    rev = _commit(w, lambda c: c.mark_labels_unreadable(n, "timeout"))
    assert _labels(w, n) == [] and _props(w, n) == {"k": "v"}
    assert led.state_root(rev.revision_id) == _ref_root({n: (SR.UNREADABLE, {"k": "v"})}, {})  # vector 7
    for build in (lambda c: c.add_label(n, "C"), lambda c: c.remove_label(n, "A")):
        with pytest.raises(ChangesetOperationError, match="labels_unreadable"):
            led.commit(build(Changeset(actor="a", actor_type="human")))
    res = _commit(w, lambda c: c.upsert_node(n, ["X", "Y"]))
    assert _labels(w, n) == ["X", "Y"]
    recs = led.get_revision(res.revision_id).records
    assert [(r.op, r.attr, r.prior_unreadable) for r in recs] == [("add_label", "X", True), ("add_label", "Y", False)]
    assert _state(w, res).nodes[n].labels == {"X", "Y"}
    assert led.state_root(res.revision_id) == _ref_root({n: (["X", "Y"], {"k": "v"})}, {})
    assert w.verify().ok


# --------------------------------------------------------------------------- #
# relationships and qualifiers
# --------------------------------------------------------------------------- #


def test_11_a_relationship_that_could_not_be_read_leaves_the_tables_and_a_create_resolves_it(w):
    led = w.engine.ledger
    led.enable()
    a, b = f"{P}a", f"{P}b"
    made = _commit(w, lambda c: (c.create_node(a), c.create_node(b), c.create_relationship(a, "KNOWS", b, {"w": "2"})))
    rev = _commit(w, lambda c: c.mark_relationship_unreadable(a, "KNOWS", b, "refused"))
    assert _quals(w, a, "KNOWS", b) is None  # no row
    state = _state(w, rev)
    assert (a, "KNOWS", b, None) in state.unreadable_rels and not state.statements
    assert led.state_root(rev.revision_id) == _ref_root(
        {a: ([], {}), b: ([], {})}, {(a, "KNOWS", b, None): SR.UNREADABLE}
    )
    assert led.state_root(made.revision_id) == _ref_root(
        {a: ([], {}), b: ([], {})}, {(a, "KNOWS", b, None): {"w": "2"}}
    )
    assert led.unreadable_items() == [
        {"attr": "", "detail": None, "id": _tuple(a, "KNOWS", b), "kind": "rel", "reason": "refused", "seq": rev.seq}
    ]
    assert w.verify().ok
    res = _commit(w, lambda c: c.create_relationship(a, "KNOWS", b, {"w": "3"}))
    [r, *_] = led.get_revision(res.revision_id).records
    assert (r.op, r.prior_unreadable) == ("create_rel", True)
    assert _quals(w, a, "KNOWS", b) == {"w": "3"}
    assert (a, "KNOWS", b, None) not in _state(w, res).unreadable_rels
    assert led.unreadable_items() == []
    assert w.verify().ok


def test_12_a_relationship_never_seen_is_unreadable_and_a_delete_by_tuple_resolves_it_to_absent(w):
    led = w.engine.ledger
    led.enable()
    a, b = f"{P}a", f"{P}b"
    _commit(w, lambda c: (c.create_node(a), c.create_node(b)))
    rev = _commit(w, lambda c: c.mark_relationship_unreadable(a, "KNOWS", b, "timeout"))
    assert (a, "KNOWS", b, None) in _state(w, rev).unreadable_rels
    assert w.verify().ok
    gone = _commit(w, lambda c: c.delete_relationship((a, "KNOWS", b)))
    [r] = led.get_revision(gone.revision_id).records
    assert (r.op, r.prior_unreadable) == ("delete_rel", True)
    assert not _state(w, gone).unreadable_rels and _quals(w, a, "KNOWS", b) is None
    assert led.unreadable_items() == []


def test_13_a_qualifier_that_could_not_be_read_leaves_the_relationship_without_it_and_is_resolved_three_ways(w):
    led = w.engine.ledger
    led.enable()
    a, b = f"{P}a", f"{P}b"
    _commit(w, lambda c: (c.create_node(a), c.create_node(b), c.create_relationship(a, "KNOWS", b, {"w": "2", "x": "9", "y": "8"})))
    rev = _commit(w, lambda c: c.mark_qualifier_unreadable((a, "KNOWS", b), "w", "error"))
    assert _quals(w, a, "KNOWS", b) == {"x": "9", "y": "8"}
    st = _state(w, rev).statements
    [(sid, stm)] = [(k, v) for k, v in st.items() if v.tuple == (a, "KNOWS", b, None)]
    assert stm.quals == {"w": UNREADABLE, "x": "9", "y": "8"}
    assert led.state_root(rev.revision_id) == _ref_root(
        {a: ([], {}), b: ([], {})}, {(a, "KNOWS", b, None): {"w": SR.UNREADABLE, "x": "9", "y": "8"}}
    )
    assert w.verify().ok
    # a value resolves it
    r1 = _commit(w, lambda c: c.set_qualifier((a, "KNOWS", b), "w", "5"))
    [rec] = led.get_revision(r1.revision_id).records
    assert (rec.op, rec.new, rec.prior_unreadable) == ("set_qual", "5", True)
    # remove resolves to absent; replace_qualifiers resolves what it does not name to absent
    _commit(w, lambda c: c.mark_qualifier_unreadable((a, "KNOWS", b), "x", "error"))
    r2 = _commit(w, lambda c: c.remove_qualifier((a, "KNOWS", b), key="x"))
    [rec] = led.get_revision(r2.revision_id).records
    assert (rec.op, rec.prior_unreadable) == ("remove_qual", True)
    _commit(w, lambda c: c.mark_qualifier_unreadable((a, "KNOWS", b), "y", "error"))
    r3 = _commit(w, lambda c: c.replace_qualifiers((a, "KNOWS", b), qualifiers={"w": "6"}))
    ops = sorted((r.op, r.attr, r.prior_unreadable) for r in led.get_revision(r3.revision_id).records)
    assert ops == [("remove_qual", "y", True), ("set_qual", "w", False)]
    assert _quals(w, a, "KNOWS", b) == {"w": "6"}
    assert led.unreadable_items() == []
    assert w.verify().ok


def test_13b_marking_one_qualifier_unreadable_keeps_the_kinds_of_the_others(w):
    """Spec 266 FR-002 (the ledger's apply): a relationship's "9" and "8" are strings that spell numbers, so they carry a
    row marker. Marking another qualifier of the row unreadable rewrites the row; the kept leaves still read as the
    strings they were written as, and verify() finds nothing. The mark's record is the one an untyped apply writes."""
    led = w.engine.ledger
    led.enable()
    a, b = f"{P}a", f"{P}b"
    _commit(w, lambda c: (c.create_node(a), c.create_node(b), c.create_relationship(a, "KNOWS", b, {"w": "2", "x": "9", "y": "8"})))
    q = "MATCH (s {id: $a})-[r:KNOWS]->() RETURN r.x, r.y"
    assert w.engine.execute_cypher(q, {"a": a}, raise_on_error=True)["rows"] == [["9", "8"]]
    rev = _commit(w, lambda c: c.mark_qualifier_unreadable((a, "KNOWS", b), "w", "error"))
    [rec] = led.get_revision(rev.revision_id).records
    assert (rec.op, rec.attr, rec.prior, rec.flags) == ("mark_unreadable", "qual:w", "2", [])
    assert w.engine.execute_cypher(q, {"a": a}, raise_on_error=True)["rows"] == [["9", "8"]]
    report = w.verify()
    assert report.ok, report.differences


def test_14_deleting_a_relationship_takes_its_unreadable_qualifiers_with_it(w):
    led = w.engine.ledger
    led.enable()
    a, b = f"{P}a", f"{P}b"
    _commit(w, lambda c: (c.create_node(a), c.create_node(b), c.create_relationship(a, "KNOWS", b, {"w": "2"})))
    _commit(w, lambda c: c.mark_qualifier_unreadable((a, "KNOWS", b), "w", "error"))
    _commit(w, lambda c: c.delete_relationship((a, "KNOWS", b)))
    assert led.unreadable_items() == []
    assert w.verify().ok


# --------------------------------------------------------------------------- #
# the chain covers it
# --------------------------------------------------------------------------- #


def test_15_the_chain_over_a_history_with_marks_is_intact_and_a_mark_edited_after_commit_is_found(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    _commit(w, lambda c: c.create_node(n, None, {"k": "v"}))
    mark = _commit(w, lambda c: c.mark_property_unreadable(n, "k", "timeout", detail="d"))
    assert w.verify().chain.intact
    # the reason is in the record, so editing it after commit is a tampered record
    import iris

    rec = iris.IRISList(w.native.getBytes("^IVG.Ledger", "rec", mark.seq, 1))
    rec.set(6, 'S{"detail":"d","reason":"error"}')
    w.native.set(rec.getBuffer(), "^IVG.Ledger", "rec", mark.seq, 1)
    report = w.verify()
    assert not report.chain.intact
    assert [(f.kind, f.seq, f.ordinal) for f in report.chain.failures] == [("record_digest_mismatch", mark.seq, 1)]


# --------------------------------------------------------------------------- #
# the export (version 2)
# --------------------------------------------------------------------------- #


def test_16_the_export_of_a_state_with_unreadable_items_is_version_2_and_its_root_is_the_ledgers(w, tmp_path):
    led = w.engine.ledger
    led.enable()
    a, b, c = f"{P}a", f"{P}b", f"{P}c"
    made = _commit(
        w,
        lambda cs: (
            cs.create_node(a, ["L"], {"k": "v"}),
            cs.create_node(b),
            # a string 4.8.0 reads as that string, so the state holds no typed value and the export is 4.8.0's (v1/v2)
            cs.create_relationship(a, "R", b, {"w": "one"}),
        ),
    )
    plain = tmp_path / "plain.ndjson"
    led.export_reconstruction(made.revision_id, str(plain))
    first = plain.read_text(encoding="utf-8").splitlines()[0]
    assert first == '{"format":"ivg-ledger-export","type":"header","version":1}'
    rev = _commit(
        w,
        lambda cs: (
            cs.mark_property_unreadable(a, "k", "timeout"),
            cs.mark_labels_unreadable(b, "error"),
            cs.mark_node_unreadable(c, "refused"),
            cs.mark_qualifier_unreadable((a, "R", b), "w", "error"),
        ),
    )
    path = tmp_path / "x.ndjson"
    led.export_reconstruction(rev.revision_id, str(path))
    assert path.read_text(encoding="utf-8").splitlines() == [
        '{"format":"ivg-ledger-export","type":"header","version":2}',
        f'{{"id":"{a}","labels":["L"],"props":{{"k":{{"unreadable":true}}}},"type":"node"}}',
        f'{{"id":"{b}","labels":{{"unreadable":true}},"props":{{}},"type":"node"}}',
        f'{{"id":"{c}","type":"node","unreadable":true}}',
        f'{{"graph":null,"o":"{b}","p":"R","quals":{{"w":{{"unreadable":true}}}},"s":"{a}","type":"rel"}}',
    ]
    want = _ref_root(
        {a: (["L"], {"k": SR.UNREADABLE}), b: (SR.UNREADABLE, {}), c: SR.UNREADABLE},
        {(a, "R", b, None): {"w": SR.UNREADABLE}},
    )
    assert SR.state_root_from_export(str(path)) == led.state_root(rev.revision_id) == want
    # the tables show none of it, and a reader that knows only version 1 refuses the file
    with pytest.raises(ValueError, match="unreadable"):
        w.engine.import_graph_ndjson(str(path))
    assert _node_rows(w, c) == [] and _props(w, a) == {}


def test_16b_a_typed_qualifier_makes_the_export_version_3_and_its_unreadable_mark_is_kept(w, tmp_path):
    """Spec 266 FR-023 (contracts/ledger-format.md, "Export"): a relationship "1" is a string that spells a number, so
    its record is typed and the export of a state holding it is version 3, the leaf written {"type", "value"}. Marking
    it unreadable leaves no typed value, and the export is version 2 again."""
    import json

    led = w.engine.ledger
    led.enable()
    a, b = f"{P}a", f"{P}b"
    made = _commit(w, lambda cs: (cs.create_node(a), cs.create_node(b), cs.create_relationship(a, "R", b, {"w": "1"})))
    typed = tmp_path / "typed.ndjson"
    led.export_reconstruction(made.revision_id, str(typed))
    lines = typed.read_text(encoding="utf-8").splitlines()
    assert lines[0] == '{"format":"ivg-ledger-export","type":"header","version":3}'
    [rel] = [json.loads(x) for x in lines[1:] if json.loads(x)["type"] == "rel"]
    assert rel["quals"] == {"w": {"type": "string", "value": "1"}}
    rev = _commit(w, lambda cs: cs.mark_qualifier_unreadable((a, "R", b), "w", "error"))
    after = tmp_path / "after.ndjson"
    led.export_reconstruction(rev.revision_id, str(after))
    lines = after.read_text(encoding="utf-8").splitlines()
    assert lines[0] == '{"format":"ivg-ledger-export","type":"header","version":2}'
    assert f'{{"graph":null,"o":"{b}","p":"R","quals":{{"w":{{"unreadable":true}}}},"s":"{a}","type":"rel"}}' in lines
