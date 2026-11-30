"""4.8.0 (spec 265 edge case): a node that could not be read and also holds state. Live.

The rule is specs/265-graph-version-control/plan-unreadable-with-state.md: a property set, a label add and a
relationship created on an unreadable node are recorded and kept and the node stays unreadable; an upsert ends the flag
and keeps what was recorded; delete makes it absent. The expected state roots are the independent implementation's
(tests/oracle/ledger_state_root.py, written from docs/ledger-state-root.md), applied to a model kept here by hand, and the
live tables are read through SQL.

Needs the scratch namespace named by ``IVG_NAMESPACE`` (IVG470*), this checkout's classes deployed (IVG470RW).
"""

from __future__ import annotations

import json

import pytest

from iris_vector_graph.ledger import Changeset
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)
from tests.oracle import ledger_state_root as oracle
from tests.oracle.ledger_state_root import UNREADABLE

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472uw_"
N, A, B = P + "n", P + "a", P + "b"


@pytest.fixture()
def w(world):  # noqa: F811
    world.reset()
    yield world
    world.reset()


def _commit(w, build):
    cs = Changeset(actor="user:ada", actor_type="human")
    build(cs)
    return w.engine.ledger.commit(cs).revision


def _props(w, nid):
    return {k: ("" if v is None else v) for k, v in w.sql(f'SELECT "key", val FROM {w.schema}.rdf_props WHERE s = ? AND "key" <> \'id\'', [nid])}


def _labels(w, nid):
    return sorted(r[0] for r in w.sql(f"SELECT label FROM {w.schema}.rdf_labels WHERE s = ?", [nid]))


def _rows(w, nid):
    return w.sql(f"SELECT node_id FROM {w.schema}.nodes WHERE node_id = ?", [nid])


def _edges(w):
    return sorted((r[0], r[1], r[2]) for r in w.sql(f"SELECT s, p, o_id FROM {w.schema}.rdf_edges WHERE s LIKE '{P}%'"))


def _root(w, rev):
    return w.engine.ledger.state_root(rev.revision_id)


def test_a_property_set_on_an_unreadable_node_is_recorded_and_kept_and_the_node_stays_unreadable(w):
    led = w.engine.ledger
    led.enable()
    _commit(w, lambda c: c.mark_node_unreadable(N, "timeout"))
    rev = _commit(w, lambda c: c.set_property(N, "k", "v"))
    assert _rows(w, N) != [] and _props(w, N) == {"k": "v"}  # the tables hold the known part
    state = led.reconstruct(rev.revision_id)
    assert (state.nodes[N].unreadable, state.nodes[N].props) == (True, {"k": "v"})
    assert _root(w, rev) == oracle.state_root({N: ([], {"k": "v"}, UNREADABLE)})
    assert [(i["kind"], i["id"], i["attr"]) for i in led.unreadable_items()] == [("node", N, "")]
    assert led.verify().ok


def test_a_label_added_to_an_unreadable_node_is_recorded_and_kept(w):
    led = w.engine.ledger
    led.enable()
    _commit(w, lambda c: c.mark_node_unreadable(N, "refused"))
    rev = _commit(w, lambda c: (c.add_label(N, "L"), c.set_property(N, "k", "")))
    assert _labels(w, N) == ["L"] and _props(w, N) == {"k": ""}
    assert _root(w, rev) == oracle.state_root({N: (["L"], {"k": ""}, UNREADABLE)})
    assert led.verify().ok


def test_the_root_of_an_unreadable_node_that_holds_nothing_is_the_unreadable_leaf_and_after_a_set_it_is_not(w):
    led = w.engine.ledger
    led.enable()
    bare = _commit(w, lambda c: c.mark_node_unreadable(N, "error"))
    assert _root(w, bare) == oracle.state_root({N: UNREADABLE})
    held = _commit(w, lambda c: c.set_property(N, "k", "v"))
    assert _root(w, held) != _root(w, bare)


def test_a_relationship_may_end_at_an_unreadable_node_and_the_row_the_tables_need_goes_with_it(w):
    led = w.engine.ledger
    led.enable()
    _commit(w, lambda c: (c.create_node(A), c.mark_node_unreadable(B, "unavailable")))
    rev = _commit(w, lambda c: c.create_relationship(A, "R", B, {"w": "1"}))
    assert _edges(w) == [(A, "R", B)] and _rows(w, B) != []  # the edge's foreign key needs a row
    assert _props(w, B) == {} and _labels(w, B) == []
    assert _root(w, rev) == oracle.state_root({A: ([], {}), B: UNREADABLE}, [(A, "R", B, None, {"w": "1"})])
    assert [(i["kind"], i["id"]) for i in led.unreadable_items()] == [("node", B)]
    assert led.verify().ok  # a bare row an edge needs is not a resolved node
    rev = _commit(w, lambda c: c.delete_relationship((A, "R", B, None)))
    assert _edges(w) == [] and _rows(w, B) == []  # the last relationship that needed the row takes it
    assert _root(w, rev) == oracle.state_root({A: ([], {}), B: UNREADABLE})
    assert led.verify().ok


def test_an_upsert_ends_the_unreadable_state_keeps_what_was_recorded_and_overwrites_only_what_it_names(w):
    led = w.engine.ledger
    led.enable()
    _commit(w, lambda c: c.mark_node_unreadable(N, "timeout"))
    _commit(w, lambda c: (c.set_property(N, "k", "v"), c.set_property(N, "j", "w"), c.add_label(N, "L")))
    rev = _commit(w, lambda c: c.upsert_node(N, ["M"], {"k": "v2"}))
    assert _props(w, N) == {"k": "v2", "j": "w"} and _labels(w, N) == ["L", "M"]
    first = led.get_revision(rev.revision_id).records[0]
    assert (first.op, first.prior_unreadable) == ("create_node", True)
    assert not led.reconstruct(rev.revision_id).nodes[N].unreadable
    assert _root(w, rev) == oracle.state_root({N: (["L", "M"], {"k": "v2", "j": "w"})})
    assert led.unreadable_items() == []
    assert led.verify().ok


def test_deleting_an_unreadable_node_that_holds_state_makes_it_absent(w):
    led = w.engine.ledger
    led.enable()
    _commit(w, lambda c: c.mark_node_unreadable(N, "timeout"))
    _commit(w, lambda c: c.set_property(N, "k", "v"))
    rev = _commit(w, lambda c: c.delete_node(N))
    assert _rows(w, N) == [] and _props(w, N) == {}
    [d] = led.get_revision(rev.revision_id).records
    assert (d.op, d.prior_unreadable) == ("delete_node", True)
    assert _root(w, rev) == oracle.state_root({})
    assert led.unreadable_items() == [] and led.verify().ok


def test_a_known_property_changed_outside_the_ledger_is_a_divergence_that_names_it(w):
    led = w.engine.ledger
    led.enable()
    _commit(w, lambda c: c.mark_node_unreadable(N, "timeout"))
    _commit(w, lambda c: c.set_property(N, "k", "v"))
    w.sql(f'UPDATE {w.schema}.rdf_props SET val = ? WHERE s = ? AND "key" = ?', ["tampered", N, "k"])
    w.conn.commit()
    report = led.verify()
    assert report.result == "diverges"
    assert [(d.entity_id, d.attr, d.before, d.after) for d in report.differences] == [(N, "prop:k", "v", "tampered")]


def test_marking_the_node_unreadable_again_after_it_holds_state_takes_the_state_with_it(w):
    led = w.engine.ledger
    led.enable()
    _commit(w, lambda c: (c.create_node(N, ["L"], {"k": "v"})))
    rev = _commit(w, lambda c: c.mark_node_unreadable(N, "error"))
    assert _rows(w, N) == [] and _root(w, rev) == oracle.state_root({N: UNREADABLE})
    rev = _commit(w, lambda c: c.set_property(N, "j", "x"))
    assert _props(w, N) == {"j": "x"} and _labels(w, N) == []
    assert _root(w, rev) == oracle.state_root({N: ([], {"j": "x"}, UNREADABLE)})
