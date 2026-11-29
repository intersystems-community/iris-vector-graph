"""Spec 265 story 2 (IVG 4.8.0), slice (c): the state root of a state that holds unreadable items.

No IRIS. Parity: the roots of random states with unreadable nodes, label sets, properties, relationships and qualifiers,
built three ways (the independent implementation of the published construction in test_480_ledger_state_root, the
one-shot `state_root_of` a reconstruction, and the incremental tracker following the records), are equal. And the three
properties of scenario 9: unreadable differs from absent and from the empty string, and the reason is not in the root.
"""

import json
import random

import pytest

from iris_vector_graph.ledger import state_root as SR
from iris_vector_graph.ledger.replay import GraphState, MutationRecord
from tests.unit.test_480_ledger_state_root import _ref_root
from tests.unit.test_480_unreadable_replay import mark, reason_json, rec, tuple_json

U = SR.UNREADABLE


def _random_history(rng: random.Random):
    """Records for a random graph, and the plain state they must end in (written alongside, by hand, not replayed)."""
    nodes, rels, records = {}, {}, []
    ids = [f"n{i}" for i in range(rng.randint(2, 8))]
    for nid in ids:
        records.append(rec(1, "create_node", "node", nid, "", None, ""))
        nodes[nid] = ([], {})
    for nid in ids:
        for k in rng.sample(["a", "b", "c", "d"], rng.randint(0, 4)):
            roll = rng.random()
            if roll < 0.3:
                records.append(mark(2, "node", nid, f"prop:{k}", rng.choice(["error", "timeout", "refused", "unavailable"])))
                nodes[nid][1][k] = U
            else:
                v = rng.choice(["", "x", "é", "a\nb"])
                records.append(rec(2, "set_prop", "node", nid, k, None, v))
                nodes[nid][1][k] = v
        if rng.random() < 0.2:
            records.append(mark(3, "node", nid, "labels"))
            nodes[nid] = (U, nodes[nid][1])
    for n, (a, b) in enumerate(zip(ids, ids[1:])):
        if rng.random() < 0.3:
            records.append(mark(3, "rel", tuple_json(a, "R", b), ""))
            rels[(a, "R", b, None)] = U
            continue
        sid = str(100 + n)
        records.append(rec(3, "create_rel", "rel", sid, "", None, tuple_json(a, "R", b)))
        quals = {}
        for k in rng.sample(["w", "x", "y"], rng.randint(0, 3)):
            if rng.random() < 0.3:
                records.append(mark(4, "rel", sid, f"qual:{k}"))
                quals[k] = U
            else:
                records.append(rec(4, "set_qual", "rel", sid, k, None, "1"))
                quals[k] = "1"
        rels[(a, "R", b, None)] = quals
    whole = rng.choice(ids)
    if not any(r[0] == whole or r[2] == whole for r in rels):  # a node with relationships cannot be marked
        records.append(mark(5, "node", whole, ""))
        nodes[whole] = U
    return records, nodes, rels


@pytest.mark.parametrize("seed", range(40))
def test_three_ways_of_computing_the_root_of_a_state_with_unreadable_items_agree(seed):
    records, nodes, rels = _random_history(random.Random(seed))
    want = _ref_root(nodes, rels)
    state = GraphState()
    tracker = SR.StateRootTracker()
    for r in records:
        state.apply(r)
        tracker.apply(r)
    assert SR.state_root_of(state) == want
    assert tracker.root_hex() == want
    assert SR.state_root_hex(nodes, rels) == want


def test_unreadable_differs_from_absent_and_from_the_empty_string_in_every_kind_of_item():
    def root(value):
        node = ([], {} if value == "absent" else {"k": value})
        rel = {} if value == "absent" else {"k": value}
        return _ref_root({"a": node, "b": ([], {})}, {("a", "R", "b", None): rel})

    assert len({root("absent"), root(""), root(U)}) == 3


def test_two_unreadable_items_with_different_reasons_and_details_have_one_root():
    def state(reason, detail):
        st = GraphState()
        for r in (
            rec(1, "create_node", "node", "a"),
            mark(1, "node", "a", "prop:k", reason, detail),
            mark(1, "node", "b", "", reason, detail),
            mark(1, "rel", tuple_json("a", "R", "b"), "", reason, detail),
        ):
            st.apply(r)
        return SR.state_root_of(st)

    assert state("timeout", None) == state("refused", "403 from the source") == state("error", "é")
    assert reason_json("timeout") != reason_json("refused")  # the records differ; the state does not
