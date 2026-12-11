"""4.8.0 (spec 265 FR-009): a delete, or a change, names the statement it is for, when statements share a tuple.

Two parallel statements (one source, predicate and target; ``ekey`` 0 and 1, told apart by the ``since`` qualifier) are
preloaded by SQL, because only a genesis can capture them. Every path that can meet them is held to the rows the
tables hold afterwards, read by SQL: the ledger's delete and qualifier ops by statement id, the delete by tuple (which
cannot say which one, and refuses), a detaching node delete (which must close both statements), the engine's
``delete_edge`` (a tuple-level delete: it removes every statement of the tuple), Cypher ``DELETE r`` (the row ``r`` is
bound to), and ``erase_graph``.

Needs the scratch namespace named by ``IVG_NAMESPACE`` (IVG470*), with this checkout's classes deployed.
"""

from __future__ import annotations

import json

import pytest

from iris_vector_graph.ledger import Changeset
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472pp_"  # the world's reset removes ids that start v472
G = "g472pp"


@pytest.fixture()
def w(world):
    world.reset()
    yield world
    world.reset()


def _preload(w, graph=""):
    eng = w.engine
    for n in ("alice", "bob"):
        eng.create_node(P + n, graph=graph or None)
    # two rows for one triple outside multigraph mode, as a release before 4.9.0 let in (4.9.0 item 11 refuses them)
    w.legacy_edges(
        [(P + "alice", "KNOWS", P + "bob", json.dumps({"since": since}), graph, ekey)
         for ekey, since in ((0, "2020"), (1, "2021"))]
    )


def _live(w):
    """The qualifiers of the rows the table holds for alice, sorted."""
    rows = w.sql(f"SELECT qualifiers FROM {w.schema}.rdf_edges WHERE s = ?", [P + "alice"])
    return sorted((json.loads(r[0]) for r in rows), key=lambda q: q.get("since", ""))


def _stmt_by_since(w):
    out = {}
    for r in w.sql(f"SELECT * FROM {w.schema}.ledger_records(1, 1, 1, 100000)"):
        # (seq, ordinal, op, kind, entity_id, attr, prior, prior_null, new, new_null, ...)
        if r[3] == "rel" and r[2] == "set_qual" and r[5] == "since":
            out[r[8]] = r[4]
    assert sorted(out) == ["2020", "2021"], out
    return out


def _enable(w):
    _preload(w)
    w.engine.ledger.enable()
    return _stmt_by_since(w)


def test_deleting_statement_2_by_its_id_removes_its_row_and_not_statement_1(w):
    by = _enable(w)
    cs = Changeset(actor="user:ada", actor_type="human")
    cs.delete_relationship(stmt_id=by["2021"])
    w.engine.ledger.commit(cs)
    assert _live(w) == [{"since": "2020"}]
    assert w.engine.ledger.verify().result == "equal"


def test_deleting_statement_1_by_its_id_removes_its_row_and_not_statement_2(w):
    by = _enable(w)
    cs = Changeset(actor="user:ada", actor_type="human")
    cs.delete_relationship(stmt_id=by["2020"])
    w.engine.ledger.commit(cs)
    assert _live(w) == [{"since": "2021"}]
    assert w.engine.ledger.verify().result == "equal"


def test_a_qualifier_set_on_statement_2_lands_on_its_row_only(w):
    by = _enable(w)
    cs = Changeset(actor="user:ada", actor_type="human")
    cs.set_qualifier(stmt_id=by["2021"], key="weight", value="0.5")
    w.engine.ledger.commit(cs)
    assert _live(w) == [{"since": "2020"}, {"since": "2021", "weight": "0.5"}]
    assert w.engine.ledger.verify().result == "equal"


def test_a_delete_by_tuple_cannot_say_which_statement_and_refuses_with_the_rows_untouched(w):
    _enable(w)
    cs = Changeset(actor="user:ada", actor_type="human")
    cs.delete_relationship((P + "alice", "KNOWS", P + "bob", None))
    with pytest.raises(Exception) as ei:
        w.engine.ledger.commit(cs)
    assert "ambiguous" in str(ei.value) and "stmt_id" in str(ei.value)
    assert _live(w) == [{"since": "2020"}, {"since": "2021"}]


def test_a_detaching_node_delete_closes_both_statements_and_verifies_equal(w):
    by = _enable(w)
    cs = Changeset(actor="user:ada", actor_type="human")
    cs.delete_node(P + "alice", mode="detach")
    w.engine.ledger.commit(cs)
    assert _live(w) == []
    closed = {r[4] for r in w.sql(f"SELECT * FROM {w.schema}.ledger_records(2, 2, 1, 100000)") if r[2] == "delete_rel"}
    assert closed == set(by.values())
    assert w.engine.ledger.verify().result == "equal"


def test_the_engine_delete_edge_is_a_tuple_level_delete_and_removes_every_statement_of_the_tuple(w):
    _preload(w)
    assert len(_live(w)) == 2
    w.engine.delete_edge(P + "alice", "KNOWS", P + "bob")
    assert _live(w) == []


def test_cypher_delete_r_removes_the_row_r_is_bound_to_and_not_its_parallel_mate(w):
    _preload(w)
    w.engine.execute_cypher(
        # spec 266 FR-014: the preloaded "2021" has no marker, and 4.8.0's RETURN reads such a relationship string as
        # the number, so a filter does too: 2021, not '2021', names the row
        "MATCH (a {id: $a})-[r:KNOWS]->(b {id: $b}) WHERE r.since = 2021 DELETE r",
        {"a": P + "alice", "b": P + "bob"},
    )
    assert _live(w) == [{"since": "2020"}]


@pytest.mark.parametrize("gone, row", [("2021", {"since": "2020"}), ("2020", {"since": "2021"})])
def test_after_one_statement_goes_the_other_is_still_the_tuples_statement_and_gets_no_second_id(w, gone, row):
    by = _enable(w)
    cs = Changeset(actor="user:ada", actor_type="human")
    cs.delete_relationship(stmt_id=by[gone])
    w.engine.ledger.commit(cs)
    next_id = w.native.get("^IVG.Ledger", "stmtNext")
    cs = Changeset(actor="user:ada", actor_type="human")
    cs.set_qualifier((P + "alice", "KNOWS", P + "bob", None), key="weight", value="0.5")
    w.engine.ledger.commit(cs)
    assert _live(w) == [{**row, "weight": "0.5"}]
    assert w.native.get("^IVG.Ledger", "stmtNext") == next_id  # the surviving row got no second statement id
    assert w.engine.ledger.verify().result == "equal"


def test_erase_graph_removes_every_parallel_statement_of_the_graph(w):
    _preload(w, graph=G)
    rows = w.sql(f"SELECT COUNT(*) FROM {w.schema}.rdf_edges WHERE s = ?", [P + "alice"])
    assert rows[0][0] == 2
    w.engine.erase_graph(G)
    assert _live(w) == []
