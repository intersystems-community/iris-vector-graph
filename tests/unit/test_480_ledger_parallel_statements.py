"""Spec 265 FR-009 and spec 263: statements that share a tuple (no IRIS).

A statement is identified by its id. Several statements may share a (subject, predicate, object, graph) tuple: parallel
edges (spec 234), told apart by their qualifiers, and the export lists each on a line of its own (spec 263). The replay
keeps all of them, the state root has one entity per tuple, and an entity whose tuple holds more than one statement
hashes them together (docs/ledger-state-root.md, "Statements that share a tuple"). What a replay must not do is let a
statement id that is used again leave its old tuple behind: that is what made the incremental root disagree with the
root of the whole state.

The roots below are computed by ``_ref_root`` (tests/unit/test_480_ledger_state_root.py, written from the document), and
the state is read back by ``_by_tuple`` here, which does not use ``state_root._plain_of``.
"""

import json
import random

import pytest

from iris_vector_graph.ledger import replay as R
from iris_vector_graph.ledger import state_root as SR
from iris_vector_graph.ledger.replay import GraphState, MutationRecord
from tests.helpers.ledger_histories import flat, random_history
from tests.unit.test_480_ledger_state_root import _ref_root

T = ("a", "R", "b", None)


def _tj(t):
    return json.dumps({"graph": t[3], "o": t[2], "p": t[1], "s": t[0]}, sort_keys=True, separators=(",", ":"))


def create(sid, t=T, seq=1, ordinal=1):
    return MutationRecord(seq, ordinal, "create_rel", "rel", sid, "", None, _tj(t), t[3], [])


def qual(sid, k, v, seq=1, ordinal=2):
    return MutationRecord(seq, ordinal, "set_qual", "rel", sid, k, None, v, None, [])


def delete(sid, seq=1, ordinal=3):
    return MutationRecord(seq, ordinal, "delete_rel", "rel", sid, "", "{}", None, None, [])


def mark(eid, prior=None, attr="", seq=1, ordinal=4):
    return MutationRecord(seq, ordinal, "mark_unreadable", "rel", eid, attr, prior, '{"reason":"error"}', None, [])


def replay(records):
    state = GraphState()
    for r in records:
        state.apply(r)
    return state


def _by_tuple(state):
    """The relationships of a state as the reference takes them: tuple -> quals, or a list of quals when the tuple holds
    several statements, or UNREADABLE. Not state_root._plain_of."""
    out = {}
    for st in state.statements.values():
        out.setdefault(st.tuple, []).append(dict(st.quals))
    out = {t: (v[0] if len(v) == 1 else v) for t, v in out.items()}
    for t in state.unreadable_rels:
        out[t] = SR.UNREADABLE
    return out


def tracked_root(records):
    tr = SR.StateRootTracker()
    for r in records:
        tr.apply(r)
    return tr.root_hex()


def whole_root(records):
    return SR.state_root_of(replay(records))


def ref_root(records):
    return _ref_root({}, _by_tuple(replay(records)))


# --------------------------------------------------------------------------- #
# the replay keeps every statement, by id
# --------------------------------------------------------------------------- #


def test_two_statements_with_one_tuple_and_different_qualifiers_are_both_in_the_state():
    state = replay([create("1"), qual("1", "w", "2"), create("2", ordinal=3), qual("2", "w", "1", ordinal=4)])
    assert {sid: st.quals for sid, st in state.statements.items()} == {"1": {"w": "2"}, "2": {"w": "1"}}


def test_deleting_one_of_two_statements_at_a_tuple_leaves_the_other():
    state = replay([create("1"), qual("1", "w", "2"), create("2", ordinal=3), delete("1", ordinal=4)])
    assert {sid: st.quals for sid, st in state.statements.items()} == {"2": {}}


def test_a_qualifier_goes_to_the_statement_it_names_not_to_its_tuple_mate():
    state = replay([create("1"), create("2", ordinal=2), qual("2", "w", "x", ordinal=3), qual("1", "v", "y", ordinal=4)])
    assert (state.statements["1"].quals, state.statements["2"].quals) == ({"v": "y"}, {"w": "x"})


def test_a_statement_id_used_again_for_another_tuple_takes_its_old_tuple_with_it():
    other = ("a", "R", "c", None)
    state = replay([create("1"), qual("1", "w", "1"), create("1", other, ordinal=3)])
    assert {sid: st.tuple for sid, st in state.statements.items()} == {"1": other}
    assert state.stmt_for_tuple(T) is None
    assert state.stmt_for_tuple(other) == "1"


def test_a_statement_id_used_again_for_the_same_tuple_starts_over_with_no_qualifiers():
    state = replay([create("1"), qual("1", "w", "1"), create("1", ordinal=3)])
    assert {sid: st.quals for sid, st in state.statements.items()} == {"1": {}}


def test_an_unreadable_mark_takes_every_statement_of_the_tuple_and_a_create_resolves_it():
    state = replay([create("1"), create("2", ordinal=2), mark("1", prior=_tj(T), ordinal=3)])
    assert state.statements == {} and list(state.unreadable_rels) == [T]
    state.apply(create("3", ordinal=4))
    assert list(state.statements) == ["3"] and state.unreadable_rels == {}


def test_a_mark_by_tuple_takes_every_statement_of_the_tuple():
    state = replay([create("1"), create("2", ordinal=2), mark(_tj(T), ordinal=3)])
    assert state.statements == {} and list(state.unreadable_rels) == [T]


# --------------------------------------------------------------------------- #
# the root
# --------------------------------------------------------------------------- #

PARALLEL = [create("1"), qual("1", "w", "2"), create("2", ordinal=3), qual("2", "w", "1", ordinal=4)]


def test_one_statement_at_a_tuple_hashes_as_it_always_did():
    records = [create("1"), qual("1", "w", "2")]
    assert tracked_root(records) == whole_root(records) == _ref_root({}, {T: {"w": "2"}})


def test_two_statements_at_a_tuple_are_one_entity_of_the_hashes_of_both():
    assert tracked_root(PARALLEL) == whole_root(PARALLEL) == _ref_root({}, {T: [{"w": "2"}, {"w": "1"}]})


def test_the_root_of_parallel_statements_does_not_depend_on_their_ids_or_their_order():
    swapped = [create("9"), qual("9", "w", "1"), create("3", ordinal=3), qual("3", "w", "2", ordinal=4)]
    assert tracked_root(swapped) == tracked_root(PARALLEL)


def test_the_root_of_parallel_statements_is_not_the_root_of_either_alone():
    alone = {tracked_root([create("1"), qual("1", "w", "2")]), tracked_root([create("1"), qual("1", "w", "1")])}
    assert tracked_root(PARALLEL) not in alone


def test_two_statements_with_the_same_qualifiers_are_two_statements_not_one():
    twice = [create("1"), qual("1", "w", "1"), create("2", ordinal=3), qual("2", "w", "1", ordinal=4)]
    once = [create("1"), qual("1", "w", "1")]
    assert tracked_root(twice) == whole_root(twice) == _ref_root({}, {T: [{"w": "1"}, {"w": "1"}]})
    assert tracked_root(twice) != tracked_root(once)


def test_three_statements_at_a_tuple():
    records = PARALLEL + [create("3", ordinal=5), qual("3", "w", "0", ordinal=6)]
    assert tracked_root(records) == whole_root(records) == _ref_root({}, {T: [{"w": "2"}, {"w": "1"}, {"w": "0"}]})


def test_deleting_one_of_two_leaves_the_root_of_the_other_alone():
    records = PARALLEL + [delete("1", ordinal=5)]
    assert tracked_root(records) == whole_root(records) == _ref_root({}, {T: {"w": "1"}})


def test_a_statement_id_used_again_moves_its_statement_and_the_incremental_root_agrees():
    other = ("a", "R", "c", None)
    records = [create("1"), qual("1", "w", "1"), create("2", ordinal=3), create("1", other, ordinal=4)]
    assert tracked_root(records) == whole_root(records) == ref_root(records)
    assert ref_root(records) == _ref_root({}, {T: {}, other: {}})


def test_an_unreadable_mark_over_parallel_statements_leaves_one_unreadable_entity():
    records = PARALLEL + [mark("1", prior=_tj(T), ordinal=5)]
    assert tracked_root(records) == whole_root(records) == _ref_root({}, {T: SR.UNREADABLE})


# --------------------------------------------------------------------------- #
# the export file
# --------------------------------------------------------------------------- #


def test_the_root_of_an_export_file_with_two_lines_at_a_tuple_is_the_root_of_the_state(tmp_path):
    path = tmp_path / "x.ndjson"
    lines = [
        {"format": "ivg-ledger-export", "type": "header", "version": 1},
        {"type": "rel", "s": "a", "p": "R", "o": "b", "graph": None, "quals": {"w": "1"}},
        {"type": "rel", "s": "a", "p": "R", "o": "b", "graph": None, "quals": {"w": "2"}},
    ]
    path.write_text("".join(json.dumps(x, sort_keys=True, separators=(",", ":")) + "\n" for x in lines), encoding="utf-8")
    assert SR.state_root_from_export(str(path)) == tracked_root(PARALLEL)


# --------------------------------------------------------------------------- #
# random histories: the incremental root, the root of the whole state and the reference say one thing
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("seed", range(30))
def test_after_every_revision_the_incremental_root_is_the_root_of_the_whole_state(seed):
    history = random_history(seed, revisions=40)
    tracker = SR.StateRootTracker()
    state = GraphState()
    for rev in history:
        for r in rev:
            tracker.apply(r)
            state.apply(r)
        by_tuple = _by_tuple(state)
        nodes, _ = SR._plain_of(state)
        assert tracker.root_hex() == SR.state_root_of(state) == _ref_root(nodes, by_tuple), f"revision {rev[0].seq}"


def test_the_generator_writes_parallel_statements():
    seen = 0
    for seed in range(30):
        state = GraphState()
        for r in flat(random_history(seed, revisions=40)):
            state.apply(r)
            seen += any(isinstance(v, list) for v in _by_tuple(state).values())
            if seen:
                return
    pytest.fail("no history reached a tuple with two statements")
