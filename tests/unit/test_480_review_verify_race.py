"""4.8.0 review: `verify()` works on the head it read first (spec 265 story 1, FR-005b). No IRIS.

A commit that lands while verify() runs adds a revision, its chain entry and its recorded root past the head verify
read. Judged against the head verify read, that revision is a revision beyond the head (a state root recorded for
head+1, an extra revision) and the roots check gives it the head's root: a failure for an honest ledger. What a commit
that landed after the head was read does not touch is the history verify was asked about, and it must not fail it.
"""

import json

from iris_vector_graph.ledger import client as CL
from tests.unit.test_480_ledger_state_root_check import (  # noqa: F401  (fixtures and builders of that file)
    _history_world,
    _reference_roots,
    _server_with_roots,
    with_records,
)
from tests.unit.test_480_ledger_verify_chain import REV, _ledger


class Racing:
    """Wraps the fake server so that the head it answers first is older than what the chain reads see: a commit lands
    between ``Head`` and the chain reads."""

    def __init__(self, srv, seen_head, later_head=None):
        self.srv, self.seen_head, self.later_head = srv, seen_head, later_head
        self.heads = 0

    def __getattr__(self, name):
        return getattr(self.srv, name)

    def classMethodValue(self, cls, method, *args):
        if method == "Head":
            self.heads += 1
            seq = self.seen_head if (self.heads == 1 or self.later_head is None) else self.later_head
            self.srv.calls.append((cls, method, args))
            return json.dumps({"ok": True, "revision": dict(REV, seq=seq, revision_id=f"rev{seq:06d}")})
        return self.srv.classMethodValue(cls, method, *args)


def test_a_commit_that_lands_after_the_head_was_read_is_not_a_root_beyond_the_head(with_records):
    history = _history_world(with_records, n=10)
    srv = _server_with_roots(history, _reference_roots(history))  # the chain holds 10 revisions with their roots
    led, _ = _ledger(Racing(srv, seen_head=9))  # ... verify read a head of 9
    report = led.verify()
    assert [(f.kind, f.seq) for f in report.roots.failures] == []
    assert report.roots.status == "ok" and report.roots.checked == 9
    assert report.chain.intact and report.chain.head_seq == 9 and report.chain.revisions_checked == 9
    assert report.result == "equal" and report.verified_seq == 9 and report.ok
    assert srv.recorded() == ["equal"], "no chain_broken or state_root_mismatch was recorded in the statistics"


def test_a_revision_row_that_exists_before_the_head_pointer_moves_is_not_an_extra_revision(with_records):
    history = _history_world(with_records, n=9)
    srv = _server_with_roots(history, _reference_roots(history))
    srv.summary["extra"] = {"seq": 10, "what": "row"}  # the commit wrote its row; the pointer has not moved yet
    # ... and by the time verify looks again the head is 10: the commit finished
    led, _ = _ledger(Racing(srv, seen_head=9, later_head=10))
    report = led.verify()
    assert report.chain.failures == [] and report.chain.intact
    assert report.result == "equal" and srv.recorded() == ["equal"]


def test_a_revision_beyond_a_head_that_does_not_move_is_still_an_extra_revision(with_records):
    history = _history_world(with_records, n=9)
    srv = _server_with_roots(history, _reference_roots(history))
    srv.summary["extra"] = {"seq": 10, "what": "row"}  # a row nothing names, and no commit is in flight
    led, _ = _ledger(srv)
    report = led.verify()
    assert [f.kind for f in report.chain.failures] == ["extra_revision"]
    assert srv.recorded() == ["chain_broken"]


def test_verify_chain_alone_can_be_held_to_a_seq(with_records):
    history = _history_world(with_records, n=10)
    srv = _server_with_roots(history, _reference_roots(history))
    led, _ = _ledger(srv)
    report = led.verify_chain(through=9)
    assert report.head_seq == 9 and report.revisions_checked == 9 and report.intact
    assert sorted(report.state_roots) == list(range(1, 10))
    assert CL.GraphLedger.verify_chain  # the public method keeps its no-argument call
    assert led.verify_chain().head_seq == 10
