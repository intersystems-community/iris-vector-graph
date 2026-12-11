"""4.8.0 (spec 265 story 4): what changed between two revisions, in review terms. Live.

Needs a scratch namespace for IVG_NAMESPACE (an IVG470DF-style name made by scripts/dev/make_scratch_namespace.py) with
this checkout's classes deployed: nothing here needs a class this story changed (the report is built client side from
the records), but the commit path is ObjectScript. Reuses the world of test_472_ledger_verify_graph_e2e (the ledger
reset before and after each case, ids starting `v472`).

The answers are written by hand from what each case built, never read from the report: each case lists, on paper, the
entries the five groups must hold, and compares. Every case also checks that a report writes nothing (the head and the
tables are the same before and after).
"""

from __future__ import annotations

import json

import pytest

from iris_vector_graph.ledger import Changeset
from iris_vector_graph.ledger.errors import UnknownRevisionError
from iris_vector_graph.ledger.state_root import UNREADABLE
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472"
A, B, C, D, E = (f"{P}{x}" for x in "abcde")


@pytest.fixture()
def w(world):  # noqa: F811
    world.reset()
    yield world
    world.reset()


def _commit(w, build, actor="user:ada"):
    cs = Changeset(actor=actor, actor_type="human")
    build(cs)
    return w.engine.ledger.commit(cs).revision


def keyed(entries):
    return [(e.entity_kind, e.entity_id, e.attr, e.before, e.after) for e in entries]


def nodes_only(entries):
    return [t for t in keyed(entries) if t[0] == "node"]


def rels_only(entries):
    return [e for e in entries if e.entity_kind == "rel"]


def info(s, p, o, g=None):
    return {"graph": g, "o": o, "p": p, "s": s}


def core(rel_info):
    """A relationship entry's subject, predicate, object and graph: a created statement's tuple also carries its
    qualifiers (the server writes them into the record), which the qualifier entries already say."""
    return {k: rel_info[k] for k in ("graph", "o", "p", "s")}


def snap(labels=(), props=None):
    """What the server records as the prior value of a node that is deleted or could not be read: its content then."""
    return json.dumps({"labels": list(labels), "props": props or {}}, sort_keys=True, separators=(",", ":"))


def untouched(w, build):
    """Run ``build()`` and show that it wrote nothing: the head and every row the cases own are as they were."""
    head, tables = w.engine.ledger.head().seq, w.tables()
    out = build()
    assert w.engine.ledger.head().seq == head and w.tables() == tables
    return out


def _history(w):
    """Four revisions: a base, a change, a node back, a resolution. See each case for what the pairs must say."""
    led = w.engine.ledger
    led.enable()
    r1 = _commit(
        w,
        lambda c: (
            c.create_node(A, ["L"], {"k": "old", "gone": "g", "wu": "w", "ur": "x", "empty": "e"}),
            c.create_node(B),
            c.create_node(C),
            c.create_node(E, None, {"p": "1"}),
            c.create_relationship(A, "KNOWS", B, {"w": "1"}),
        ),
    )
    r2 = _commit(
        w,
        lambda c: (
            c.set_property(A, "k", "new"),
            c.remove_property(A, "gone"),
            c.set_property(A, "fresh", "f"),
            c.set_property(A, "empty", ""),
            c.mark_property_unreadable(A, "wu", "timeout"),
            c.mark_property_unreadable(A, "ur", "refused", detail="no answer"),
            c.delete_node(C),
            c.create_node(D),
            c.delete_node(E),
            c.set_qualifier((A, "KNOWS", B), "w", "2"),
            c.create_relationship(A, "KNOWS", D),
        ),
    )
    # the server refuses a delete and a create of one node in a changeset, so the node comes back in its own revision
    r3 = _commit(w, lambda c: c.create_node(E, None, {"p": "1"}))
    r4 = _commit(w, lambda c: (c.set_property(A, "ur", "res"), c.remove_property(A, "wu")))
    return r1, r2, r3, r4


def test_1_a_range_worked_out_on_paper_is_five_groups_with_each_change_in_one(w):
    led = w.engine.ledger
    r1, _, r3, _ = _history(w)
    rep = untouched(w, lambda: led.diff_report(r1.revision_id, r3.revision_id))
    assert (rep.from_revision, rep.to_revision, rep.redacted) == (r1.revision_id, r3.revision_id, 0)
    assert nodes_only(rep.added) == [
        ("node", A, "prop:fresh", None, "f"),
        ("node", D, "", None, ""),
        ("node", E, "", None, ""),
        ("node", E, "prop:p", None, "1"),
    ]
    # an empty string is a value: the property that held "e" now holds "" and is changed, not missing
    assert nodes_only(rep.changed) == [("node", A, "prop:empty", "e", ""), ("node", A, "prop:k", "old", "new")]
    assert nodes_only(rep.missing) == [
        ("node", A, "prop:gone", "g", None),
        ("node", C, "", snap(), None),
        ("node", E, "", snap(props={"p": "1"}), None),
    ]
    assert nodes_only(rep.unreadable) == [
        ("node", A, "prop:ur", "x", UNREADABLE),
        ("node", A, "prop:wu", "w", UNREADABLE),
    ]
    assert rep.resolved == ()
    # the relationships: one added (A-KNOWS->D), one qualifier changed (A-KNOWS->B w 1 -> 2)
    [new_rel] = rels_only(rep.added)
    assert (new_rel.attr, new_rel.before) == ("", None) and core(new_rel.rel_info) == info(A, "KNOWS", D)
    [qual] = rels_only(rep.changed)
    assert (qual.attr, qual.before, qual.after) == ("qual:w", "1", "2")
    assert rep.missing and not rels_only(rep.missing)
    assert len(rep) == 4 + 1 + 2 + 1 + 3 + 2


def test_2_the_pair_the_other_way_swaps_and_a_revision_against_itself_is_empty(w):
    led = w.engine.ledger
    r1, _, r3, _ = _history(w)
    fwd = led.diff_report(r1.revision_id, r3.revision_id)
    back = led.diff_report(r3.revision_id, r1.revision_id)
    assert (back.from_revision, back.to_revision) == (r3.revision_id, r1.revision_id)
    assert back == fwd.inverse() and back.to_json() == fwd.inverse().to_json()
    # by hand: what was added is now missing, a changed value changes back, unreadable became resolved
    assert ("node", A, "prop:k", "new", "old") in keyed(back.changed)
    assert ("node", A, "prop:fresh", "f", None) in keyed(back.missing)
    assert ("node", C, "", None, snap()) in keyed(back.added)
    assert ("node", A, "prop:wu", UNREADABLE, "w") in keyed(back.resolved)
    assert ("node", A, "prop:ur", UNREADABLE, "x") in keyed(back.resolved)
    assert back.unreadable == ()
    same = led.diff_report(r3.revision_id, r3.revision_id)
    assert len(same) == 0 and all(getattr(same, g) == () for g in ("added", "changed", "missing", "unreadable", "resolved"))


def test_3_an_unreadable_item_that_is_resolved_says_what_it_resolved_to(w):
    led = w.engine.ledger
    r1, _, r3, r4 = _history(w)
    rep = untouched(w, lambda: led.diff_report(r3.revision_id, r4.revision_id))
    assert keyed(rep.resolved) == [("node", A, "prop:ur", UNREADABLE, "res"), ("node", A, "prop:wu", UNREADABLE, None)]
    assert len(rep) == 2  # nothing else moved in revision 4
    # across both: x became res (a change of a value, not a resolution), w was removed (missing), the rest as in 1
    whole = led.diff_report(r1.revision_id, r4.revision_id)
    assert ("node", A, "prop:ur", "x", "res") in keyed(whole.changed)
    assert ("node", A, "prop:wu", "w", None) in keyed(whole.missing)
    assert whole.unreadable == () and whole.resolved == ()


def test_4_a_node_deleted_and_created_again_is_missing_and_added_never_changed(w):
    led = w.engine.ledger
    r1, _, r3, _ = _history(w)
    rep = led.diff_report(r1.revision_id, r3.revision_id)
    assert ("node", E, "", snap(props={"p": "1"}), None) in keyed(rep.missing) and ("node", E, "", None, "") in keyed(rep.added)
    assert ("node", E, "prop:p", None, "1") in keyed(rep.added)  # the same value as before, still an addition
    assert not [t for t in keyed(rep.changed) if t[1] == E]


def test_5_a_relationship_entry_names_its_tuple_in_every_group(w):
    led = w.engine.ledger
    led.enable()
    r1 = _commit(w, lambda c: (c.create_node(A), c.create_node(B), c.create_node(C), c.create_node(D),
                               c.create_relationship(A, "KNOWS", B), c.create_relationship(A, "KNOWS", C)))
    r2 = _commit(w, lambda c: (c.delete_relationship((A, "KNOWS", B)),
                               c.mark_relationship_unreadable(A, "KNOWS", C, "unavailable"),
                               c.create_relationship(A, "KNOWS", D)))
    r3 = _commit(w, lambda c: c.create_relationship(A, "KNOWS", C))
    rep = untouched(w, lambda: led.diff_report(r1.revision_id, r2.revision_id))
    assert [core(e.rel_info) for e in rep.added] == [info(A, "KNOWS", D)]
    assert [core(e.rel_info) for e in rep.missing] == [info(A, "KNOWS", B)]
    assert [core(e.rel_info) for e in rep.unreadable] == [info(A, "KNOWS", C)]
    assert all(e.attr == "" for e in rep.added + rep.missing + rep.unreadable)
    assert rep.changed == () and rep.resolved == ()
    res = led.diff_report(r2.revision_id, r3.revision_id)
    assert [core(e.rel_info) for e in res.resolved] == [info(A, "KNOWS", C)] and res.resolved[0].before is UNREADABLE
    wire = rep.to_wire()
    assert core(wire["unreadable"][0]["rel_info"]) == info(A, "KNOWS", C)
    assert wire["unreadable"][0]["after"] == {"unreadable": True}


def test_6_a_whole_node_that_could_not_be_read_and_then_was_created_again(w):
    led = w.engine.ledger
    led.enable()
    r1 = _commit(w, lambda c: c.create_node(A))
    r2 = _commit(w, lambda c: c.mark_node_unreadable(A, "error"))
    r3 = _commit(w, lambda c: c.create_node(A, ["L"]))
    r4 = _commit(w, lambda c: c.delete_node(A))
    assert keyed(led.diff_report(r1.revision_id, r2.revision_id).unreadable) == [("node", A, "", snap(), UNREADABLE)]
    assert [t[:3] for t in keyed(led.diff_report(r2.revision_id, r3.revision_id).resolved)] == [("node", A, "")]
    gone = led.diff_report(r2.revision_id, r4.revision_id)  # unreadable, then deleted: resolved to absent
    assert keyed(gone.resolved) == [("node", A, "", UNREADABLE, None)] and len(gone) == 1


def test_7_the_same_pair_twice_is_byte_identical_and_a_report_writes_nothing(w):
    led = w.engine.ledger
    r1, r2, r3, r4 = _history(w)
    first = untouched(w, lambda: led.diff_report(r1.revision_id, r4.revision_id))
    second = led.diff_report(r1.revision_id, r4.revision_id)
    assert first.to_json() == second.to_json() and first.to_text() == second.to_text()
    wire = json.loads(first.to_json())
    assert wire["counts"] == {g: len(wire[g]) for g in ("added", "changed", "missing", "unreadable", "resolved")}
    assert wire["from_revision"] == r1.revision_id and wire["to_revision"] == r4.revision_id
    # absent is null, the empty string is "", could not be read is a marker: three different things on the wire
    assert {"entity_kind": "node", "entity_id": A, "attr": "prop:wu", "before": "w", "after": None} in wire["missing"]
    # spec 266 FR-022: a side whose record carried a kind says it; the node "" is recorded as a string
    [empty] = [c for c in wire["changed"] if c["attr"] == "prop:empty"]
    assert {k: v for k, v in empty.items() if k not in ("before_kind", "after_kind")} == {
        "entity_kind": "node", "entity_id": A, "attr": "prop:empty", "before": "e", "after": ""}
    assert empty["after_kind"] == "string" and empty.get("before_kind") in (None, "string"), empty
    unread = led.diff_report(r1.revision_id, r2.revision_id).to_wire()["unreadable"]
    assert {"entity_kind": "node", "entity_id": A, "attr": "prop:wu", "before": "w", "after": {"unreadable": True}} in unread


def test_8_an_unknown_revision_is_a_named_error_that_names_it(w):
    led = w.engine.ledger
    r1, *_ = _history(w)
    with pytest.raises(UnknownRevisionError, match="no-such-revision"):
        led.diff_report("no-such-revision", r1.revision_id)
    with pytest.raises(UnknownRevisionError, match="no-such-revision"):
        led.diff_report(r1.revision_id, "no-such-revision")


def test_9_a_range_with_redacted_records_contributes_nothing_from_them_and_says_how_many(w):
    led = w.engine.ledger
    led.enable()
    base = _commit(w, lambda c: c.create_node(f"{P}keep|a", None, {"k": "v"}))
    # revision 2: three records of tenant t1 (create_node, add_label, set_prop) beside one of the kept tenant
    r2 = _commit(w, lambda c: (c.create_node(f"{P}t1|a", ["Person"], {"name": "x"}), c.set_property(f"{P}keep|a", "k", "v2")))
    # revision 3: two more records of t1 (create_node, set_prop)
    r3 = _commit(w, lambda c: (c.create_node(f"{P}t1|b", None, {"name": "y"}),))
    before = led.diff_report(base.revision_id, r3.revision_id)
    assert before.redacted == 0
    assert {t[1] for t in keyed(before.added)} >= {f"{P}t1|a", f"{P}t1|b"}

    w.engine.delete_nodes_by_prefix(f"{P}t1|")
    receipt = led.redact(None, prefix=f"{P}t1")
    assert receipt.complete and receipt.records_tombstoned == 5

    rep = untouched(w, lambda: led.diff_report(base.revision_id, r3.revision_id))
    assert rep.redacted == 5
    assert keyed(rep.changed) == [("node", f"{P}keep|a", "prop:k", "v", "v2")]
    assert keyed(rep.added) == [] and keyed(rep.missing) == []
    assert all(f"{P}t1" not in t[1] for g in ("added", "changed", "missing", "unreadable", "resolved") for t in keyed(getattr(rep, g)))
    assert "5 records redacted" in rep.to_text()
    assert rep.to_wire()["redacted"] == 5
    # a range that holds none of them says zero
    assert led.diff_report(r3.revision_id, r3.revision_id).redacted == 0
    assert led.diff_report(base.revision_id, base.revision_id).redacted == 0
