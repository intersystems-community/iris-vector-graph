"""Spec 265 story 7: every tombstone is accounted for by a redaction revision. No IRIS.

A redaction turns records into tombstones that keep their digests, so the chain does not move. That also means a
tombstone written by anything else (an edit of the stored record, with the digest kept) leaves the chain intact. The
redaction revision is the account: one record per redacted revision, naming its seq and how many records were
tombstoned. ``check_redaction_account`` holds the tombstones the history holds to those accounts.

The cases build record lists by hand; the expected findings are written from what each list holds, not from the output.
"""

from __future__ import annotations

from iris_vector_graph.ledger.append_only import (
    RedactionAccount,
    check_redaction_account,
)
from iris_vector_graph.ledger.replay import MutationRecord


def rec(seq, ordinal, op="create_node", kind="node", eid="n", attr="", new=None):
    return MutationRecord(seq=seq, ordinal=ordinal, op=op, entity_kind=kind, entity_id=eid, attr=attr, prior=None, new=new, graph=None)


def tomb(seq, ordinal):
    return MutationRecord(
        seq=seq, ordinal=ordinal, op="redacted", entity_kind="", entity_id="", attr="", prior=None, new=None, graph=None,
        digest="d" * 64, redacted_op="create_node",
    )


def names(seq, count, at):
    """The record a redaction revision (``at``) holds for a revision it tombstoned records of."""
    return rec(at, 1, op="redact", kind="revision", eid=str(seq), new=str(count))


def note(first, last, at, ordinal=9):
    """The record naming a run of revisions whose state root can no longer be recomputed: not an account of tombstones."""
    return rec(at, ordinal, op="redact", kind="revision", eid=str(first), attr="state_root", new=str(last))


def test_a_history_with_no_redaction_has_no_tombstones_and_passes():
    report = check_redaction_account([rec(1, 1), rec(2, 1), rec(2, 2)])
    assert report.ok and report.tombstones == 0 and report.redaction_revisions == [] and report.failures == []


def test_a_redaction_that_names_every_tombstone_it_wrote_passes():
    records = [tomb(2, 1), rec(2, 2), tomb(3, 1), tomb(3, 2), rec(4, 1, op="set_prop"), names(2, 1, 5), names(3, 2, 5)]
    # revision 5 is the redaction: the account sorts by (seq, ordinal), so build it in order
    records.sort(key=lambda r: (r.seq, r.ordinal))
    report = check_redaction_account(records)
    assert report.ok, report.failures
    assert (report.tombstones, report.redaction_revisions) == (3, [5])


def test_a_tombstone_in_a_revision_no_redaction_names_is_found():
    report = check_redaction_account([rec(1, 1), tomb(2, 1), rec(3, 1)])
    assert not report.ok
    (f,) = report.failures
    assert (f.kind, f.seq, f.ordinal, f.found, f.expected) == ("tombstone_unaccounted", 2, 1, "1", "0")


def test_one_tombstone_more_than_the_redaction_wrote_is_found():
    # the redaction said it tombstoned one record of revision 2; two are tombstones: someone made the second
    records = [rec(1, 1), tomb(2, 1), tomb(2, 2), names(2, 1, 3)]
    records.sort(key=lambda r: (r.seq, r.ordinal))
    report = check_redaction_account(records)
    (f,) = report.failures
    assert (f.kind, f.seq, f.found, f.expected) == ("tombstone_unaccounted", 2, "2", "1")


def test_a_redacted_record_put_back_is_found():
    # the redaction said it tombstoned two records of revision 2; one of them is a readable record again
    records = [rec(1, 1), tomb(2, 1), rec(2, 2), names(2, 2, 3)]
    records.sort(key=lambda r: (r.seq, r.ordinal))
    report = check_redaction_account(records)
    (f,) = report.failures
    assert (f.kind, f.seq, f.found, f.expected) == ("redaction_undone", 2, "1", "2")


def test_a_redaction_that_names_a_revision_at_or_after_itself_is_found():
    records = [rec(1, 1), tomb(1, 2), names(1, 1, 1), rec(2, 1), names(5, 1, 2)]
    records.sort(key=lambda r: (r.seq, r.ordinal, r.op))
    report = check_redaction_account(records)
    kinds = sorted((f.kind, f.seq) for f in report.failures)
    assert ("redaction_names_future", 2) in kinds


def test_two_redactions_of_one_revision_add_their_counts():
    records = [tomb(1, 1), tomb(1, 2), rec(2, 1, op="redact", kind="revision", eid="1", new="1"),
               rec(3, 1, op="redact", kind="revision", eid="1", new="1")]
    assert check_redaction_account(records).ok


def test_the_note_naming_revisions_whose_root_cannot_be_recomputed_accounts_for_no_tombstone():
    records = [rec(1, 1), tomb(2, 1), names(2, 1, 3), note(1, 2, 3)]
    records.sort(key=lambda r: (r.seq, r.ordinal))
    report = check_redaction_account(records)
    assert report.ok and report.tombstones == 1
    # and the note alone does not excuse a tombstone nothing counted
    only_note = check_redaction_account([rec(1, 1), tomb(2, 1), note(1, 2, 3)])
    assert [f.kind for f in only_note.failures] == ["tombstone_unaccounted"]


def test_a_count_that_is_not_a_number_is_a_finding_not_a_crash():
    records = [tomb(1, 1), rec(2, 1, op="redact", kind="revision", eid="1", new="many")]
    report = check_redaction_account(records)
    assert not report.ok
    assert sorted(f.kind for f in report.failures) == ["redaction_account_unreadable", "tombstone_unaccounted"]
    assert {f.seq for f in report.failures if f.kind == "redaction_account_unreadable"} == {2}


def test_the_account_is_built_while_the_replay_reads_and_does_not_hold_the_records():
    acc = RedactionAccount()
    seen = list(acc.observe(iter([rec(1, 1), tomb(2, 1), names(2, 1, 3)])))
    assert [r.seq for r in seen] == [1, 2, 3], "the records pass through unchanged and in order"
    assert acc.report().ok


def test_the_report_prints_what_it_found():
    report = check_redaction_account([tomb(4, 2)])
    text = str(report.failures[0])
    assert "revision 4" in text and "record 2" in text and "tombstone_unaccounted" in text
