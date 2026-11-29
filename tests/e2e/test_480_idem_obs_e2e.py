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


# --------------------------------------------------------------------------- #
# story 8: a revision says where its state was read from
# --------------------------------------------------------------------------- #

CONN = {"kind": "native-api", "endpoint": "plant-a-primary", "namespace": "PROD"}
READ_A = 1_700_000_000_123


def _obs_row(w, seq):
    """The three observation columns of one revision row, as the table holds them."""
    [row] = w.sql(f"SELECT obs_instance, obs_connection, obs_read_ms FROM {w.schema}.ledger_revisions WHERE seq = ?", [seq])
    return row


def _inspect(w):
    return {e["seq"]: e for e in w.engine.ledger._chain_call("Inspect", 1, 1000)["revisions"]}


def test_10_a_commit_with_an_observation_reads_back_with_all_three_fields_and_the_columns_hold_them(w):
    import json

    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    res = _commit(w, lambda c: c.create_node(n, ["L"], {"k": "v"}),
                  observation={"instance": "plant-a", "connection": CONN, "read_ms": READ_A})
    rev = res.revision
    for info in (rev, led.get_revision(rev.revision_id).info, led.history(after_seq=rev.seq - 1, limit=1).revisions[0]):
        assert info.observation is not None
        assert (info.observation.instance, info.observation.connection, info.observation.read_ms) == (
            "plant-a", CONN, READ_A)
    inst, conn, read_ms = _obs_row(w, rev.seq)
    assert inst == "plant-a" and json.loads(conn) == CONN and int(read_ms) == READ_A
    # the read time is the caller's; the commit time is the system's and is not it
    assert rev.committed_ms != READ_A and rev.committed_ms > 1_700_000_000_000 + 10**9


def test_11_a_revision_without_an_observation_has_none_and_nothing_is_defaulted_from_the_connection(w):
    led = w.engine.ledger
    led.enable()
    rev = _commit(w, lambda c: c.create_node(f"{P}n")).revision
    assert rev.observation is None and led.get_revision(rev.revision_id).info.observation is None
    assert led.head().observation is None
    assert _obs_row(w, rev.seq) == (None, None, None)
    assert led.get_revision(rev.revision_id).info.conn_user == "_SYSTEM"  # the committing connection says its own thing


def test_12_history_filters_by_instance_in_the_query_in_sequence_order(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    seqs = {}
    for i, inst in enumerate(["plant-a", "plant-b", None, "plant-a", "plant-b", "plant-a"]):
        obs = None if inst is None else {"instance": inst, "read_ms": 10_000 - i}  # read times run backwards
        seqs[i] = _commit(w, lambda c, i=i: c.set_property(n, "k", str(i)) if i else c.create_node(n, None, {"k": "0"}),
                          observation=obs).revision.seq
    a = [seqs[0], seqs[3], seqs[5]]
    got = [r.seq for r in led.history(instance="plant-a").revisions]
    assert got == a  # by seq, not by the read time the caller gave
    assert [r.seq for r in led.history(instance="plant-b").revisions] == [seqs[1], seqs[4]]
    assert led.history(instance="nobody").revisions == []
    # the filter is applied before the page is cut: a page of one is the first match, not the first revision
    page = led.history(instance="plant-a", limit=1)
    assert [r.seq for r in page.revisions] == [a[0]] and page.next_after_seq == a[0]
    page2 = led.history(instance="plant-a", limit=1, after_seq=page.next_after_seq)
    assert [r.seq for r in page2.revisions] == [a[1]]
    assert [r.seq for r in led.history(instance="plant-a", descending=True).revisions] == a[::-1]
    # with the filter alone the unfiltered history also holds the others
    assert len(led.history(limit=100).revisions) == 1 + 6  # genesis and six


def test_13_observation_is_metadata_the_diff_the_state_and_the_chain_do_not_see_it(w):
    from iris_vector_graph.ledger.chain import chain_hash

    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    r1 = _commit(w, lambda c: c.create_node(n, None, {"k": "v"}),
                 observation={"instance": "plant-a", "connection": CONN, "read_ms": 1}).revision
    _commit(w, lambda c: c.set_property(n, "k", "w"), observation={"instance": "plant-b", "read_ms": 2})
    r3 = _commit(w, lambda c: c.set_property(n, "k", "v"), observation={"instance": "plant-c", "read_ms": 3}).revision
    # the same state at two revisions that differ only in where it was read from: the diff is empty, the roots equal
    assert led.diff(r1.revision_id, r3.revision_id).entries == []
    assert led.state_root(r1.revision_id) == led.state_root(r3.revision_id)
    assert led.verify().ok
    # the chain hash is a function of the chained facts alone: recompute it without any observation field
    stored = _inspect(w)
    for r in (r1, r3):
        e = stored[r.seq]
        link = e["chain"]
        want = chain_hash(link["prev"], r.seq, e["kind"], e["committed_ms"], e["actor"], e["actor_type"], e["conn_user"],
                          e["op_count"], link["state_root"], link["records_digest"])
        assert link["hash"] == want


def test_14_a_redaction_clears_the_observation_with_the_free_text_and_no_chain_hash_moves(w):
    led = w.engine.ledger
    led.enable()
    keep, gone = f"{P}keep|a", f"{P}gone|a"
    obs = lambda inst: {"instance": inst, "connection": CONN, "read_ms": READ_A}  # noqa: E731
    _commit(w, lambda c: c.create_node(keep, None, {"k": "v"}), observation=obs("tenant-keep"), message="kept")
    r_gone = _commit(w, lambda c: c.create_node(gone, None, {"k": "v"}), observation=obs("tenant-gone"),
                     message="erased", correlation_id="corr-gone").revision
    r_mixed = _commit(w, lambda c: (c.set_property(keep, "j", "1"), c.set_property(gone, "j", "2")),
                      observation=obs("tenant-mixed")).revision
    before = {s: e["chain"]["hash"] for s, e in _inspect(w).items()}
    assert _obs_row(w, r_gone.seq)[0] == "tenant-gone"

    w.engine.delete_nodes_by_prefix(f"{P}gone|")
    receipt = led.redact(None, prefix=f"{P}gone")
    assert receipt.complete

    for rev in (r_gone, r_mixed):  # each has a tombstone: its free text and its observation are gone
        info = led.get_revision(rev.revision_id).info
        assert info.observation is None and info.message is None and info.correlation_id is None
        assert _obs_row(w, rev.seq) == (None, None, None)
    assert [r.seq for r in led.history(instance="tenant-gone").revisions] == []
    assert [r.seq for r in led.history(instance="tenant-mixed").revisions] == []
    kept = [r for r in led.history().revisions if r.observation and r.observation.instance == "tenant-keep"]
    assert len(kept) == 1 and kept[0].message == "kept" and kept[0].observation.connection == CONN
    after = {s: e["chain"]["hash"] for s, e in _inspect(w).items()}
    for seq, h in before.items():
        assert after[seq] == h
    assert led.verify().ok


CREDENTIAL_SHAPES = [
    {"kind": "jdbc", "password": "hunter2-v472"},
    {"dsn": "Server=db;Uid=admin;Pwd=hunter2-v472"},
    {"endpoint": "jdbc:iris://admin:hunter2-v472@db.example.org:1972/USER"},
    {"endpoint": "https://db.example.org/api?access_token=hunter2-v472"},
    {"clientSecret": "hunter2-v472"},
    {"header": "Bearer hunter2-v472-hunter2"},
    {"id": "AKIAIOSFODNN7EXAMPLE"},
    {"note": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"},
    {"pem": "-----BEGIN RSA PRIVATE KEY-----MIIEow"},
    {"id": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"},
    {"endpoint": "admin:hunter2-v472@db.example.org"},
]


def test_15_a_descriptor_holding_a_credential_is_refused_and_no_credential_shape_reaches_the_ledger(w):
    from iris_vector_graph.ledger.errors import ObservationCredentialError

    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    head = _commit(w, lambda c: c.create_node(n, None, {"k": "v"}), observation={"instance": "plant-a", "connection": CONN})
    rows_before = _rows(w)
    for shape in CREDENTIAL_SHAPES:
        with pytest.raises(ObservationCredentialError):
            _commit(w, lambda c: c.set_property(n, "k", "x"), observation={"instance": "plant-a", "connection": shape})
    assert len(CREDENTIAL_SHAPES) >= 10
    assert _rows(w) == rows_before and led.head().revision_id == head.revision.revision_id
    # nothing the refused changesets carried is in the revision table, in any column
    dump = " ".join(str(v) for row in w.sql(f"SELECT * FROM {w.schema}.ledger_revisions") for v in row)
    for secret in ("hunter2", "AKIAIOSFODNN7", "eyJhbGci", "PRIVATE KEY", "wJalrXUtnFEMI"):
        assert secret not in dump


def test_16_an_unchanged_commit_stores_no_observation_and_a_replay_keeps_the_first_one(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    first = _commit(w, lambda c: c.create_node(n, None, {"k": "v"}), idempotency_key="obs-1",
                    observation={"instance": "plant-a", "read_ms": 5}).revision
    rows_before = _rows(w)
    res = _commit(w, lambda c: c.set_property(n, "k", "v"), observation={"instance": "plant-z", "read_ms": 9})
    assert res.unchanged is True and res.revision.revision_id == first.revision_id
    assert res.revision.observation.instance == "plant-a"  # the head's own, not the discarded call's
    assert _rows(w) == rows_before and led.history(instance="plant-z").revisions == []
    # the same request again, read at another time: a replay, and the revision keeps what it was committed with
    again = _commit(w, lambda c: c.create_node(n, None, {"k": "v"}), idempotency_key="obs-1",
                    observation={"instance": "plant-z", "read_ms": 9})
    assert again.replayed is True and again.revision.observation.instance == "plant-a"
    assert _obs_row(w, first.seq)[0] == "plant-a"


def test_17_a_non_ascii_instance_label_and_descriptor_round_trip_and_filter(w):
    led = w.engine.ledger
    led.enable()
    label = "Werk Zürich – Ost ✓"
    conn = {"kind": "native-api", "endpoint": "zürich-primär"}
    rev = _commit(w, lambda c: c.create_node(f"{P}n"), observation={"instance": label, "connection": conn}).revision
    got = led.history(instance=label).revisions
    assert [r.seq for r in got] == [rev.seq]
    assert got[0].observation.instance == label and got[0].observation.connection == conn
