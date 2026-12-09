"""Spec 265 FR-009, FR-005b, FR-042, FR-043: the recorded state root and what verify() makes of it. No IRIS.

* the root a replay gives after each revision (`roots_by_revision`) is the root of the reconstruction at that revision,
  on random histories that include operations the server would refuse, tombstones and unreadable marks;
* `check_roots` classifies each revision with a recorded root as ok, mismatch (a failure naming the seq, the root found
  and the one recorded), or redacted (a redaction revision names it), and counts the ones with no recorded root;
* the redaction revision's note of the revisions whose roots can no longer be recomputed is read back as a set of seqs;
* `verify()` carries the finding on its report, separate from the chain and the store.
"""

import json
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.ledger import chain as C
from iris_vector_graph.ledger import client as CL
from iris_vector_graph.ledger import replay as R
from iris_vector_graph.ledger import state_root as SR
from iris_vector_graph.ledger.replay import GraphState, MutationRecord
from tests.helpers.ledger_histories import flat, random_history
from tests.unit.test_480_ledger_verify_chain import FakeServer, _ledger


def _reference_roots(history):
    """The root of the reconstruction at the end of each revision: a whole-state computation, no tracker."""
    out, state = {}, GraphState()
    for seq, revision in enumerate(history, 1):
        for r in revision:
            state.apply(r)
        out[seq] = SR.state_root_of(state)
    return out


@pytest.mark.parametrize("seed", range(12))
def test_roots_by_revision_is_the_root_of_the_reconstruction_after_each_revision(seed):
    history = random_history(seed)
    assert SR.roots_by_revision(flat(history)) == _reference_roots(history)


@pytest.mark.parametrize("seed", range(4))
def test_asking_for_some_revisions_gives_the_same_roots_for_them(seed):
    history = random_history(seed)
    want = _reference_roots(history)
    pick = {3, 10, 11, 25, len(history)}
    assert SR.roots_by_revision(flat(history), wanted=pick) == {s: want[s] for s in pick}


def test_a_wanted_revision_with_no_records_has_the_root_of_the_one_before():
    history = random_history(1, revisions=6)
    want = _reference_roots(history)
    records = [r for r in flat(history) if r.seq != 4]  # revision 4 wrote nothing
    got = SR.roots_by_revision(records, wanted={3, 4, 5})
    assert got[4] == got[3] == want[3]
    assert got[5] != got[4] or want[5] == want[3]


def test_the_replay_of_roots_leaves_the_graph_state_it_built_for_the_comparison():
    history = random_history(5)
    state, roots, redacted = SR.replay_with_roots(iter(flat(history)), wanted={len(history)})
    ref = GraphState()
    for r in flat(history):
        ref.apply(r)
    assert state.as_comparable() == ref.as_comparable()
    assert roots[len(history)] == SR.state_root_of(ref)


# --------------------------------------------------------------------------- #
# what a redaction revision says
# --------------------------------------------------------------------------- #


def _note(seq, ordinal, first, last):
    return MutationRecord(seq, ordinal, "redact", "revision", str(first), "state_root", None, str(last), None, ["redaction"])


def test_the_redaction_note_is_read_as_the_seqs_of_its_runs():
    records = [
        MutationRecord(9, 1, "redact", "revision", "4", "", None, "2", None, ["redaction"]),  # the older kind: a revision count
        _note(9, 2, 5, 7),
        _note(9, 3, 12, 12),
    ]
    assert SR.redacted_root_seqs(records) == {5, 6, 7, 12}
    assert SR.redacted_root_seqs([]) == set()


def test_a_note_that_is_not_in_a_redaction_revision_is_ignored():
    # only an `op` of `redact` on a `revision` entity says anything about roots
    odd = MutationRecord(3, 1, "set_prop", "revision", "5", "state_root", None, "9", None, [])
    assert SR.redacted_root_seqs([odd]) == set()


def test_a_note_with_a_reversed_or_unreadable_range_is_an_error_not_a_guess():
    with pytest.raises(ValueError):
        SR.redacted_root_seqs([_note(9, 1, 7, 5)])
    with pytest.raises(ValueError):
        SR.redacted_root_seqs([MutationRecord(9, 1, "redact", "revision", "x", "state_root", None, "7", None, [])])


# --------------------------------------------------------------------------- #
# the classification
# --------------------------------------------------------------------------- #

R1, R2, R3 = "1" * 64, "2" * 64, "3" * 64


def test_every_recorded_root_that_the_replay_reproduces_is_ok():
    rep = SR.check_roots(4, {1: R1, 2: R2, 4: R3}, {1: R1, 2: R2, 4: R3}, set())
    assert rep.status == "ok" and rep.failures == [] and rep.checked == 3
    assert rep.not_recorded == 1 and rep.redacted == []


def test_a_root_the_replay_does_not_reproduce_names_the_seq_and_both_roots():
    rep = SR.check_roots(3, {1: R1, 2: R2, 3: R3}, {1: R1, 2: R3, 3: R3}, set())
    assert rep.status == "mismatch" and not rep.ok
    [f] = rep.failures
    assert (f.kind, f.seq, f.found, f.expected) == ("state_root_mismatch", 2, R3, R2)
    assert "revision 2" in str(f)


def test_a_root_a_redaction_names_is_redacted_not_a_failure():
    rep = SR.check_roots(3, {1: R1, 2: R2, 3: R3}, {1: R1, 2: R3, 3: R3}, {2})
    assert rep.status == "ok" and rep.ok and rep.failures == []
    assert rep.redacted == [2] and rep.checked == 3


def test_a_redaction_that_names_a_root_does_not_excuse_one_it_does_not_name():
    rep = SR.check_roots(3, {1: R1, 2: R2, 3: R3}, {1: R2, 2: R3, 3: R3}, {2})
    assert [f.seq for f in rep.failures] == [1]
    assert rep.redacted == [2]


def test_a_redacted_root_that_the_replay_still_reproduces_is_ok_and_not_counted_redacted():
    rep = SR.check_roots(2, {1: R1, 2: R2}, {1: R1, 2: R2}, {1, 2})
    assert rep.redacted == [] and rep.status == "ok"


def test_a_ledger_with_no_recorded_root_has_status_none_and_is_not_a_failure():
    rep = SR.check_roots(5, {}, {}, set())
    assert rep.status == "none" and rep.ok and rep.not_recorded == 5 and rep.checked == 0


def test_a_recorded_root_beyond_the_head_is_a_failure():
    rep = SR.check_roots(2, {1: R1, 7: R2}, {1: R1}, set())
    assert [(f.kind, f.seq) for f in rep.failures] == [("state_root_beyond_head", 7)]


# --------------------------------------------------------------------------- #
# verify()
# --------------------------------------------------------------------------- #


def _server_with_roots(history, record_roots, skip=()):
    """A fake ledger server whose chain entries carry the roots of ``history`` (``record_roots``: seq -> root), with
    the chain hashes recomputed so that the chain itself is intact."""
    srv = FakeServer(n_revs=len(history))
    prev = C.ZERO_HASH
    for e in srv.entries:
        ch = e["chain"]
        root = "" if e["seq"] in skip else record_roots.get(e["seq"], "")
        ch["state_root"], ch["prev"] = root, prev
        ch["hash"] = C.chain_hash(
            prev, e["seq"], e["kind"], e["committed_ms"], e["actor"], e["actor_type"], e["conn_user"], e["op_count"],
            root, ch["records_digest"],
        )
        prev = ch["hash"]
    return srv


@pytest.fixture
def with_records(monkeypatch):
    holder = {}

    def fake_iter(conn, schema, a, b, **kw):
        return iter([r for r in holder["records"] if a <= r.seq <= b])

    monkeypatch.setattr(R, "iter_records_sql", fake_iter)
    monkeypatch.setattr(R, "read_canonical", lambda conn, schema, lookup=None, rel_markers=None: holder["canonical"])
    # the store comparison is not under test here (the histories are random and the store is the replay itself)
    monkeypatch.setattr(R, "compare", lambda replayed, canonical: ([], None))
    return holder


def _history_world(with_records, n=9, seed=3, tombstones=False):
    history = random_history(seed, revisions=n, tombstones=tombstones)
    with_records["records"] = flat(history)
    state = GraphState()
    for r in flat(history):
        state.apply(r)
    R._drop_temporal_marked(state)
    with_records["canonical"] = state
    return history


def test_verify_reports_the_roots_beside_the_chain_and_the_store(with_records):
    history = _history_world(with_records)
    srv = _server_with_roots(history, _reference_roots(history))
    led, _ = _ledger(srv)
    report = led.verify()
    assert report.roots.status == "ok" and report.roots.checked == len(history)
    assert report.chain.intact and report.result == "equal" and report.ok


def test_verify_names_a_recorded_root_that_the_replay_does_not_reproduce(with_records):
    history = _history_world(with_records)
    roots = _reference_roots(history)
    roots[5] = "f" * 64
    led, _ = _ledger(_server_with_roots(history, roots))
    report = led.verify()
    assert report.roots.status == "mismatch" and not report.ok
    [f] = report.roots.failures
    assert (f.seq, f.expected, f.found) == (5, "f" * 64, _reference_roots(history)[5])
    assert report.chain.intact and report.result == "equal"  # three findings, not one


def test_verify_counts_the_revisions_that_have_no_recorded_root(with_records):
    history = _history_world(with_records, n=9)
    roots = _reference_roots(history)
    led, _ = _ledger(_server_with_roots(history, roots, skip=(1, 2, 3)))
    report = led.verify()
    assert report.roots.status == "ok" and report.roots.not_recorded == 3 and report.roots.checked == 6


def test_verify_calls_a_root_redacted_when_a_redaction_revision_names_it(with_records):
    history = _history_world(with_records, n=9)
    roots = _reference_roots(history)
    wrong = {**roots, 6: "e" * 64, 7: "d" * 64}
    with_records["records"] = with_records["records"] + [_note(9, 99, 6, 7)]
    led, _ = _ledger(_server_with_roots(history, wrong))
    report = led.verify()
    assert report.roots.status == "ok" and report.roots.redacted == [6, 7] and report.ok


def test_verify_without_any_recorded_root_does_not_replay_roots(with_records, monkeypatch):
    history = _history_world(with_records)
    called = []
    monkeypatch.setattr(SR, "replay_with_roots", lambda *a, **k: called.append(1))
    led, _ = _ledger(FakeServer(n_revs=len(history)))
    report = led.verify()
    assert report.roots.status == "none" and called == [] and report.ok


def test_a_chain_read_that_fails_is_not_a_clean_roots_finding(with_records):
    history = _history_world(with_records)
    srv = _server_with_roots(history, _reference_roots(history))
    srv.fail = {"Inspect": True}
    led, _ = _ledger(srv)
    with pytest.raises(R.LedgerVerificationReadError):
        led.verify()
