"""Spec 265 story 2 (IVG 4.8.0), slice (a): what a recorded "could not look" does to a reconstruction.

No IRIS. Records are built by hand, in the shape the server writes them (`Graph.KG.LedgerApply`):

* `mark_unreadable` with the item in `attr` ("" the whole entity, "labels", "prop:<key>", "qual:<key>") and the reason
  and detail as JSON in `new`;
* an operation that resolves an unreadable item carries the flag `prior_unreadable`.

The answers are written by hand from the spec's four items (a value, the empty string, unreadable, absent): none comes
from the replay's own output. `UNREADABLE` is never `None`, never `""`.
"""

import json

import pytest

from iris_vector_graph.ledger import state_root as SR
from iris_vector_graph.ledger.replay import (
    DiffEntry,
    GraphState,
    MutationRecord,
    NodeState,
    StmtState,
    compare,
    compute_diff,
    reconstruct,
)
from iris_vector_graph.ledger.state_root import UNREADABLE
from tests.unit.test_480_ledger_state_root import _ref_root

_ORD = [0]


def rec(seq, op, kind, eid, attr="", prior=None, new=None, graph=None, flags=()):
    _ORD[0] += 1
    return MutationRecord(seq, _ORD[0], op, kind, eid, attr, prior, new, graph, list(flags))


def reason_json(reason="timeout", detail=None):
    return json.dumps({"detail": detail, "reason": reason}, sort_keys=True, separators=(",", ":"))


def mark(seq, kind, eid, attr="", reason="timeout", detail=None, prior=None, graph=None):
    return rec(seq, "mark_unreadable", kind, eid, attr, prior, reason_json(reason, detail), graph)


def tuple_json(s, p, o, g=None):
    return json.dumps({"graph": g, "o": o, "p": p, "s": s}, sort_keys=True, separators=(",", ":"))


def replay(records) -> GraphState:
    return reconstruct(iter(records), bound=None, stream=False)


def the_four_items():
    """Scenario: one property with a value, one the empty string, one unreadable, one absent."""
    return [
        rec(1, "create_node", "node", "n", "", None, ""),
        rec(1, "set_prop", "node", "n", "value", None, "x"),
        rec(1, "set_prop", "node", "n", "empty", None, ""),
        rec(1, "set_prop", "node", "n", "gone", None, "y"),
        rec(1, "remove_prop", "node", "n", "gone", "y", None),
        mark(1, "node", "n", "prop:unreadable"),
    ]


# --------------------------------------------------------------------------- #
# the record
# --------------------------------------------------------------------------- #


def test_a_mark_record_says_it_is_unreadable_and_names_the_reason_and_detail():
    r = mark(3, "node", "n", "prop:k", "refused", "403 from the source")
    assert r.is_unreadable_mark
    assert (r.unreadable_reason, r.unreadable_detail) == ("refused", "403 from the source")
    assert not rec(3, "set_prop", "node", "n", "k", None, "v").is_unreadable_mark


def test_a_mark_without_a_detail_reads_none_not_empty():
    assert mark(3, "node", "n", "prop:k", "error").unreadable_detail is None


def test_the_flag_that_says_the_item_was_unreadable_before():
    r = rec(4, "set_prop", "node", "n", "k", None, "v", flags=["prior_unreadable"])
    assert r.prior_unreadable
    assert not rec(4, "set_prop", "node", "n", "k", None, "v").prior_unreadable


def test_a_record_from_a_server_row_carries_the_flag_and_the_mark():
    row = (5, 1, "mark_unreadable", "node", "n", "prop:k", "", 1, reason_json("timeout"), 0, "", "")
    r = MutationRecord.from_row(row)
    assert r.is_unreadable_mark and r.unreadable_reason == "timeout" and r.attr == "prop:k"


def test_the_wire_form_of_a_mark_is_unchanged_in_shape():
    wire = mark(3, "node", "n", "prop:k").to_wire()
    assert set(wire) == {"seq", "ordinal", "op", "entity_kind", "entity_id", "attr", "prior", "new", "graph", "flags"}


# --------------------------------------------------------------------------- #
# reconstruct: four different things (scenario 2)
# --------------------------------------------------------------------------- #


def test_reconstruct_returns_an_unreadable_property_as_unreadable_not_omitted_not_empty():
    props = replay(the_four_items()).nodes["n"].props
    assert props["value"] == "x"
    assert props["empty"] == "" and props["empty"] is not UNREADABLE
    assert props["unreadable"] is UNREADABLE
    assert props["unreadable"] != "" and props["unreadable"] is not None
    assert "gone" not in props
    assert set(props) == {"value", "empty", "unreadable"}


def test_the_four_items_have_four_different_state_roots():
    base = [rec(1, "create_node", "node", "n")]
    roots = {
        "value": SR.state_root_of(replay(base + [rec(1, "set_prop", "node", "n", "k", None, "x")])),
        "empty": SR.state_root_of(replay(base + [rec(1, "set_prop", "node", "n", "k", None, "")])),
        "unreadable": SR.state_root_of(replay(base + [mark(1, "node", "n", "prop:k")])),
        "absent": SR.state_root_of(replay(base)),
    }
    assert len(set(roots.values())) == 4
    # and each is the root a reader of the published construction computes, written out by hand
    assert roots["unreadable"] == _ref_root({"n": ([], {"k": SR.UNREADABLE})}, {})
    assert roots["empty"] == _ref_root({"n": ([], {"k": ""})}, {})
    assert roots["absent"] == _ref_root({"n": ([], {})}, {})


def test_two_unreadable_items_with_different_reasons_give_the_same_root():
    base = [rec(1, "create_node", "node", "n")]
    a = replay(base + [mark(1, "node", "n", "prop:k", "timeout", "after 5 s")])
    b = replay(base + [mark(1, "node", "n", "prop:k", "refused")])
    assert SR.state_root_of(a) == SR.state_root_of(b)


def test_the_reason_is_not_part_of_the_state():
    base = [rec(1, "create_node", "node", "n")]
    a = replay(base + [mark(1, "node", "n", "prop:k", "timeout")])
    b = replay(base + [mark(1, "node", "n", "prop:k", "refused", "x")])
    assert a.as_comparable() == b.as_comparable()


def test_marking_an_unreadable_item_again_with_another_reason_changes_nothing():
    base = [rec(1, "create_node", "node", "n"), mark(1, "node", "n", "prop:k", "timeout")]
    once = replay(base)
    twice = replay(base + [mark(2, "node", "n", "prop:k", "error")])
    assert SR.state_root_of(once) == SR.state_root_of(twice)


def test_a_value_that_becomes_unreadable_is_unreadable_and_the_earlier_value_is_gone_from_the_state():
    st = replay(
        [
            rec(1, "create_node", "node", "n"),
            rec(1, "set_prop", "node", "n", "k", None, "old"),
            mark(2, "node", "n", "prop:k", prior="old"),
        ]
    )
    assert st.nodes["n"].props == {"k": UNREADABLE}


# --------------------------------------------------------------------------- #
# resolving (scenarios 4 and 5)
# --------------------------------------------------------------------------- #


def test_a_value_set_on_an_unreadable_property_resolves_it_and_history_keeps_the_mark():
    records = [
        rec(1, "create_node", "node", "n"),
        mark(1, "node", "n", "prop:k"),
        rec(2, "set_prop", "node", "n", "k", None, "v", flags=["prior_unreadable"]),
    ]
    assert replay(records[:2]).nodes["n"].props["k"] is UNREADABLE
    assert replay(records).nodes["n"].props["k"] == "v"
    assert records[1].is_unreadable_mark  # the earlier state is a record that is still there


def test_removing_an_unreadable_property_resolves_it_to_absent():
    st = replay(
        [
            rec(1, "create_node", "node", "n"),
            mark(1, "node", "n", "prop:k"),
            rec(2, "remove_prop", "node", "n", "k", None, None, flags=["prior_unreadable"]),
        ]
    )
    assert "k" not in st.nodes["n"].props


def test_an_unreadable_qualifier_is_unreadable_and_a_value_resolves_it():
    base = [
        rec(1, "create_node", "node", "a"),
        rec(1, "create_node", "node", "b"),
        rec(1, "create_rel", "rel", "7", "", None, tuple_json("a", "R", "b")),
        rec(1, "set_qual", "rel", "7", "w", None, "1"),
        mark(2, "rel", "7", "qual:w", prior="1"),
    ]
    st = replay(base)
    assert st.statements["7"].quals == {"w": UNREADABLE}
    st = replay(base + [rec(3, "set_qual", "rel", "7", "w", None, "2", flags=["prior_unreadable"])])
    assert st.statements["7"].quals == {"w": "2"}


def test_a_whole_node_that_could_not_be_read_is_an_unreadable_node_not_an_absent_one_and_not_a_bare_one():
    marked = replay([mark(1, "node", "n")])  # never seen before: the read still failed
    assert marked.nodes["n"].unreadable
    roots = {
        "unreadable": SR.state_root_of(marked),
        "bare": SR.state_root_of(replay([rec(1, "create_node", "node", "n")])),
        "absent": SR.state_root_of(GraphState()),
    }
    assert len(set(roots.values())) == 3
    assert roots["unreadable"] == _ref_root({"n": SR.UNREADABLE}, {})


def test_a_node_that_had_content_and_could_not_be_read_loses_it_from_the_state():
    st = replay(
        [
            rec(1, "create_node", "node", "n"),
            rec(1, "add_label", "node", "n", "L"),
            rec(1, "set_prop", "node", "n", "k", None, "v"),
            mark(2, "node", "n", "", prior='{"labels":["L"],"props":{"k":"v"}}'),
        ]
    )
    assert st.nodes["n"].unreadable and not st.nodes["n"].labels and not st.nodes["n"].props


def test_creating_the_node_again_resolves_an_unreadable_node():
    st = replay(
        [mark(1, "node", "n"), rec(2, "create_node", "node", "n", "", None, "", flags=["prior_unreadable"])]
    )
    assert not st.nodes["n"].unreadable
    assert SR.state_root_of(st) == _ref_root({"n": ([], {})}, {})


def test_deleting_an_unreadable_node_resolves_it_to_absent():
    st = replay([mark(1, "node", "n"), rec(2, "delete_node", "node", "n", "", None, None, flags=["prior_unreadable"])])
    assert "n" not in st.nodes
    assert SR.state_root_of(st) == SR.state_root_of(GraphState())


def test_a_label_set_that_could_not_be_read_hashes_as_vector_seven_and_a_label_added_in_upsert_resolves_it():
    st = replay(
        [
            rec(1, "create_node", "node", "a"),
            rec(1, "set_prop", "node", "a", "k", None, "v"),
            rec(1, "add_label", "node", "a", "L"),
            mark(2, "node", "a", "labels", prior='["L"]'),
        ]
    )
    assert st.nodes["a"].labels_unreadable and not st.nodes["a"].labels
    assert SR.state_root_of(st) == _ref_root({"a": (SR.UNREADABLE, {"k": "v"})}, {})
    st = replay(
        [
            rec(1, "create_node", "node", "a"),
            mark(1, "node", "a", "labels"),
            rec(2, "add_label", "node", "a", "L", None, "", flags=["prior_unreadable"]),
            rec(2, "add_label", "node", "a", "M"),
        ]
    )
    assert not st.nodes["a"].labels_unreadable and st.nodes["a"].labels == {"L", "M"}


def test_a_property_set_on_a_node_marked_unreadable_is_kept_and_the_node_stays_unreadable():
    # specs/265-graph-version-control/plan-unreadable-with-state.md: the set is recorded and kept; the node is still
    # unreadable until a changeset resolves it (tests/unit/test_480_unreadable_with_state.py holds the rest)
    st = replay([mark(1, "node", "n"), rec(2, "set_prop", "node", "n", "k", None, "v")])
    assert st.nodes["n"].unreadable and st.nodes["n"].props == {"k": "v"}


# --------------------------------------------------------------------------- #
# relationships
# --------------------------------------------------------------------------- #


def _two_nodes_and_a_rel():
    return [
        rec(1, "create_node", "node", "a"),
        rec(1, "create_node", "node", "b"),
        rec(1, "create_rel", "rel", "7", "", None, tuple_json("a", "R", "b")),
        rec(1, "set_qual", "rel", "7", "w", None, "1"),
    ]


def test_a_relationship_that_could_not_be_read_is_unreadable_not_absent():
    st = replay(_two_nodes_and_a_rel() + [mark(2, "rel", "7", "", prior=tuple_json("a", "R", "b"))])
    assert st.statements == {}
    assert ("a", "R", "b", None) in st.unreadable_rels
    want = _ref_root({"a": ([], {}), "b": ([], {})}, {("a", "R", "b", None): SR.UNREADABLE})
    assert SR.state_root_of(st) == want
    absent = replay(_two_nodes_and_a_rel()[:2])
    assert SR.state_root_of(st) != SR.state_root_of(absent)


def test_a_relationship_never_seen_that_could_not_be_read_is_still_unreadable():
    st = replay([mark(1, "rel", tuple_json("a", "R", "b"), "")])
    assert ("a", "R", "b", None) in st.unreadable_rels


def test_creating_the_relationship_again_resolves_it_and_a_delete_by_tuple_resolves_it_to_absent():
    marked = _two_nodes_and_a_rel()[:2] + [mark(2, "rel", tuple_json("a", "R", "b"), "")]
    st = replay(marked + [rec(3, "create_rel", "rel", "9", "", None, tuple_json("a", "R", "b"), flags=["prior_unreadable"])])
    assert not st.unreadable_rels and "9" in st.statements
    st = replay(marked + [rec(3, "delete_rel", "rel", tuple_json("a", "R", "b"), "", None, None, flags=["prior_unreadable"])])
    assert not st.unreadable_rels and not st.statements


def test_an_unreadable_relationship_in_a_named_graph_is_a_different_item_from_the_default_graphs():
    st = replay([mark(1, "rel", tuple_json("a", "R", "b", "g1"), "", graph="g1")])
    assert ("a", "R", "b", "g1") in st.unreadable_rels and ("a", "R", "b", None) not in st.unreadable_rels


# --------------------------------------------------------------------------- #
# the state root follows the records
# --------------------------------------------------------------------------- #


def test_the_tracker_follows_marks_and_resolutions_to_the_root_of_the_final_state():
    records = (
        _two_nodes_and_a_rel()
        + [
            mark(2, "node", "a", "prop:k"),
            mark(2, "rel", "7", "qual:w", prior="1"),
            mark(3, "node", "b", ""),
            rec(4, "set_prop", "node", "a", "k", None, "v", flags=["prior_unreadable"]),
            mark(5, "rel", "7", "", prior=tuple_json("a", "R", "b")),
        ]
    )
    tracker = SR.StateRootTracker()
    state = GraphState()
    for r in records:
        tracker.apply(r)
        state.apply(r)
        assert tracker.root_hex() == SR.state_root_of(state)  # after every record, not only the last
    want = _ref_root({"a": ([], {"k": "v"}), "b": SR.UNREADABLE}, {("a", "R", "b", None): SR.UNREADABLE})
    assert tracker.root_hex() == want


# --------------------------------------------------------------------------- #
# streaming reconstruction and the report of what is unreadable
# --------------------------------------------------------------------------- #


def test_a_streamed_reconstruction_yields_unreadable_nodes_and_relationships_too():
    records = [mark(1, "node", "n"), mark(1, "rel", tuple_json("a", "R", "b"), "")]
    got = list(reconstruct(iter(records), bound=None, stream=True))
    kinds = sorted((k, getattr(ent, "unreadable", False)) for k, _id, ent in got)
    assert kinds == [("node", True), ("rel", True)]


def test_the_reconstruction_lists_the_unreadable_items_it_holds():
    st = replay(
        _two_nodes_and_a_rel()
        + [
            mark(2, "node", "a", "prop:k"),
            mark(2, "node", "b", "labels"),
            mark(2, "rel", "7", "qual:w", prior="1"),
            mark(3, "node", "z", ""),
            mark(3, "rel", tuple_json("x", "Q", "y"), ""),
        ]
    )
    assert st.unreadable_items() == [
        ("node", "a", "prop:k"),
        ("node", "b", "labels"),
        ("node", "z", ""),
        ("rel", tuple_json("a", "R", "b"), "qual:w"),
        ("rel", tuple_json("x", "Q", "y"), ""),
    ]
    assert GraphState().unreadable_items() == []


# --------------------------------------------------------------------------- #
# diff against the empty graph (the spec's independent test) and between states
# --------------------------------------------------------------------------- #


def test_a_diff_against_the_empty_graph_shows_four_different_things():
    entries = {e.attr: e for e in compute_diff(the_four_items()).entries if e.attr.startswith("prop:")}
    assert entries["prop:value"].after == "x"
    assert entries["prop:empty"].after == "" and entries["prop:empty"].after is not UNREADABLE
    assert entries["prop:unreadable"].after is UNREADABLE and entries["prop:unreadable"].before is None
    assert "prop:gone" not in entries


def test_a_value_that_became_unreadable_diffs_as_unreadable_not_missing_and_not_changed_to_empty():
    d = compute_diff([mark(2, "node", "n", "prop:k", prior="old")])
    (e,) = d.entries
    assert (e.entity_kind, e.entity_id, e.attr) == ("node", "n", "prop:k")
    assert e.before == "old" and e.after is UNREADABLE


def test_an_unreadable_item_that_was_resolved_diffs_with_what_it_resolved_to():
    (e,) = compute_diff(
        [rec(3, "set_prop", "node", "n", "k", None, "v", flags=["prior_unreadable"])]
    ).entries
    assert e.before is UNREADABLE and e.after == "v"
    (e,) = compute_diff(
        [rec(3, "remove_prop", "node", "n", "k", None, None, flags=["prior_unreadable"])]
    ).entries
    assert e.before is UNREADABLE and e.after is None


def test_a_diff_entry_with_an_unreadable_side_inverts_and_serializes_as_a_marker_not_text():
    e = DiffEntry("node", "n", "prop:k", "old", UNREADABLE)
    inv = e.inverse()
    assert inv.before is UNREADABLE and inv.after == "old"
    wire = json.loads(json.dumps(e.to_wire()))
    assert wire["after"] == {"unreadable": True} and wire["before"] == "old"
    assert DiffEntry("node", "n", "prop:k", "", "").to_wire()["after"] == ""


def test_a_whole_node_that_became_unreadable_diffs_at_its_existence():
    (e,) = compute_diff([mark(2, "node", "n", "", prior="{}")]).entries
    assert e.attr == "" and e.after is UNREADABLE and e.before == "{}"


# --------------------------------------------------------------------------- #
# compare: the store against the replay, with "unreadable" taken into account (FR-016)
# --------------------------------------------------------------------------- #


def _live(nodes=None, rels=None) -> GraphState:
    st = GraphState()
    for nid, (labels, props) in (nodes or {}).items():
        st.nodes[nid] = NodeState(set(labels), dict(props))
    for sid, s in (rels or {}).items():
        st.statements[sid] = s
        st._stmt_by_tuple[s.tuple] = sid
    return st


def test_an_unreadable_property_that_the_live_view_shows_as_absent_is_equal():
    replayed = replay([rec(1, "create_node", "node", "n"), mark(1, "node", "n", "prop:k")])
    entries, cls = compare(replayed, _live({"n": ([], {})}))
    assert entries == [] and cls is None


def test_a_live_value_where_the_ledger_says_unreadable_is_a_divergence_naming_both():
    replayed = replay([rec(1, "create_node", "node", "n"), mark(1, "node", "n", "prop:k")])
    entries, cls = compare(replayed, _live({"n": ([], {"k": "v"})}))
    assert [(e.attr, e.before, e.after) for e in entries] == [("prop:k", UNREADABLE, "v")]
    assert cls == "unrecorded_writes"


def test_an_unreadable_node_is_equal_to_an_absent_one_and_a_divergence_from_a_live_one():
    replayed = replay([mark(1, "node", "n")])
    assert compare(replayed, GraphState())[0] == []
    entries, _ = compare(replayed, _live({"n": ([], {})}))
    assert [(e.attr, e.before, e.after) for e in entries] == [("", UNREADABLE, "")]


def test_an_unreadable_label_set_is_equal_to_no_live_labels_and_a_divergence_from_live_ones():
    replayed = replay([rec(1, "create_node", "node", "n"), mark(1, "node", "n", "labels")])
    assert compare(replayed, _live({"n": ([], {})}))[0] == []
    entries, _ = compare(replayed, _live({"n": (["L"], {})}))
    assert [e.attr for e in entries] == ["label:L"]


def test_an_unreadable_relationship_and_qualifier_are_equal_to_absent_and_a_divergence_from_live():
    base = _two_nodes_and_a_rel()
    replayed = replay(base[:3] + [mark(2, "rel", "7", "qual:w", prior=None)])
    live = _live(
        {"a": ([], {}), "b": ([], {})}, {"x": StmtState("a", "R", "b", None, {})}
    )
    assert compare(replayed, live)[0] == []
    live2 = _live(
        {"a": ([], {}), "b": ([], {})}, {"x": StmtState("a", "R", "b", None, {"w": "9"})}
    )
    entries, _ = compare(replayed, live2)
    assert [(e.attr, e.before, e.after) for e in entries] == [("qual:w", UNREADABLE, "9")]
    gone = replay(base[:2] + [mark(2, "rel", tuple_json("a", "R", "b"), "")])
    live3 = _live({"a": ([], {}), "b": ([], {})})
    assert compare(gone, live3)[0] == []
    entries, _ = compare(gone, live2)
    assert entries and entries[0].before is UNREADABLE


def test_adopting_a_live_value_over_an_unreadable_item_names_it_as_resolved():
    from iris_vector_graph.ledger.replay import _adoption_items

    replayed = replay([rec(1, "create_node", "node", "n"), mark(1, "node", "n", "prop:k")])
    entries, _ = compare(replayed, _live({"n": ([], {"k": "v"})}))
    (item,) = _adoption_items(entries, replayed)
    assert item["op"] == "set_prop" and item["new"] == "v" and item["prior"] is None
    assert item["prior_unreadable"] is True
    json.dumps(item)  # an adoption item is JSON: no marker object may leak into it
