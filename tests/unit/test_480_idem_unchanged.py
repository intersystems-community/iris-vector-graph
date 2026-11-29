"""Spec 265 story 6 (IVG 4.8.0): recording the same state again creates nothing. No IRIS.

The server decides "unchanged" under the head lock (Graph.KG.Ledger.CommitInTxn, covered live by
tests/e2e/test_480_idem_obs_e2e.py). These tests hold the client's side: what an `unchanged` answer becomes, what it
must not trigger (the staleness flag, post-commit properties), and where the counter is read.
"""

import json
from unittest.mock import MagicMock, patch

from iris_vector_graph.ledger import client as CL
from iris_vector_graph.ledger.changeset import Changeset
from iris_vector_graph.ledger.client import GraphLedger


def _ledger():
    eng = MagicMock()
    eng.conn = MagicMock()
    eng._schema_prefix = "Graph_KG"
    eng.namespace = "USER"
    eng._nkg_dirty = False
    return GraphLedger(eng), eng


_HEAD = {
    "seq": 4, "revision_id": "head04", "parent_id": "head03", "kind": "changeset", "actor": "a", "actor_type": "human",
    "conn_user": "_SYSTEM", "committed_ms": 1000, "message": None, "source": None, "correlation_id": None,
    "idempotency_key": None, "op_count": 2, "chain_hash": "c" * 64, "state_root": "d" * 64,
}


def _wire(**over):
    d = {"ok": True, "revision": dict(_HEAD), "replayed": False, "unchanged": True, "stmt_ids": {}}
    d.update(over)
    return json.dumps(d)


def _cs(**kw):
    cs = Changeset(actor="a", actor_type="human", **kw)
    cs.set_property("n1", "k", "v")
    return cs


def test_an_unchanged_answer_is_a_result_with_the_head_and_the_flag():
    led, eng = _ledger()
    with patch.object(led, "_call", return_value=_wire()):
        res = led.commit(_cs())
    assert res.unchanged is True and res.replayed is False
    assert (res.revision.seq, res.revision.revision_id, res.revision.chain_hash) == (4, "head04", "c" * 64)


def test_a_normal_answer_is_not_unchanged():
    led, _ = _ledger()
    with patch.object(led, "_call", return_value=_wire(unchanged=False)):
        assert led.commit(_cs()).unchanged is False
    with patch.object(led, "_call", return_value=json.dumps({"ok": True, "revision": dict(_HEAD), "replayed": True})):
        res = led.commit(_cs())
    assert (res.unchanged, res.replayed) == (False, True)  # a replay is a different thing from an unchanged commit


def test_an_unchanged_commit_neither_marks_the_adjacency_stale_nor_writes_post_commit_properties():
    led, eng = _ledger()
    cs = Changeset(actor="a", actor_type="human", post_commit_properties={"audit": {"rev": "$REVISION_ID"}})
    cs.create_relationship("a", "R", "b")  # a structural op: a created revision would mark the adjacency dirty
    with patch.object(led, "_call", return_value=_wire()), patch.object(
        led, "_mark_nkg_dirty_if_needed"
    ) as dirty, patch.object(led, "_apply_post_commit_properties") as pcp:
        res = led.commit(cs)
    assert res.unchanged is True and res.post_commit_applied is False and res.post_commit_error is None
    dirty.assert_not_called()
    pcp.assert_not_called()


def test_the_metrics_hook_hears_an_unchanged_outcome_not_a_success():
    led, _ = _ledger()
    events = []
    led.register_metrics_hook(events.append)
    with patch.object(led, "_call", return_value=_wire()):
        led.commit(_cs())
    assert [e["outcome"] for e in events] == ["unchanged"]
    assert events[0]["revision_id"] == "head04"


def test_the_wire_result_carries_the_flag():
    led, _ = _ledger()
    with patch.object(led, "_call", return_value=_wire()):
        assert led._send_changeset(_cs()).unchanged is True
    with patch.object(led, "_call", return_value=_wire(unchanged=False)):
        assert led._send_changeset(_cs()).unchanged is False
    with patch.object(led, "_call", return_value=json.dumps({"ok": False, "error": "stale_head", "reason": "x"})):
        assert led._send_changeset(_cs()).unchanged is False


# --------------------------------------------------------------------------- #
# the counter
# --------------------------------------------------------------------------- #


class _Cursor:
    def __init__(self, row):
        self.row, self.sql = row, ""

    def execute(self, sql, *a):
        self.sql = sql

    def fetchone(self):
        return self.row

    def close(self):
        pass


def test_the_statistics_read_the_unchanged_commit_counter_apart_from_the_revision_count():
    led, eng = _ledger()
    row = (7, 1, *([0] * len(CL._REJECTION_COLUMNS)), 1700000000000, "equal", 1699999999000, None, 5)
    cur = _Cursor(row)
    eng.conn.cursor.return_value = cur
    with patch.object(led, "meta", return_value={"state": "enabled", "strict": False, "head_seq": 7}):
        c = led.stats()
    assert "unchanged_commits" in cur.sql
    assert (c.commits_ok, c.unchanged_commits, c.replays_idem) == (7, 5, 1)


def test_a_statistics_row_from_before_the_counter_existed_reads_zero_unchanged():
    led, eng = _ledger()
    row = (7, 1, *([0] * len(CL._REJECTION_COLUMNS)), None, None, 1699999999000, None, None)  # NULL: never bumped
    eng.conn.cursor.return_value = _Cursor(row)
    with patch.object(led, "meta", return_value={"state": "enabled", "strict": False, "head_seq": 7}):
        assert led.stats().unchanged_commits == 0


def test_the_engine_status_mirrors_the_counter():
    from iris_vector_graph.status import LedgerStatus

    assert LedgerStatus(unchanged_commits=3).to_dict()["unchanged_commits"] == 3
    assert LedgerStatus().to_dict()["unchanged_commits"] == 0
