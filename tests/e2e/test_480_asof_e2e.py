"""4.8.0 (spec 265 story 3): read the graph as of a revision or a time. Live.

Needs a scratch namespace for IVG_NAMESPACE (an IVG470AO-style name made by scripts/dev/make_scratch_namespace.py) with
this checkout's classes deployed. Reuses the world of test_472_ledger_verify_graph_e2e (the ledger reset before and after
each case, ids starting `v472`).

The history is built by commits and the answer at each revision is worked out by hand below; the code under test never
supplies an expected value. The live graph is read through SQL before and after, and must be the same.

  revision A: a (Person, name Ann, age 30), b (Person, name Bo, age 25), c (Robot, name Cy); a-KNOWS->b {w: 1}
  revision B: a.age = 31; b-KNOWS->c {w: 2}; d (Person, name Di)
  revision C: delete a-KNOWS->b; b.name = Bob; delete d
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pytest

from iris_vector_graph.ledger import AsOf, Changeset
from iris_vector_graph.ledger.errors import (
    AsOfTooLargeError,
    AsOfUnreadableError,
    AsOfUnsupportedError,
    AsOfWriteRefusedError,
    NoGraphYetError,
    UnknownRevisionError,
)
from iris_vector_graph.ledger.state_root import UNREADABLE
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472"
A_, B_, C_, D_ = (f"{P}a", f"{P}b", f"{P}c", f"{P}d")

Q_PEOPLE = "MATCH (n:Person) RETURN n.name AS name, n.age AS age ORDER BY name"
Q_KNOWS = "MATCH (a)-[r:KNOWS]->(b) WHERE id(a) STARTS WITH 'v472' RETURN id(a) AS a, id(b) AS b, r.w AS w ORDER BY a, b"
Q_COUNT = "MATCH (n) WHERE id(n) STARTS WITH 'v472' RETURN count(n) AS c"


@pytest.fixture()
def w(world):  # noqa: F811
    world.reset()
    yield world
    world.reset()


def _commit(w, build):
    cs = Changeset(actor="user:ada", actor_type="human")
    build(cs)
    rev = w.engine.ledger.commit(cs).revision
    time.sleep(0.01)  # commit times are milliseconds: keep each revision's own
    return rev


def _history(w):
    """Enable the ledger on an empty graph and make the three revisions above. Returns (genesis, A, B, C)."""
    led = w.engine.ledger
    genesis = led.enable()
    ra = _commit(
        w,
        lambda c: (
            c.create_node(A_, ["Person"], {"name": "Ann", "age": "30"}),
            c.create_node(B_, ["Person"], {"name": "Bo", "age": "25"}),
            c.create_node(C_, ["Robot"], {"name": "Cy"}),
            c.create_relationship(A_, "KNOWS", B_, {"w": "1"}),
        ),
    )
    rb = _commit(
        w,
        lambda c: (
            c.set_property(A_, "age", "31"),
            c.create_relationship(B_, "KNOWS", C_, {"w": "2"}),
            c.create_node(D_, ["Person"], {"name": "Di"}),
        ),
    )
    rc = _commit(
        w,
        lambda c: (
            c.delete_relationship((A_, "KNOWS", B_, None)),
            c.set_property(B_, "name", "Bob"),
            c.delete_node(D_),
        ),
    )
    return genesis, ra, rb, rc


def _rows(res):
    assert res.error is None, res.error
    return [tuple(r) for r in res.rows]


# the answers worked out by hand, for each revision
PEOPLE = {
    "A": [("Ann", "30"), ("Bo", "25")],
    "B": [("Ann", "31"), ("Bo", "25"), ("Di", None)],
    "C": [("Ann", "31"), ("Bob", "25")],
}
#: Spec 266: the qualifiers "1" and "2" are committed as strings, which 4.9.0 records typed, so each reads as the
#: string it was (contracts/ledger-format.md; 4.8.0 answered the numbers 1 and 2).
KNOWS = {"A": [(A_, B_, "1")], "B": [(A_, B_, "1"), (B_, C_, "2")], "C": [(B_, C_, "2")]}
COUNT = {"A": 3, "B": 4, "C": 3}


def _scratch_rows(w):
    return {t: w.sql(f"SELECT COUNT(*) FROM IVGASOF1.{t}")[0][0] for t in ("nodes", "rdf_labels", "rdf_props", "rdf_edges")}


# --------------------------------------------------------------------------- #
# scenario 1: by revision id and by seq
# --------------------------------------------------------------------------- #


@pytest.mark.xfail(strict=True, reason="spec 266: the as-of SQL answers the marked text of a string qualifier "
                   "('\\x01S1', CY_RPROP_AT), which the US1 readers' result decoding (266-typed-storage ad0583e5) reads "
                   "as the string; this branch's leaves the mark on")
def test_1_the_same_statements_as_of_three_revisions_and_the_head_give_the_hand_worked_answers(w):
    _, ra, rb, rc = _history(w)
    before = w.tables()
    meta_before = w.engine.ledger.meta()
    eng = w.engine
    for name, rev in (("A", ra), ("B", rb), ("C", rc)):
        for q, want in ((Q_PEOPLE, PEOPLE), (Q_KNOWS, KNOWS)):
            res = eng.execute_cypher(q, as_of=rev.revision_id)
            assert _rows(res) == want[name], f"{q} as of revision {name}"
            assert res.as_of.revision_id == rev.revision_id and res.as_of.seq == rev.seq
            assert res.as_of.selector == "revision_id"
        assert _rows(eng.execute_cypher(Q_COUNT, as_of=rev.seq)) == [(COUNT[name],)]
        assert eng.execute_cypher(Q_COUNT, as_of=rev.seq).as_of.selector == "seq"
    # the head, which is revision C, equals the live graph's own answer
    for q in (Q_PEOPLE, Q_KNOWS, Q_COUNT):
        live = _rows(eng.execute_cypher(q))
        assert _rows(eng.execute_cypher(q, as_of=AsOf.seq(rc.seq))) == live
    # nothing of the live graph, the head or the scratch tables changed
    assert w.tables() == before
    assert eng.ledger.meta()["head_seq"] == meta_before["head_seq"] == rc.seq
    assert eng.ledger.head().revision_id == rc.revision_id
    assert _scratch_rows(w) == {"nodes": 0, "rdf_labels": 0, "rdf_props": 0, "rdf_edges": 0}


def test_1b_a_second_connection_never_sees_the_scratch_rows_and_the_first_leaves_none_behind(w):
    _, ra, _, _ = _history(w)
    w.engine.execute_cypher(Q_PEOPLE, as_of=ra.seq)
    other = alt.connect()
    try:
        cur = other.cursor()
        cur.execute("SELECT COUNT(*) FROM IVGASOF1.nodes")
        assert cur.fetchone()[0] == 0
    finally:
        other.close()


# --------------------------------------------------------------------------- #
# scenario 2: by time
# --------------------------------------------------------------------------- #


def _ms(m):
    return datetime.fromtimestamp(m / 1000, tz=timezone.utc)


def test_2_a_time_is_served_by_the_revision_just_before_the_first_one_committed_later(w):
    genesis, ra, rb, rc = _history(w)
    eng = w.engine
    page = eng.ledger.history(limit=10)
    ms = {r.revision_id: r.committed_ms for r in page.revisions}
    assert ms[ra.revision_id] < ms[rb.revision_id] < ms[rc.revision_id]
    # just before B's commit: A answers
    served_a = eng.execute_cypher(Q_PEOPLE, as_of=_ms(ms[rb.revision_id] - 1))
    assert _rows(served_a) == PEOPLE["A"] and served_a.as_of.revision_id == ra.revision_id
    assert served_a.as_of.selector == "time" and served_a.as_of.commit_time_ms == ms[ra.revision_id]
    # at B's commit time, B answers
    assert _rows(eng.execute_cypher(Q_PEOPLE, as_of=_ms(ms[rb.revision_id]))) == PEOPLE["B"]
    # at C's commit time, C answers; a day after, the head answers
    at_c = eng.execute_cypher(Q_PEOPLE, as_of=_ms(ms[rc.revision_id]))
    assert _rows(at_c) == PEOPLE["C"] and at_c.as_of.revision_id == rc.revision_id
    later = eng.execute_cypher(Q_PEOPLE, as_of=AsOf.time(_ms(ms[rc.revision_id]) + timedelta(days=1)))
    assert _rows(later) == PEOPLE["C"] and later.as_of.revision_id == rc.revision_id
    # an ISO string with an offset names the same instant
    iso = (_ms(ms[rc.revision_id]) + timedelta(days=1)).isoformat()
    assert eng.execute_cypher(Q_COUNT, as_of=AsOf.time(iso)).as_of.revision_id == rc.revision_id


# --------------------------------------------------------------------------- #
# scenarios 3 and 4: no graph yet, an unknown revision
# --------------------------------------------------------------------------- #


def test_3_a_time_before_the_genesis_commit_says_there_was_no_graph_yet(w):
    genesis, *_ = _history(w)
    with pytest.raises(NoGraphYetError, match="no graph"):
        w.engine.execute_cypher(Q_COUNT, as_of=_ms(genesis.committed_ms - 1))


def test_4_a_revision_that_is_not_in_the_ledger_is_an_unknown_revision(w):
    _, _, _, rc = _history(w)
    with pytest.raises(UnknownRevisionError):
        w.engine.execute_cypher(Q_COUNT, as_of="no-such-revision")
    with pytest.raises(UnknownRevisionError):
        w.engine.execute_cypher(Q_COUNT, as_of=rc.seq + 1)


# --------------------------------------------------------------------------- #
# scenario 5: writes
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "text",
    [
        "CREATE (n:Person {name: 'Zed'})",
        f"MERGE (n:Person {{id: '{P}z'}})",
        f"MATCH (n {{id: '{A_}'}}) SET n.age = 99",
        f"MATCH (n {{id: '{A_}'}}) DETACH DELETE n",
        f"MATCH (n {{id: '{A_}'}}) REMOVE n.age",
    ],
)
def test_5_a_write_clause_is_refused_and_nothing_is_written(w, text):
    _, _, rb, rc = _history(w)
    before, head = w.tables(), w.engine.ledger.head().revision_id
    with pytest.raises(AsOfWriteRefusedError):
        w.engine.execute_cypher(text, as_of=rb.revision_id)
    assert w.tables() == before and w.engine.ledger.head().revision_id == head == rc.revision_id


# --------------------------------------------------------------------------- #
# scenario 6: over the bound
# --------------------------------------------------------------------------- #


def test_6_a_graph_over_the_reconstruction_bound_is_refused_with_the_bound_and_the_estimate(w):
    led = w.engine.ledger
    led.enable(recon_bound=3)
    rev = _commit(w, lambda c: (c.create_node(A_), c.create_node(B_), c.create_node(C_), c.create_node(D_)))
    with pytest.raises(AsOfTooLargeError) as ei:
        w.engine.execute_cypher(Q_COUNT, as_of=rev.seq)
    assert ei.value.bound == 3 and ei.value.estimate == 4


# --------------------------------------------------------------------------- #
# scenario 7: no scope, no change
# --------------------------------------------------------------------------- #


def test_7_without_the_scope_the_ledger_is_not_read_and_the_answer_is_the_live_one(w, monkeypatch):
    _history(w)
    led = w.engine.ledger

    def boom(*a, **k):
        raise AssertionError("the ledger was read")

    monkeypatch.setattr(type(led), "read_as_of", boom)
    monkeypatch.setattr(type(led), "resolve_as_of", boom)
    assert _rows(w.engine.execute_cypher(Q_PEOPLE)) == PEOPLE["C"]
    assert _rows(w.engine.execute_cypher(Q_PEOPLE, parameters={})) == PEOPLE["C"]


# --------------------------------------------------------------------------- #
# scenario 8: redaction
# --------------------------------------------------------------------------- #


def test_8_after_a_redaction_the_redacted_content_is_absent_and_the_result_says_so(w):
    led = w.engine.ledger
    led.enable()
    keep = _commit(w, lambda c: c.create_node(f"{P}keep", ["Person"], {"name": "Kay"}))
    tenant = f"{P}acme"
    made = _commit(
        w,
        lambda c: (
            c.create_node(f"{tenant}|n1", ["Person"], {"name": "Zed"}),
            c.create_node(f"{tenant}|n2", ["Person"], {"name": "Yan"}),
        ),
    )
    q = "MATCH (n:Person) WHERE id(n) STARTS WITH 'v472' RETURN n.name AS name ORDER BY name"
    res = w.engine.execute_cypher(q, as_of=made.seq)
    assert _rows(res) == [("Kay",), ("Yan",), ("Zed",)] and not res.as_of.redaction_touched
    for nid in (f"{tenant}|n1", f"{tenant}|n2"):
        w.engine.delete_node(nid)  # erase the live rows first: a redaction refuses a target that is live
    receipt = led.redact(None, prefix=tenant)
    assert receipt.revisions_touched >= 1
    res = w.engine.execute_cypher(q, as_of=made.seq)
    assert _rows(res) == [("Kay",)]
    assert res.as_of.redaction_touched and made.seq in res.as_of.redacted_seqs
    # a read at the revision before the redacted one is not touched
    early = w.engine.execute_cypher(q, as_of=keep.seq)
    assert _rows(early) == [("Kay",)] and not early.as_of.redaction_touched


# --------------------------------------------------------------------------- #
# scenario 9 and story 2 scenario 6: unreadable items
# --------------------------------------------------------------------------- #


def _with_unreadable(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    rev = _commit(
        w,
        lambda c: (
            c.create_node(n, ["Person"], {"value": "x", "empty": "", "gone": "y"}),
            c.create_node(f"{P}m", ["Person"], {"name": "Mo"}),
        ),
    )
    rev2 = _commit(
        w,
        lambda c: (
            c.mark_property_unreadable(n, "unreadable", "timeout", detail="no answer"),
            c.remove_property(n, "gone"),
        ),
    )
    return n, rev, rev2


def test_9_an_answer_that_depends_on_an_unreadable_item_fails_naming_it(w):
    n, _, rev2 = _with_unreadable(w)
    with pytest.raises(AsOfUnreadableError) as ei:
        w.engine.execute_cypher(f"MATCH (n {{id: '{n}'}}) RETURN n.unreadable AS v", as_of=rev2.seq)
    assert ei.value.items == [("node", n, "prop:unreadable")]
    assert n in str(ei.value) and "prop:unreadable" in str(ei.value)
    # it never answers with fewer rows as though the item were not there
    with pytest.raises(AsOfUnreadableError):
        w.engine.execute_cypher("MATCH (n) WHERE n.unreadable IS NULL RETURN count(n) AS c", as_of=rev2.seq)


def test_9b_a_statement_that_does_not_read_the_item_runs_and_names_what_it_left_out(w):
    n, _, rev2 = _with_unreadable(w)
    res = w.engine.execute_cypher(f"MATCH (n {{id: '{n}'}}) RETURN n.value AS v", as_of=rev2.seq)
    assert _rows(res) == [("x",)]
    assert res.as_of.unreadable_items == (("node", n, "prop:unreadable"),) and res.as_of.unreadable_depended_on == ()


def test_9c_four_items_are_four_different_answers_as_of_a_revision(w):
    """The independent test of story 2: a value, the empty string, unreadable, absent."""
    n, _, rev2 = _with_unreadable(w)
    q = (
        f"MATCH (n {{id: '{n}'}}) RETURN n.value AS value, n.empty AS empty, n.unreadable AS unreadable, "
        "n.gone AS gone"
    )
    res = w.engine.execute_cypher(q, as_of=rev2.seq, unreadable="marker")
    [(value, empty, unreadable, gone)] = _rows(res)
    assert value == "x"
    assert empty == ""  # the empty string, not null and not the marker
    assert unreadable is UNREADABLE
    assert gone is None  # removed: absent
    assert res.as_of.unreadable_depended_on == (("node", n, "prop:unreadable"),)


def test_9d_the_unreadable_item_is_a_value_before_it_was_marked_and_absent_from_the_marker_only_after(w):
    n, rev, rev2 = _with_unreadable(w)
    before = w.engine.execute_cypher(f"MATCH (x {{id: '{n}'}}) RETURN x.value AS v", as_of=rev.seq)
    assert _rows(before) == [("x",)] and before.as_of.unreadable_items == ()


# --------------------------------------------------------------------------- #
# what a reconstruction cannot answer
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "text",
    [
        "MATCH p = shortestPath((a {id:'v472a'})-[*]-(b {id:'v472b'})) RETURN length(p) AS l",
        "CALL db.labels() YIELD label RETURN label",
        "MATCH (a)-[r:KNOWS]->(b) WHERE r.ts >= 1 RETURN b.id",
    ],
)
def test_10_what_a_reconstruction_cannot_answer_is_refused_by_name_not_answered_from_the_live_graph(w, text):
    _, ra, _, _ = _history(w)
    with pytest.raises(AsOfUnsupportedError):
        w.engine.execute_cypher(text, as_of=ra.seq)
