"""Spec 265 story 4 (IVG 4.8.0): what changed between two revisions, in review terms.

No IRIS. Records are built by hand in the shape the server writes them. The answers are written by hand from the
history each test builds (a worked example on paper first), or computed by an independent oracle that keeps its own
model of the graph and its own snapshot after every revision: the oracle never replays the records and never calls
`compute_diff`, so a report that disagrees with it is the report's fault.

Terms (spec 265): a change is `added` (absent -> value), `changed` (value -> value), `missing` (value -> absent),
`unreadable` (value or absent -> could not be read) or `resolved` (could not be read -> value or absent).
"""

import copy
import json
import random
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.ledger import client as CL
from iris_vector_graph.ledger import replay as R
from iris_vector_graph.ledger.diff_report import GROUPS, DiffReport, classify
from iris_vector_graph.ledger.errors import RedactionInProgressError, UnknownRevisionError
from iris_vector_graph.ledger.replay import DiffEntry, MutationRecord, compute_diff
from iris_vector_graph.ledger.state_root import UNREADABLE

_ORD = [0]


def rec(seq, op, kind, eid, attr="", prior=None, new=None, graph=None, flags=()):
    _ORD[0] += 1
    return MutationRecord(seq, _ORD[0], op, kind, eid, attr, prior, new, graph, list(flags))


def reason_json(reason="timeout"):
    return json.dumps({"detail": None, "reason": reason}, sort_keys=True, separators=(",", ":"))


def mark(seq, kind, eid, attr="", prior=None, graph=None):
    return rec(seq, "mark_unreadable", kind, eid, attr, prior, reason_json(), graph)


def tj(s, p, o, g=None):
    """A relationship's tuple as the canonical JSON the ledger uses."""
    return json.dumps({"graph": g, "o": o, "p": p, "s": s}, sort_keys=True, separators=(",", ":"))


def report(records, a="A", b="B"):
    return DiffReport.from_diff(compute_diff(records), a, b)


def keyed(entries):
    """(kind, id, attr, before, after) per entry: what a reviewer reads."""
    return [(e.entity_kind, e.entity_id, e.attr, e.before, e.after) for e in entries]


# --------------------------------------------------------------------------- #
# one revision range worked out by hand
# --------------------------------------------------------------------------- #

R1 = tj("a", "KNOWS", "b")
R2 = tj("a", "KNOWS", "d")


def history():
    """Revisions 1 (the starting state) and 2 (the change under review), as records.

    State at revision 1: node a with label L and properties k=old, gone=g, wu=w and ur (could not be read); nodes b, c
    and e (e has p=1); relationship 11 a-KNOWS->b with qualifier w=1.
    """
    return [
        rec(1, "create_node", "node", "a", "", None, ""),
        rec(1, "add_label", "node", "a", "L", None, ""),
        rec(1, "set_prop", "node", "a", "k", None, "old"),
        rec(1, "set_prop", "node", "a", "gone", None, "g"),
        rec(1, "set_prop", "node", "a", "wu", None, "w"),
        rec(1, "set_prop", "node", "a", "ur", None, "x"),
        mark(1, "node", "a", "prop:ur", prior="x"),
        rec(1, "create_node", "node", "b", "", None, ""),
        rec(1, "create_node", "node", "c", "", None, ""),
        rec(1, "create_node", "node", "e", "", None, ""),
        rec(1, "set_prop", "node", "e", "p", None, "1"),
        rec(1, "create_rel", "rel", "11", "", None, R1),
        rec(1, "set_qual", "rel", "11", "w", None, "1"),
        # revision 2
        rec(2, "set_prop", "node", "a", "k", "old", "new"),  # changed
        rec(2, "remove_prop", "node", "a", "gone", "g", None),  # missing
        rec(2, "set_prop", "node", "a", "fresh", None, "f"),  # added
        mark(2, "node", "a", "prop:wu", prior="w"),  # unreadable
        rec(2, "set_prop", "node", "a", "ur", None, "res", flags=["prior_unreadable"]),  # resolved
        rec(2, "delete_node", "node", "c", "", "", None),  # missing
        rec(2, "create_node", "node", "d", "", None, ""),  # added
        rec(
            2, "delete_node", "node", "e", "", "", None
        ),  # deleted and created again: missing and added
        rec(2, "create_node", "node", "e", "", None, ""),
        rec(2, "set_prop", "node", "e", "p", None, "1"),
        rec(2, "set_qual", "rel", "11", "w", "1", "2"),  # changed
        rec(2, "create_rel", "rel", "12", "", None, R2),  # added
    ]


def rev2(records=None):
    return [r for r in (records or history()) if r.seq == 2]


def test_a_known_range_comes_out_in_the_five_groups_worked_out_by_hand():
    rep = report(rev2())
    assert keyed(rep.added) == [
        ("node", "a", "prop:fresh", None, "f"),
        ("node", "d", "", None, ""),
        ("node", "e", "", None, ""),
        ("node", "e", "prop:p", None, "1"),
        ("rel", "12", "", None, R2),
    ]
    assert keyed(rep.changed) == [
        ("node", "a", "prop:k", "old", "new"),
        ("rel", "11", "qual:w", "1", "2"),
    ]
    assert keyed(rep.missing) == [
        ("node", "a", "prop:gone", "g", None),
        ("node", "c", "", "", None),
        ("node", "e", "", "", None),
    ]
    assert keyed(rep.unreadable) == [("node", "a", "prop:wu", "w", UNREADABLE)]
    assert keyed(rep.resolved) == [("node", "a", "prop:ur", UNREADABLE, "res")]
    assert (rep.from_revision, rep.to_revision, rep.redacted) == ("A", "B", 0)


def test_every_net_change_is_in_exactly_one_group_and_the_groups_are_the_five_names():
    rep = report(rev2())
    assert GROUPS == ("added", "changed", "missing", "unreadable", "resolved")
    d = compute_diff(rev2())
    flat = [e for g in GROUPS for e in getattr(rep, g)]
    assert sorted(map(id, flat)) == sorted(map(id, rep.entries()))
    assert len(flat) == len(d.entries) == len(rep) == 12
    assert sorted(keyed(flat), key=repr) == sorted(keyed(d.entries), key=repr)
    for g in GROUPS:
        assert all(classify(e) == g for e in getattr(rep, g))


def test_each_group_is_in_the_diffs_total_order():
    for g in GROUPS:
        entries = getattr(report(rev2()), g)
        assert list(entries) == sorted(entries, key=R._sort_key)


def test_a_node_deleted_and_created_again_is_missing_and_added_never_changed():
    rep = report(
        [
            rec(2, "delete_node", "node", "e", "", "", None),
            rec(2, "create_node", "node", "e", "", None, ""),
            rec(2, "set_prop", "node", "e", "p", None, "1"),
        ]
    )
    assert keyed(rep.missing) == [("node", "e", "", "", None)]
    assert keyed(rep.added) == [("node", "e", "", None, ""), ("node", "e", "prop:p", None, "1")]
    assert rep.changed == () and rep.unreadable == () and rep.resolved == ()


# --------------------------------------------------------------------------- #
# the pair in both directions, the same revision, the same pair twice
# --------------------------------------------------------------------------- #


def test_the_reverse_report_swaps_the_groups_and_the_sides():
    fwd = report(rev2(), "A", "B")
    back = DiffReport.from_diff(compute_diff(rev2()).inverse(), "B", "A")
    assert keyed(back.added) == keyed(sorted((e.inverse() for e in fwd.missing), key=R._sort_key))
    assert keyed(back.missing) == keyed(sorted((e.inverse() for e in fwd.added), key=R._sort_key))
    assert keyed(back.changed) == keyed(sorted((e.inverse() for e in fwd.changed), key=R._sort_key))
    assert keyed(back.resolved) == keyed(
        sorted((e.inverse() for e in fwd.unreadable), key=R._sort_key)
    )
    assert keyed(back.unreadable) == keyed(
        sorted((e.inverse() for e in fwd.resolved), key=R._sort_key)
    )
    assert (back.from_revision, back.to_revision) == ("B", "A")
    # by hand, three of them
    assert ("node", "a", "prop:k", "new", "old") in keyed(back.changed)
    assert ("node", "a", "prop:wu", UNREADABLE, "w") in keyed(back.resolved)
    assert ("node", "a", "prop:ur", "res", UNREADABLE) in keyed(back.unreadable)
    assert ("node", "c", "", None, "") in keyed(back.added)


def test_inverse_is_the_report_of_the_pair_the_other_way_and_inverts_back():
    fwd = report(rev2(), "A", "B")
    back = fwd.inverse()
    assert back == DiffReport.from_diff(compute_diff(rev2()).inverse(), "B", "A")
    assert back.inverse() == fwd


def test_the_report_of_a_revision_against_itself_is_empty_in_every_group():
    rep = DiffReport.from_diff(compute_diff([]), "R", "R")
    assert all(getattr(rep, g) == () for g in GROUPS) and len(rep) == 0 and rep.redacted == 0
    assert rep.to_wire()["counts"] == {g: 0 for g in GROUPS}


def test_the_same_pair_twice_is_byte_identical_whatever_the_dict_order():
    a, b = report(rev2()), report(list(rev2()))
    assert a.to_json() == b.to_json() and isinstance(a.to_json(), str)
    assert a.to_json() == json.dumps(
        json.loads(a.to_json()), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    assert a.to_json().encode("utf-8") == b.to_json().encode("utf-8")
    assert a.to_text() == b.to_text()


# --------------------------------------------------------------------------- #
# a relationship entry is readable without parsing before and after
# --------------------------------------------------------------------------- #


def test_a_relationship_entry_carries_its_tuple_in_every_group_it_can_land_in():
    recs = [
        rec(2, "create_rel", "rel", "12", "", None, R2),  # added
        rec(2, "delete_rel", "rel", "11", "", R1, None),  # missing
        mark(
            2, "rel", "13", "", prior=tj("x", "P", "y")
        ),  # unreadable (a statement that was there)
        rec(
            2,
            "create_rel",
            "rel",
            "14",
            "",
            None,
            tj("m", "Q", "n", "g1"),
            flags=["prior_unreadable"],
        ),  # resolved
    ]
    rep = report(recs)
    assert [e.rel_info for e in rep.added] == [{"graph": None, "o": "d", "p": "KNOWS", "s": "a"}]
    assert [e.rel_info for e in rep.missing] == [{"graph": None, "o": "b", "p": "KNOWS", "s": "a"}]
    assert [e.rel_info for e in rep.unreadable] == [{"graph": None, "o": "y", "p": "P", "s": "x"}]
    assert [e.rel_info for e in rep.resolved] == [{"graph": "g1", "o": "n", "p": "Q", "s": "m"}]
    wire = rep.to_wire()
    assert wire["added"][0]["rel_info"] == {"graph": None, "o": "d", "p": "KNOWS", "s": "a"}
    assert wire["unreadable"][0]["rel_info"]["s"] == "x"
    # a node entry has none
    node_rep = report([rec(2, "create_node", "node", "n", "", None, "")])
    assert node_rep.added[0].rel_info is None and "rel_info" not in node_rep.to_wire()["added"][0]


def test_a_relationship_that_was_never_seen_and_could_not_be_read_names_itself_by_its_tuple():
    t = tj("p", "Q", "r")
    rep = report([mark(2, "rel", t, "", prior=None)])
    (e,) = rep.unreadable
    assert e.rel_info == {"graph": None, "o": "r", "p": "Q", "s": "p"}


# --------------------------------------------------------------------------- #
# unreadable and resolved (story 2 scenarios 3 and 4), at the level of the report
# --------------------------------------------------------------------------- #


def test_a_value_that_became_unreadable_is_unreadable_not_missing_and_not_changed_to_empty():
    rep = report([mark(2, "node", "n", "prop:k", prior="old")])
    assert keyed(rep.unreadable) == [("node", "n", "prop:k", "old", UNREADABLE)]
    assert rep.missing == () and rep.changed == () and rep.added == ()


def test_an_absent_item_that_became_unreadable_is_unreadable_too():
    rep = report([mark(2, "node", "n", "prop:k", prior=None)])
    assert keyed(rep.unreadable) == [("node", "n", "prop:k", None, UNREADABLE)]


def test_an_unreadable_item_resolved_to_a_value_or_to_absence_says_which():
    rep = report(
        [
            rec(2, "set_prop", "node", "n", "k", None, "v", flags=["prior_unreadable"]),
            rec(2, "set_prop", "node", "n", "e", None, "", flags=["prior_unreadable"]),
            rec(2, "remove_prop", "node", "n", "z", None, None, flags=["prior_unreadable"]),
        ]
    )
    assert keyed(rep.resolved) == [
        ("node", "n", "prop:e", UNREADABLE, ""),
        ("node", "n", "prop:k", UNREADABLE, "v"),
        ("node", "n", "prop:z", UNREADABLE, None),
    ]
    assert rep.changed == () and rep.added == () and rep.missing == ()


def test_a_whole_node_that_became_unreadable_and_one_that_was_resolved_by_being_created_again():
    rep = report([mark(2, "node", "n", "", prior="")])
    assert keyed(rep.unreadable) == [("node", "n", "", "", UNREADABLE)]
    rep = report([rec(2, "create_node", "node", "n", "", None, "", flags=["prior_unreadable"])])
    assert keyed(rep.resolved) == [("node", "n", "", UNREADABLE, "")]


def test_an_unreadable_node_created_again_and_then_deleted_is_resolved_to_absent():
    rep = report(
        [
            rec(2, "create_node", "node", "n", "", None, "", flags=["prior_unreadable"]),
            rec(3, "delete_node", "node", "n", "", '{"labels":[],"props":{}}', None),
        ]
    )
    assert keyed(rep.resolved) == [("node", "n", "", UNREADABLE, None)] and len(rep) == 1
    # and a relationship, by the same rule
    rep = report(
        [
            rec(2, "create_rel", "rel", "7", "", None, tj("a", "P", "b"), flags=["prior_unreadable"]),
            rec(3, "delete_rel", "rel", "7", "", tj("a", "P", "b"), None),
        ]
    )
    assert keyed(rep.resolved) == [("rel", "7", "", UNREADABLE, None)] and len(rep) == 1
    # created and deleted inside the range with nothing unreadable before: no trace
    gone = [rec(2, "create_node", "node", "n", "", None, ""), rec(3, "delete_node", "node", "n", "", "", None)]
    assert len(report(gone)) == 0


def test_an_item_unreadable_at_both_ends_is_not_a_change_and_is_in_no_group():
    # unreadable before the range (the record that resolves it says so), unreadable again by its end
    rep = report(
        [
            rec(2, "set_prop", "node", "n", "k", None, "v", flags=["prior_unreadable"]),
            mark(2, "node", "n", "prop:k", prior="v"),
        ]
    )
    assert len(rep) == 0
    # a node unreadable before, created again and marked again: unreadable at both ends too
    rep = report(
        [
            rec(2, "create_node", "node", "n", "", None, "", flags=["prior_unreadable"]),
            mark(2, "node", "n", "", prior=""),
        ]
    )
    assert len(rep) == 0


def test_a_value_made_unreadable_and_set_again_in_one_range_is_changed():
    rep = report(
        [
            mark(2, "node", "n", "prop:k", prior="v1"),
            rec(3, "set_prop", "node", "n", "k", None, "v2", flags=["prior_unreadable"]),
        ]
    )
    assert keyed(rep.changed) == [("node", "n", "prop:k", "v1", "v2")]
    assert rep.unreadable == () and rep.resolved == ()


def test_the_empty_string_is_a_value_in_every_group():
    rep = report(
        [
            rec(2, "set_prop", "node", "n", "a", None, ""),  # added ""
            rec(2, "set_prop", "node", "n", "b", "x", ""),  # changed to ""
            rec(2, "set_prop", "node", "n", "c", "", None),  # missing from ""
        ]
    )
    assert keyed(rep.added) == [("node", "n", "prop:a", None, "")]
    assert keyed(rep.changed) == [("node", "n", "prop:b", "x", "")]
    assert keyed(rep.missing) == [("node", "n", "prop:c", "", None)]


def test_a_node_in_a_named_graph_keeps_its_graph_on_the_entry_and_in_the_wire():
    rep = report(
        [
            rec(2, "create_node", "node", "n", "", None, "", graph="g1"),
            rec(2, "create_node", "node", "n", "", None, ""),
        ]
    )
    assert sorted((e.graph for e in rep.added), key=str) == [None, "g1"]
    graphs = [w.get("graph") for w in rep.to_wire()["added"]]
    assert sorted(graphs, key=str) == [None, "g1"]


# --------------------------------------------------------------------------- #
# redaction
# --------------------------------------------------------------------------- #


def tomb(seq, ordinal):
    return MutationRecord(
        seq,
        ordinal,
        "redacted",
        "node",
        "",
        "",
        None,
        None,
        None,
        [],
        digest="ab" * 32,
        redacted_op="set_prop",
    )


def test_redacted_records_contribute_nothing_and_are_counted():
    recs = [rec(2, "set_prop", "node", "n", "k", None, "v"), tomb(2, 90), tomb(3, 91), tomb(3, 92)]
    rep = report(recs)
    assert keyed(rep.added) == [("node", "n", "prop:k", None, "v")]
    assert rep.redacted == 3 and len(rep) == 1
    assert rep.to_wire()["redacted"] == 3
    assert rep.inverse().redacted == 3
    assert "3 records redacted" in rep.to_text()


def test_a_range_with_no_redaction_says_zero_and_the_text_does_not_mention_it():
    rep = report(rev2())
    assert rep.redacted == 0 and rep.to_wire()["redacted"] == 0 and "redacted" not in rep.to_text()


def test_a_redaction_audit_record_is_not_a_redacted_record():
    recs = [rec(3, "redact", "revision", "1", "", None, "2", flags=["redaction"])]
    assert report(recs).redacted == 0


# --------------------------------------------------------------------------- #
# the shape on the wire and as text
# --------------------------------------------------------------------------- #


def test_the_wire_form_has_the_five_groups_their_counts_and_entries_in_the_diffs_own_wire_shape():
    rep = report(rev2())
    w = rep.to_wire()
    assert set(w) == {
        "from_revision",
        "to_revision",
        "redacted",
        "counts",
        "added",
        "changed",
        "missing",
        "unreadable",
        "resolved",
    }
    assert w["counts"] == {"added": 5, "changed": 2, "missing": 3, "unreadable": 1, "resolved": 1}
    assert w["unreadable"] == [
        {
            "entity_kind": "node",
            "entity_id": "a",
            "attr": "prop:wu",
            "before": "w",
            "after": {"unreadable": True},
        }
    ]
    assert w["resolved"][0]["before"] == {"unreadable": True} and w["resolved"][0]["after"] == "res"
    assert w["missing"][0]["after"] is None  # absent is null, never ""
    json.dumps(w)  # serializable


def test_the_diff_entry_wire_form_is_unchanged_by_the_report():
    e = DiffEntry("node", "n", "prop:k", "old", UNREADABLE)
    assert e.to_wire() == {
        "entity_kind": "node",
        "entity_id": "n",
        "attr": "prop:k",
        "before": "old",
        "after": {"unreadable": True},
    }
    report([mark(2, "node", "n", "prop:k", prior="old")])
    assert e.to_wire() == {
        "entity_kind": "node",
        "entity_id": "n",
        "attr": "prop:k",
        "before": "old",
        "after": {"unreadable": True},
    }


def test_the_text_reads_one_line_per_entry_with_the_group_the_entity_the_attribute_and_both_sides():
    lines = report(rev2()).to_text().splitlines()
    assert lines[0] == "A -> B: 5 added, 2 changed, 3 missing, 1 unreadable, 1 resolved"
    assert "changed    node a prop:k: 'old' -> 'new'" in lines
    assert "missing    node a prop:gone: 'g' -> (absent)" in lines
    assert "unreadable node a prop:wu: 'w' -> (could not be read)" in lines
    assert "resolved   node a prop:ur: (could not be read) -> 'res'" in lines
    assert "added      rel 12: (absent) -> a-[KNOWS]->d" in lines
    assert "added      node d: (absent) -> (exists)" in lines
    assert "missing    node c: (exists) -> (absent)" in lines
    # the empty string is shown as a value, not as nothing
    assert (
        "added      node n prop:a: (absent) -> ''"
        in report([rec(2, "set_prop", "node", "n", "a", None, "")]).to_text().splitlines()
    )


def test_classify_names_each_pair_of_sides():
    U = UNREADABLE
    table = {
        (None, "v"): "added",
        (None, ""): "added",
        ("v", "w"): "changed",
        ("", "v"): "changed",
        ("v", ""): "changed",
        ("v", None): "missing",
        ("", None): "missing",
        (None, U): "unreadable",
        ("v", U): "unreadable",
        ("", U): "unreadable",
        (U, "v"): "resolved",
        (U, ""): "resolved",
        (U, None): "resolved",
        (None, None): None,
        ("v", "v"): None,
        (U, U): None,
    }
    for (before, after), want in table.items():
        assert classify(DiffEntry("node", "n", "prop:k", before, after)) == want, (before, after)


# --------------------------------------------------------------------------- #
# the client: a report between two revisions by id
# --------------------------------------------------------------------------- #


class Server:
    """SeqOf for a fixed set of revision ids; an unknown id answers ok=false; nothing else is read."""

    def __init__(self, seqs, in_progress=False):
        self.seqs, self.in_progress, self.calls = seqs, in_progress, []

    def classMethodValue(self, cls, method, *args):
        self.calls.append((cls, method, args))
        if method == "InProgress":
            return json.dumps({"ok": True, "in_progress": self.in_progress, "started_ms": 1})
        if method == "SeqOf":
            if args[0] in self.seqs:
                return json.dumps({"ok": True, "seq": self.seqs[args[0]]})
            return json.dumps({"ok": False})
        return ""


def ledger(server):
    eng = MagicMock()
    eng._iris_obj.return_value = server
    eng._schema_prefix = "Graph_KG"
    return CL.GraphLedger(eng)


@pytest.fixture()
def feed(monkeypatch):
    """The ledger's record reader answers from a list of records, as the SQL reader does for (lo, hi)."""
    asked = []

    def fake(conn, schema, lo, hi):
        asked.append((lo, hi))
        return iter([r for r in history() if lo <= r.seq <= hi])

    monkeypatch.setattr(R, "iter_records_sql", fake)
    return asked


def test_diff_report_reads_the_records_after_the_older_revision_up_to_the_newer(feed):
    led = ledger(Server({"r1": 1, "r2": 2}))
    rep = led.diff_report("r1", "r2")
    assert feed == [(2, 2)]
    assert (rep.from_revision, rep.to_revision) == ("r1", "r2")
    assert keyed(rep.changed) == [
        ("node", "a", "prop:k", "old", "new"),
        ("rel", "11", "qual:w", "1", "2"),
    ]


def test_the_client_report_for_the_pair_the_other_way_is_the_inverse_of_the_first(feed):
    led = ledger(Server({"r1": 1, "r2": 2}))
    fwd = led.diff_report("r1", "r2")
    back = led.diff_report("r2", "r1")
    assert back == fwd.inverse()
    assert back.to_json() == fwd.inverse().to_json()
    assert keyed(back.missing)[:1] == [("node", "a", "prop:fresh", "f", None)]


def test_the_client_report_of_a_revision_against_itself_is_empty_and_reads_no_record(feed):
    rep = ledger(Server({"r2": 2})).diff_report("r2", "r2")
    assert len(rep) == 0 and feed == []


def test_the_client_report_equals_the_diff_it_is_a_view_over(feed):
    led = ledger(Server({"r1": 1, "r2": 2}))
    # grouped, not in the diff's flat order: the set of entries is what must match
    assert sorted(keyed(led.diff_report("r1", "r2").entries()), key=repr) == sorted(
        keyed(led.diff("r1", "r2").entries), key=repr
    )


@pytest.mark.parametrize("pair", [("nope", "r2"), ("r1", "nope")])
def test_an_unknown_revision_raises_the_named_error_naming_it_and_reads_no_record(feed, pair):
    led = ledger(Server({"r1": 1, "r2": 2}))
    with pytest.raises(UnknownRevisionError, match="nope"):
        led.diff_report(*pair)
    assert feed == []


def test_a_report_is_refused_while_a_redaction_runs_and_reads_no_record(feed):
    led = ledger(Server({"r1": 1, "r2": 2}, in_progress=True))
    with pytest.raises(RedactionInProgressError):
        led.diff_report("r1", "r2")
    assert feed == []


# --------------------------------------------------------------------------- #
# parity with an independent oracle: brute force over two snapshots of a model that never replays a record
# --------------------------------------------------------------------------- #


class Model:
    """A small graph and the records that built it, with a snapshot after every revision.

    The records carry the priors and flags the server writes (an operation on an unreadable item says so). The model
    is the answer: it is updated directly, never by replaying records.
    """

    NODES = ("n0", "n1", "n2", "n3")
    PROPS = ("p0", "p1", "p2")
    LABELS = ("L0", "L1")
    VALUES = ("", "x", "y")

    def __init__(self, rng):
        self.rng = rng
        self.nodes = {}  # id -> {"labels": set, "props": {k: str|UNREADABLE}}
        self.rels = {}  # sid -> {"t": (s, p, o), "quals": {k: str|UNREADABLE}}
        self.next_sid = 100
        self.records = []
        self.snaps = {0: self.snapshot()}
        self.deleted_at = {}  # node id -> [seq of each delete]

    def snapshot(self):
        return copy.deepcopy((self.nodes, self.rels))

    def _r(self, seq, *a, **kw):
        self.records.append(rec(seq, *a, **kw))

    def _attr_op(self, seq, kind, eid, bag, key, prefix, set_op, rm_op):
        """Set, remove or mark unreadable one property or qualifier of a live entity."""
        rng = self.rng
        cur = bag.get(key)
        flag = ["prior_unreadable"] if cur is UNREADABLE else []
        prior = None if cur is UNREADABLE else cur
        choice = rng.choice(["set", "set", "remove", "mark"])
        if choice == "set":
            v = rng.choice(self.VALUES)
            if cur == v:
                return
            self._r(seq, set_op, kind, eid, key, prior, v, flags=flag)
            bag[key] = v
        elif choice == "remove":
            if cur is None:
                return
            self._r(seq, rm_op, kind, eid, key, prior, None, flags=flag)
            del bag[key]
        else:
            if cur is UNREADABLE:
                return
            self._r(seq, "mark_unreadable", kind, eid, f"{prefix}:{key}", prior, reason_json())
            bag[key] = UNREADABLE

    def step(self, seq):
        rng = self.rng
        live = sorted(self.nodes)
        kind = rng.choice(
            ["create", "delete", "label", "prop", "prop", "relc", "reld", "qual", "qual"]
        )
        if kind == "create":
            free = [n for n in self.NODES if n not in self.nodes]
            if free:
                n = rng.choice(free)
                self._r(seq, "create_node", "node", n, "", None, "")
                self.nodes[n] = {"labels": set(), "props": {}}
        elif kind == "delete" and live:
            busy = {x for r in self.rels.values() for x in (r["t"][0], r["t"][2])}
            idle = [n for n in live if n not in busy]
            if idle:
                n = rng.choice(idle)
                self._r(seq, "delete_node", "node", n, "", "", None)
                del self.nodes[n]
                self.deleted_at.setdefault(n, []).append(seq)
        elif kind == "label" and live:
            n, lab = rng.choice(live), rng.choice(self.LABELS)
            if lab in self.nodes[n]["labels"]:
                self._r(seq, "remove_label", "node", n, lab, "", None)
                self.nodes[n]["labels"].discard(lab)
            else:
                self._r(seq, "add_label", "node", n, lab, None, "")
                self.nodes[n]["labels"].add(lab)
        elif kind == "prop" and live:
            n = rng.choice(live)
            self._attr_op(
                seq,
                "node",
                n,
                self.nodes[n]["props"],
                rng.choice(self.PROPS),
                "prop",
                "set_prop",
                "remove_prop",
            )
        elif kind == "relc" and len(live) >= 2:
            s, o = rng.choice(live), rng.choice(live)
            sid = str(self.next_sid)
            self.next_sid += 1
            self._r(seq, "create_rel", "rel", sid, "", None, tj(s, "R", o))
            self.rels[sid] = {"t": (s, "R", o), "quals": {}}
        elif kind == "reld" and self.rels:
            sid = rng.choice(sorted(self.rels))
            s, p, o = self.rels[sid]["t"]
            self._r(seq, "delete_rel", "rel", sid, "", tj(s, p, o), None)
            del self.rels[sid]
        elif kind == "qual" and self.rels:
            sid = rng.choice(sorted(self.rels))
            self._attr_op(
                seq,
                "rel",
                sid,
                self.rels[sid]["quals"],
                rng.choice(("q0", "q1")),
                "qual",
                "set_qual",
                "remove_qual",
            )

    def build(self, revisions):
        for seq in range(1, revisions + 1):
            for _ in range(self.rng.randint(1, 5)):
                self.step(seq)
            self.snaps[seq] = self.snapshot()
        return self


def oracle(model, a, b):
    """The five groups between the snapshots at a and b, as sorted (kind, id, attr, before, after) per group."""
    (na, ra), (nb, rb) = model.snaps[a], model.snaps[b]
    entries = []  # (kind, id, attr, before, after)

    def deleted_in_range(n):
        return any(a < s <= b for s in model.deleted_at.get(n, []))

    def attrs(old, new, kind, eid):
        """Attribute entries of an entity that is there at both ends without having been deleted."""
        for lab in sorted(set(old["labels"]) | set(new["labels"])):
            entries.append(
                (
                    kind,
                    eid,
                    f"label:{lab}",
                    "" if lab in old["labels"] else None,
                    "" if lab in new["labels"] else None,
                )
            )
        for k in sorted(set(old["props"]) | set(new["props"])):
            entries.append((kind, eid, f"prop:{k}", old["props"].get(k), new["props"].get(k)))

    for n in sorted(set(na) | set(nb)):
        existed, exists = n in na, n in nb
        if existed and exists and not deleted_in_range(n):
            attrs(na[n], nb[n], "node", n)
            continue
        if existed and (not exists or deleted_in_range(n)):
            entries.append(("node", n, "", "", None))
        if exists:  # new in the range: everything it has is added
            entries.append(("node", n, "", None, ""))
            for lab in sorted(nb[n]["labels"]):
                entries.append(("node", n, f"label:{lab}", None, ""))
            for k, v in sorted(nb[n]["props"].items()):
                entries.append(("node", n, f"prop:{k}", None, v))
    for sid in sorted(set(ra) | set(rb)):
        if sid in ra and sid in rb:
            for k in sorted(set(ra[sid]["quals"]) | set(rb[sid]["quals"])):
                entries.append(
                    ("rel", sid, f"qual:{k}", ra[sid]["quals"].get(k), rb[sid]["quals"].get(k))
                )
        elif sid in ra:
            entries.append(("rel", sid, "", tj(*ra[sid]["t"]), None))
        else:
            entries.append(("rel", sid, "", None, tj(*rb[sid]["t"])))
            for k, v in sorted(rb[sid]["quals"].items()):
                entries.append(("rel", sid, f"qual:{k}", None, v))
    out = {g: [] for g in GROUPS}
    for kind, eid, attr, before, after in entries:
        if before == after:
            continue
        if after is UNREADABLE:
            out["unreadable"].append((kind, eid, attr, before, after))
        elif before is UNREADABLE:
            out["resolved"].append((kind, eid, attr, before, after))
        elif before is None:
            out["added"].append((kind, eid, attr, before, after))
        elif after is None:
            out["missing"].append((kind, eid, attr, before, after))
        else:
            out["changed"].append((kind, eid, attr, before, after))
    for g in out:
        out[g].sort(key=lambda e: (e[0] != "node", e[1], e[2]))
    return out


def by_group(rep):
    return {g: keyed(getattr(rep, g)) for g in GROUPS}


def range_records(model, a, b):
    return [r for r in model.records if a < r.seq <= b]


def _random_pairs(seed, checked):
    rng = random.Random(seed)
    model = Model(rng).build(40)
    for i in range(100):
        a = rng.randint(0, 40)
        b = min(
            40, a + (rng.randint(0, 4) if i % 2 else rng.randint(0, 40))
        )  # short and long ranges
        rep = DiffReport.from_diff(compute_diff(range_records(model, a, b)), "A", "B")
        want = oracle(model, a, b)
        assert by_group(rep) == want, (seed, a, b)
        # the pair the other way is the swap of the forward groups (spec 265 story 4 scenario 2): added and missing
        # trade places, changed trades its sides, unreadable and resolved trade places
        back = rep.inverse()
        swap = {
            "added": "missing",
            "missing": "added",
            "changed": "changed",
            "unreadable": "resolved",
            "resolved": "unreadable",
        }
        for g in GROUPS:
            expect = sorted(
                ((k, i2, at, after, before) for (k, i2, at, before, after) in want[g]),
                key=lambda e: (e[0] != "node", e[1], e[2]),
            )
            assert keyed(getattr(back, swap[g])) == expect, (seed, a, b, g)
        for g in GROUPS:
            checked[g] += len(want[g])


@pytest.mark.parametrize("seed", range(8))
def test_the_report_equals_the_oracle_for_random_pairs_in_both_directions(seed):
    _random_pairs(seed, {g: 0 for g in GROUPS})


def test_the_random_histories_exercise_every_group_or_the_parity_test_proves_nothing():
    checked = {g: 0 for g in GROUPS}
    for seed in range(8):
        _random_pairs(seed, checked)
    assert all(n >= 5 for n in checked.values()), checked


def test_the_oracle_itself_gets_the_hand_worked_range_right():
    """The oracle is a second opinion only if it agrees with the paper answer."""
    rng = random.Random(0)
    m = Model(rng)
    m.nodes = {}
    # build the model of `history()` by hand: snapshots at 1 and 2
    m.snaps = {
        1: (
            {
                "a": {
                    "labels": {"L"},
                    "props": {"k": "old", "gone": "g", "wu": "w", "ur": UNREADABLE},
                },
                "b": {"labels": set(), "props": {}},
                "c": {"labels": set(), "props": {}},
                "e": {"labels": set(), "props": {"p": "1"}},
            },
            {"11": {"t": ("a", "KNOWS", "b"), "quals": {"w": "1"}}},
        ),
        2: (
            {
                "a": {
                    "labels": {"L"},
                    "props": {"k": "new", "wu": UNREADABLE, "ur": "res", "fresh": "f"},
                },
                "b": {"labels": set(), "props": {}},
                "d": {"labels": set(), "props": {}},
                "e": {"labels": set(), "props": {"p": "1"}},
            },
            {
                "11": {"t": ("a", "KNOWS", "b"), "quals": {"w": "2"}},
                "12": {"t": ("a", "KNOWS", "d"), "quals": {}},
            },
        ),
    }
    m.deleted_at = {"c": [2], "e": [2]}
    assert oracle(m, 1, 2) == by_group(report(rev2()))


def test_a_report_over_one_revision_at_a_time_chains_to_the_report_over_the_whole_range_for_added_and_missing_sets():
    """Not an identity (net change is not additive), but nothing may appear in the whole-range report that no
    revision's own report or the empty graph accounts for: every entity in 'added' exists at the end.
    """
    rng = random.Random(11)
    model = Model(rng).build(30)
    whole = DiffReport.from_diff(compute_diff(range_records(model, 0, 30)), "0", "30")
    nodes_end, rels_end = model.snaps[30]
    assert {e.entity_id for e in whole.added if e.entity_kind == "node" and e.attr == ""} == set(
        nodes_end
    )
    assert {e.entity_id for e in whole.added if e.entity_kind == "rel" and e.attr == ""} == set(
        rels_end
    )
    assert (
        whole.missing == whole.changed == whole.resolved == ()
    )  # against the empty graph nothing can be those
