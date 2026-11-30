"""Spec 265 edge case: a node marked unreadable that also holds state (specs/265-graph-version-control/
plan-unreadable-with-state.md).

No IRIS. The rule under test, from the plan: a property set, a label add and a relationship created on an unreadable
node are recorded and kept and the node stays unreadable; an upsert (``create_node`` flagged ``prior_unreadable``) ends
the flag and keeps what was recorded; a node that is unreadable and holds something hashes as
``interior({"l", "p", "u": unreadable})``, one that holds nothing as the ``unreadable`` leaf. The roots are the
hand-computed constants of tests/unit/test_480_state_root_oracle.py (vectors 12 and 13), never IVG's own output.
"""

import json

import pytest

from iris_vector_graph.ledger import state_root as SR
from iris_vector_graph.ledger.export import export_ndjson
from iris_vector_graph.ledger.replay import (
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

# vectors 12 and 13 of docs/ledger-state-root.md, worked out by hand (tests/unit/test_480_state_root_oracle.py)
V12 = "39c431e40e3bf516dbc94e4aeb39473342a63a4b4d2a3409fd7906e17a510ee4"  # a: unreadable [L] {k: "v"}
V13 = "3787c31d83ca3e4c9b10d2c1157393a2b79f3a415cac3fbda0fc3034bd484197"  # a: unreadable [] {k: ""}
V8 = "17220dec0647c64bc1e1332dc802a3a7c3efb4549438dce5c0a6ad955bae62a7"  # a: unreadable, nothing known
BARE = "8881e9fd8b066e7c81a7f86c49bc3f6d81a24eed1f587a085edac43f8da0ec93"  # a: [] {}

_ORD = [0]


def rec(seq, op, kind, eid, attr="", prior=None, new=None, graph=None, flags=()):
    _ORD[0] += 1
    return MutationRecord(seq, _ORD[0], op, kind, eid, attr, prior, new, graph, list(flags))


def mark(seq, eid="a", attr=""):
    new = json.dumps({"detail": None, "reason": "timeout"}, sort_keys=True, separators=(",", ":"))
    return rec(seq, "mark_unreadable", "node", eid, attr, None, new)


def replay(records) -> GraphState:
    return reconstruct(iter(records), bound=None, stream=False)


def tuple_json(s, p, o, g=None):
    return json.dumps({"graph": g, "o": o, "p": p, "s": s}, sort_keys=True, separators=(",", ":"))


def tracked_root(records):
    tr = SR.StateRootTracker()
    for r in records:
        tr.apply(r)
    return tr.root_hex()


UNREAD_THEN_SET = [
    mark(1),
    rec(2, "set_prop", "node", "a", "k", None, "v"),
    rec(2, "add_label", "node", "a", "L", None, ""),
]


# --------------------------------------------------------------------------- #
# the replay
# --------------------------------------------------------------------------- #


def test_a_property_set_on_an_unreadable_node_is_kept_and_the_node_stays_unreadable():
    n = replay([mark(1), rec(2, "set_prop", "node", "a", "k", None, "v")]).nodes["a"]
    assert (n.unreadable, n.props, n.labels) == (True, {"k": "v"}, set())


def test_a_label_added_to_an_unreadable_node_is_kept_and_the_node_stays_unreadable():
    n = replay([mark(1), rec(2, "add_label", "node", "a", "L", None, "")]).nodes["a"]
    assert (n.unreadable, n.props, n.labels) == (True, {}, {"L"})


def test_a_property_removed_from_an_unreadable_node_that_holds_it_is_gone():
    n = replay(
        [
            mark(1),
            rec(2, "set_prop", "node", "a", "k", None, "v"),
            rec(2, "set_prop", "node", "a", "j", None, "w"),
            rec(3, "remove_prop", "node", "a", "k", "v", None),
        ]
    ).nodes["a"]
    assert (n.unreadable, n.props) == (True, {"j": "w"})


def test_marking_a_node_that_held_state_unreadable_discards_it_and_state_set_after_is_the_new_state():
    st = replay(
        [
            rec(1, "create_node", "node", "a", "", None, ""),
            rec(1, "set_prop", "node", "a", "old", None, "x"),
            mark(2),
            rec(3, "set_prop", "node", "a", "k", None, "v"),
        ]
    )
    assert (st.nodes["a"].unreadable, st.nodes["a"].props) == (True, {"k": "v"})


def test_marking_a_property_unreadable_on_an_unreadable_node_changes_nothing_the_node_covers_it():
    n = replay(UNREAD_THEN_SET + [mark(3, "a", "prop:k"), mark(3, "a", "labels")]).nodes["a"]
    assert (n.unreadable, n.props, n.labels, n.labels_unreadable) == (True, {"k": "v"}, {"L"}, False)


def test_an_upsert_ends_the_unreadable_state_and_keeps_what_was_recorded():
    st = replay(
        UNREAD_THEN_SET + [rec(3, "create_node", "node", "a", "", None, "", flags=["prior_unreadable"])]
    )
    n = st.nodes["a"]
    assert (n.unreadable, n.props, n.labels) == (False, {"k": "v"}, {"L"})


def test_an_upsert_that_sets_a_recorded_property_overwrites_it_and_leaves_the_others():
    st = replay(
        UNREAD_THEN_SET
        + [
            rec(2, "set_prop", "node", "a", "j", None, "w"),
            rec(3, "create_node", "node", "a", "", None, "", flags=["prior_unreadable"]),
            rec(3, "set_prop", "node", "a", "k", "v", "v2"),
        ]
    )
    assert (st.nodes["a"].unreadable, st.nodes["a"].props) == (False, {"k": "v2", "j": "w"})


def test_deleting_an_unreadable_node_that_holds_state_makes_it_absent():
    st = replay(UNREAD_THEN_SET + [rec(3, "delete_node", "node", "a", "", None, None, flags=["prior_unreadable"])])
    assert "a" not in st.nodes


def test_a_relationship_may_be_created_with_an_unreadable_endpoint_and_the_endpoint_stays_unreadable():
    st = replay([mark(1, "b"), rec(2, "create_rel", "rel", "1", "", None, tuple_json("a", "R", "b"))])
    assert st.nodes["b"].unreadable and [s.tuple for s in st.statements.values()] == [("a", "R", "b", None)]


def test_the_unreadable_items_still_list_the_node_whatever_it_holds():
    assert replay(UNREAD_THEN_SET).unreadable_items() == [("node", "a", "")]


# --------------------------------------------------------------------------- #
# the state root
# --------------------------------------------------------------------------- #


def test_an_unreadable_node_that_holds_a_label_and_a_property_has_the_hand_computed_root():
    st = replay(UNREAD_THEN_SET)
    assert SR.state_root_of(st) == V12
    assert tracked_root(UNREAD_THEN_SET) == V12


def test_an_unreadable_node_that_holds_the_empty_string_is_not_the_node_that_holds_nothing():
    records = [mark(1), rec(2, "set_prop", "node", "a", "k", None, "")]
    assert SR.state_root_of(replay(records)) == V13 != V8
    assert tracked_root(records) == V13


def test_an_unreadable_node_that_holds_nothing_is_still_the_unreadable_leaf_of_vector_8():
    assert SR.state_root_of(replay([mark(1)])) == V8
    assert tracked_root([mark(1)]) == V8


def test_the_root_depends_on_the_state_and_not_on_the_order_the_records_came_in_after_the_mark():
    a = [mark(1), rec(2, "set_prop", "node", "a", "k", None, "v"), rec(2, "add_label", "node", "a", "L", None, "")]
    b = [mark(1), rec(2, "add_label", "node", "a", "L", None, ""), rec(2, "set_prop", "node", "a", "k", None, "v")]
    assert SR.state_root_of(replay(a)) == SR.state_root_of(replay(b)) == V12


def test_a_property_set_before_the_mark_is_not_state_a_property_set_after_it_is():
    before = [rec(1, "create_node", "node", "a", "", None, ""), rec(1, "set_prop", "node", "a", "k", None, "v"), mark(2)]
    assert SR.state_root_of(replay(before)) == V8  # the mark took what was known
    assert SR.state_root_of(replay([mark(1), rec(2, "set_prop", "node", "a", "k", None, "v")])) != V8


def test_the_root_after_the_upsert_is_the_root_of_a_readable_node_with_that_state():
    st = replay(UNREAD_THEN_SET + [rec(3, "create_node", "node", "a", "", None, "", flags=["prior_unreadable"])])
    assert SR.state_root_of(st) == _ref_root({"a": (["L"], {"k": "v"})}, {})


def test_the_reference_implementation_agrees_on_the_new_shape():
    assert _ref_root({"a": (["L"], {"k": "v"}, UNREADABLE)}, {}) == V12
    assert SR.state_root_hex({"a": (["L"], {"k": "v"}, UNREADABLE)}, {}) == V12


def test_the_new_shape_differs_from_every_neighbour():
    roots = {
        V12,
        V8,
        BARE,
        _ref_root({"a": (["L"], {"k": "v"})}, {}),  # the same state, readable
        _ref_root({"a": (["L"], {"k": SR.UNREADABLE})}, {}),  # the property could not be read
        _ref_root({"a": (SR.UNREADABLE, {"k": "v"})}, {}),  # the label set could not be read
    }
    assert len(roots) == 6


# --------------------------------------------------------------------------- #
# the export
# --------------------------------------------------------------------------- #


def test_an_unreadable_node_that_holds_state_exports_it_on_its_unreadable_line(tmp_path):
    path = tmp_path / "e.ndjson"
    export_ndjson(replay(UNREAD_THEN_SET), str(path))
    lines = [json.loads(x) for x in path.read_text().splitlines()]
    assert lines[0]["version"] == 2
    assert lines[1] == {"id": "a", "labels": ["L"], "props": {"k": "v"}, "type": "node", "unreadable": True}
    assert SR.state_root_from_export(str(path)) == V12


def test_an_unreadable_node_that_holds_nothing_exports_the_line_it_always_did(tmp_path):
    path = tmp_path / "e.ndjson"
    export_ndjson(replay([mark(1)]), str(path))
    assert path.read_text().splitlines()[1] == '{"id":"a","type":"node","unreadable":true}'
    assert SR.state_root_from_export(str(path)) == V8


def test_a_relationship_line_marked_unreadable_still_holds_no_qualifiers(tmp_path):
    path = tmp_path / "e.ndjson"
    path.write_text(
        '{"format":"ivg-ledger-export","type":"header","version":2}\n'
        '{"graph":null,"o":"b","p":"R","quals":{"k":"v"},"s":"a","type":"rel","unreadable":true}\n'
    )
    with pytest.raises(ValueError, match="unreadable rel line holds no quals"):
        SR.state_root_from_export(str(path))


# --------------------------------------------------------------------------- #
# verify: the tables against the replay
# --------------------------------------------------------------------------- #


def _live(nodes=None, rels=None) -> GraphState:
    st = GraphState()
    for nid, (labels, props) in (nodes or {}).items():
        st.nodes[nid] = NodeState(set(labels), dict(props))
    for sid, s in (rels or {}).items():
        st.statements[sid] = s
        st._stmt_by_tuple[s.tuple] = sid
    return st


def test_the_tables_that_hold_the_known_state_of_an_unreadable_node_are_equal_to_the_replay():
    assert compare(replay(UNREAD_THEN_SET), _live({"a": (["L"], {"k": "v"})}))[0] == []


def test_the_tables_that_lack_a_known_property_of_an_unreadable_node_differ():
    entries, cls = compare(replay(UNREAD_THEN_SET), _live({"a": (["L"], {})}))
    assert [(e.attr, e.before, e.after) for e in entries] == [("prop:k", "v", None)]
    assert cls == "unrecorded_writes"


def test_the_tables_that_hold_a_different_value_for_a_known_property_differ():
    entries, _ = compare(replay(UNREAD_THEN_SET), _live({"a": (["L"], {"k": "w"})}))
    assert [(e.attr, e.before, e.after) for e in entries] == [("prop:k", "v", "w")]


def test_an_unreadable_node_with_known_state_and_no_row_is_a_missing_node():
    entries, _ = compare(replay(UNREAD_THEN_SET), GraphState())
    assert [(e.attr, e.before, e.after) for e in entries] == [("", "", None)]


def test_a_bare_row_where_the_ledger_says_unreadable_and_nothing_known_is_still_a_divergence():
    entries, _ = compare(replay([mark(1)]), _live({"a": ([], {})}))
    assert [(e.attr, e.before, e.after) for e in entries] == [("", UNREADABLE, "")]


def test_a_bare_row_that_is_the_endpoint_of_a_live_relationship_is_what_the_tables_need_and_is_equal():
    replayed = replay([mark(1, "b"), rec(2, "create_rel", "rel", "1", "", None, tuple_json("a", "R", "b"))])
    live = _live({"a": ([], {}), "b": ([], {})}, {"1": StmtState("a", "R", "b", None)})
    live.nodes["a"] = NodeState()
    # the ledger knows "a" is a node only through the relationship's replay; give it the node it was created with
    replayed.nodes["a"] = NodeState()
    assert compare(replayed, live)[0] == []


# --------------------------------------------------------------------------- #
# the diff
# --------------------------------------------------------------------------- #


def _entries(records):
    return [(e.attr, e.before, e.after) for e in compute_diff(records).entries]


def test_a_diff_of_the_marking_and_the_writes_after_it_says_unreadable_then_the_values():
    assert _entries(UNREAD_THEN_SET) == [("", None, UNREADABLE), ("label:L", None, ""), ("prop:k", None, "v")]


def test_a_diff_that_covers_the_upsert_too_lists_the_node_with_what_it_kept():
    resolved = UNREAD_THEN_SET + [rec(3, "create_node", "node", "a", "", None, "", flags=["prior_unreadable"])]
    # the range starts before the mark, where the node was not known: one added node, with what it kept
    assert _entries(resolved) == [("", None, ""), ("label:L", None, ""), ("prop:k", None, "v")]


def test_a_diff_of_the_upsert_alone_after_a_node_the_range_did_not_see_marked_is_one_change_of_the_node():
    # the node was marked before the range: its state at the range's start is unknown to the diff
    assert _entries([rec(3, "set_prop", "node", "a", "k", None, "v")]) == [("prop:k", None, "v")]
