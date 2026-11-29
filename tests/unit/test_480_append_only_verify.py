"""Spec 265 story 7: what `verify()` says about tombstones. No IRIS.

Same fake server and patched replay reads as tests/unit/test_480_ledger_state_root_check.py. A tombstone keeps the digest
of the record it replaced, so the chain cannot see one; the redaction revision's account is what can, and `verify()`
carries that as a finding of its own beside the chain, the roots and the store.
"""

# ruff: noqa: F811  (the fixture is imported, so each case names it as an argument)

from iris_vector_graph.ledger import replay as R
from iris_vector_graph.ledger.replay import MutationRecord
from tests.unit.test_480_ledger_state_root_check import (  # noqa: F401  (the fixture and the helpers are theirs)
    _history_world,
    _reference_roots,
    _server_with_roots,
    with_records,
)
from tests.unit.test_480_ledger_verify_chain import _ledger


def _tombstone(seq, ordinal):
    return MutationRecord(
        seq=seq, ordinal=ordinal, op="redacted", entity_kind="", entity_id="", attr="", prior=None, new=None, graph=None,
        digest="a" * 64, redacted_op="set_prop",
    )


def _names(at, seq, count, ordinal=1):
    return MutationRecord(
        seq=at, ordinal=ordinal, op="redact", entity_kind="revision", entity_id=str(seq), attr="", prior=None,
        new=str(count), graph=None,
    )


def _verify(with_records, records):
    history = _history_world(with_records, n=9)
    with_records["records"] = records(with_records["records"])
    srv = _server_with_roots(history, _reference_roots(history))
    led, _ = _ledger(srv)
    return led.verify(), srv


def _swap_for_tombstone(records, seq):
    """The history with its first record of ``seq`` replaced by a tombstone, as an edit of the store would."""
    out, done = [], False
    for r in records:
        if r.seq == seq and not done:
            out.append(_tombstone(r.seq, r.ordinal))
            done = True
        else:
            out.append(r)
    assert done, f"revision {seq} holds no record to replace"
    return out


def test_a_history_with_no_tombstone_has_an_ok_account(with_records):
    report, _ = _verify(with_records, lambda recs: recs)
    assert report.redactions.ok and report.redactions.tombstones == 0
    assert report.ok


def test_a_tombstone_no_redaction_revision_accounts_for_fails_verify_though_chain_and_store_hold(with_records):
    def edit(recs):
        # revision 4 has a record; replace it by a tombstone and make no redaction revision to explain it
        return _swap_for_tombstone(recs, 4)

    report, srv = _verify(with_records, edit)
    assert report.chain.intact and report.result == "equal"
    assert not report.redactions.ok and not report.ok
    [f] = report.redactions.failures
    assert (f.kind, f.seq, f.found, f.expected) == ("tombstone_unaccounted", 4, "1", "0")
    assert srv.recorded() == ["redaction_unaccounted"]


def test_a_tombstone_a_redaction_revision_names_passes(with_records):
    def edit(recs):
        recs = _swap_for_tombstone(recs, 4)
        # revision 9 plays the redaction: it holds the account of revision 4
        return recs + [_names(9, 4, 1, ordinal=77)]

    report, _ = _verify(with_records, edit)
    assert report.redactions.ok and report.redactions.tombstones == 1 and report.redactions.redaction_revisions == [9]


def test_verify_does_not_read_the_records_a_second_time_for_the_account(with_records, monkeypatch):
    history = _history_world(with_records, n=9)
    inner = R.iter_records_sql  # the fixture's fake
    calls = []

    def counting(conn, schema, a, b, **kw):
        calls.append((a, b))
        return inner(conn, schema, a, b, **kw)

    monkeypatch.setattr(R, "iter_records_sql", counting)
    led, _ = _ledger(_server_with_roots(history, _reference_roots(history)))
    led.verify()
    assert len(calls) == 1, f"the replay read the records {len(calls)} times"


def test_the_account_is_not_asked_for_while_a_redaction_runs(with_records):
    history = _history_world(with_records, n=9)
    led, _ = _ledger(_server_with_roots(history, _reference_roots(history)))
    led.redaction_in_progress = lambda: {"in_progress": True}
    report = led.verify()
    assert report.result == "redaction_in_progress" and report.redactions is None
