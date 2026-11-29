"""4.8.0 (spec 265 stories 6 and 8): recording the same state again creates nothing; a revision says where its state
was read from. Live.

Needs a scratch namespace for IVG_NAMESPACE (an IVG470IO-style name made by scripts/dev/make_scratch_namespace.py) with
the classes deployed: the commit path is ObjectScript (Graph.KG.Ledger, Graph.KG.LedgerRevision, Graph.KG.LedgerStats,
Graph.KG.LedgerRedact). Reuses the world of test_472_ledger_verify_graph_e2e (the ledger reset before and after each
case, ids starting `v472`).

The answers are written by hand from what each case built; the database is read after the call (revision rows through
SQL, the chain and the idempotency bindings through the server), never taken from the response alone.
"""

from __future__ import annotations

import threading

import pytest

from iris_vector_graph import IRISGraphEngine
from iris_vector_graph.ledger import Changeset
from iris_vector_graph.ledger.errors import StaleHeadError
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472"


@pytest.fixture()
def w(world):  # noqa: F811
    world.reset()
    yield world
    world.reset()


def _commit(w, build, actor="user:ada", **kw):
    cs = Changeset(actor=actor, actor_type="human", **kw)
    build(cs)
    return w.engine.ledger.commit(cs)


def _rows(w):
    """Every revision row, by seq: what the table holds."""
    return w.sql(f"SELECT seq, revision_id, op_count FROM {w.schema}.ledger_revisions ORDER BY seq")


def _chain(w):
    """The head's anchor and, for every revision, its chain entry (prev, hash, state root, record digest), from the
    server: what a no-op must leave exactly as it was."""
    led = w.engine.ledger
    a = led.anchor()
    revs = led._chain_call("Inspect", 1, 1000)["revisions"]
    return (a.seq, a.hash), [(r["seq"], r["chain"]) for r in revs]


def _stats(w):
    rows = w.sql(f"SELECT commits_ok, unchanged_commits FROM {w.schema}.ledger_stats")
    assert len(rows) == 1
    return int(rows[0][0] or 0), int(rows[0][1] or 0)


def _bound(w, key):
    return bool(w.native.isDefined("^IVG.Ledger", "idem", key))


# --------------------------------------------------------------------------- #
# story 6
# --------------------------------------------------------------------------- #


def test_1_a_changeset_that_changes_nothing_creates_no_revision_and_says_so(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    first = _commit(w, lambda c: c.create_node(n, ["L"], {"k": "v"}), idempotency_key="first").revision
    before_rows, before_chain, before_stats = _rows(w), _chain(w), _stats(w)

    # a different request (no key, then another key) that sets the same label and property
    for key in (None, "second"):
        res = _commit(w, lambda c: (c.add_label(n, "L"), c.set_property(n, "k", "v")), idempotency_key=key)
        assert res.unchanged is True and res.replayed is False
        # it answers with the head, the revision the first commit made
        assert res.revision.revision_id == first.revision_id and res.revision.seq == first.seq
        assert led.head().revision_id == first.revision_id

    # the database after the calls: no new row, no chain entry moved, no root changed
    assert _rows(w) == before_rows
    assert _chain(w) == before_chain
    commits_ok, unchanged = _stats(w)
    assert commits_ok == before_stats[0]
    assert unchanged == before_stats[1] + 2  # scenario 4: the counter rose, the revision count did not
    assert led.verify().ok
    assert led.history().revisions[-1].seq == first.seq
    # a key never binds to a commit that created nothing (scenario 5)
    assert not _bound(w, "second")
    assert _bound(w, "first")


def test_2_a_changeset_that_changes_something_and_something_not_creates_one_revision_for_the_change_only(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    first = _commit(w, lambda c: c.create_node(n, ["L"], {"k": "v"})).revision
    res = _commit(w, lambda c: (c.add_label(n, "L"), c.set_property(n, "k", "v"), c.set_property(n, "j", "new")))
    assert res.unchanged is False
    assert res.revision.seq == first.seq + 1
    assert res.revision.op_count == 1  # the one change; the two no-ops left no record
    [r] = led.get_revision(res.revision.revision_id).records
    assert (r.op, r.entity_id, r.attr, r.new) == ("set_prop", n, "j", "new")
    assert [row[0] for row in _rows(w)][-1] == first.seq + 1


def test_3_marking_an_unreadable_item_unreadable_again_with_another_reason_is_unchanged(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    _commit(w, lambda c: c.create_node(n, None, {"k": "v"}))
    marked = _commit(w, lambda c: c.mark_property_unreadable(n, "k", "timeout")).revision
    again = _commit(w, lambda c: c.mark_property_unreadable(n, "k", "refused", detail="a different reason"))
    assert again.unchanged is True and again.revision.revision_id == marked.revision_id
    assert led.head().revision_id == marked.revision_id
    assert led.unreadable_items()[0]["reason"] == "timeout"  # the first mark stays; the reason is not state


def test_4_the_status_report_counts_unchanged_commits_apart_from_revisions(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    _commit(w, lambda c: c.create_node(n, ["L"], {"k": "v"}))
    c0 = led.stats()
    _commit(w, lambda c: c.add_label(n, "L"))
    c1 = led.stats()
    assert (c1.commits_ok, c1.unchanged_commits) == (c0.commits_ok, c0.unchanged_commits + 1)
    st = w.engine.status().ledger
    assert (st.commits_ok, st.unchanged_commits) == (c1.commits_ok, c1.unchanged_commits)
    assert st.to_dict()["unchanged_commits"] == c1.unchanged_commits


def test_5_a_key_submitted_again_after_an_unchanged_commit_is_unchanged_again_and_is_free_for_a_real_change(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    _commit(w, lambda c: c.create_node(n, ["L"], {"k": "v"}))
    for _ in range(2):
        res = _commit(w, lambda c: c.set_property(n, "k", "v"), idempotency_key="reused")
        assert res.unchanged is True
    assert not _bound(w, "reused")
    # the same key, a different payload that does change something: a new revision, no idempotency conflict
    res = _commit(w, lambda c: c.set_property(n, "k", "w"), idempotency_key="reused")
    assert res.unchanged is False and res.replayed is False
    assert _bound(w, "reused")
    # and now it is a bound key: the same payload replays
    again = _commit(w, lambda c: c.set_property(n, "k", "w"), idempotency_key="reused")
    assert again.replayed is True and again.unchanged is False


def test_6_unchanged_is_decided_against_the_head_at_serialization_not_an_earlier_read(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    _commit(w, lambda c: c.create_node(n, None, {"k": "v"}))
    # k=v is the head state: recording it is unchanged ...
    assert _commit(w, lambda c: c.set_property(n, "k", "v")).unchanged is True
    # ... another writer changes k, and the same changeset is now a change
    other = _commit(w, lambda c: c.set_property(n, "k", "w"), actor="user:bob").revision
    res = _commit(w, lambda c: c.set_property(n, "k", "v"))
    assert res.unchanged is False
    assert res.revision.seq == other.seq + 1 and res.revision.op_count == 1
    [r] = led.get_revision(res.revision.revision_id).records
    assert (r.prior, r.new) == ("w", "v")


def test_7_expected_head_still_decides_first_a_stale_head_is_refused_even_for_a_no_op(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    first = _commit(w, lambda c: c.create_node(n, None, {"k": "v"})).revision
    # a matching expected_head with a no-op: unchanged, answers the head
    res = _commit(w, lambda c: c.set_property(n, "k", "v"), expected_head=first.revision_id)
    assert res.unchanged is True and res.revision.revision_id == first.revision_id
    second = _commit(w, lambda c: c.set_property(n, "k", "x")).revision
    with pytest.raises(StaleHeadError):
        _commit(w, lambda c: c.set_property(n, "k", "x"), expected_head=first.revision_id)
    assert led.head().revision_id == second.revision_id


def test_8_identical_changesets_from_many_connections_create_exactly_one_revision(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    _commit(w, lambda c: c.create_node(n, None, {"base": "1"}))
    start_seq = led.head().seq
    outcomes, errors = [], []

    def worker(i):
        try:
            conn = alt.connect()
            try:
                eng = IRISGraphEngine(conn, namespace=alt.NS, schema_prefix=w.schema, embedding_dimension=alt.DIM)
                cs = Changeset(actor="user:ada", actor_type="human", idempotency_key=f"race-{i}")
                cs.set_property(n, "same", "state")
                outcomes.append(eng.ledger.commit(cs).unchanged)
            finally:
                conn.close()
        except Exception as e:  # noqa: BLE001  (collected, asserted empty below)
            errors.append(repr(e))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert sorted(outcomes) == [False] + [True] * 5
    assert [r[0] for r in _rows(w)][-1] == start_seq + 1
    assert led.head().op_count == 1


def test_9_an_unchanged_commit_on_a_ledger_not_yet_sealed_leaves_it_unsealed(w):
    """The seal a first commit makes (FR-006) is part of the commit's transaction; a commit that creates nothing takes
    it back, and its answer does not report a chain hash the rollback removes."""
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    first = _commit(w, lambda c: c.create_node(n, ["L"], {"k": "v"})).revision
    # make it a ledger from before 4.8.0: no chain entries, no state tree
    for sub in ("chain", "rd"):
        w.native.kill("^IVG.Ledger", sub)
    w.native.kill("^IVG.Ledger", "meta", "chained")
    rows_before = _rows(w)
    res = _commit(w, lambda c: c.set_property(n, "k", "v"))
    assert res.unchanged is True and res.revision.revision_id == first.revision_id
    assert (res.revision.chain_hash, res.revision.state_root) == (None, None)
    assert _rows(w) == rows_before  # no seal revision
    assert not w.native.isDefined("^IVG.Ledger", "chain", first.seq)
    # a commit that changes something seals first, then chains its own revision
    real = _commit(w, lambda c: c.set_property(n, "k", "w")).revision
    assert real.seq == first.seq + 2  # the seal, then this
    assert led.verify().ok
