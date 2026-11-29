"""Spec 265 story 3 (IVG 4.8.0): which revision serves an as-of read. No IRIS.

The ledger's tables are a list of (seq, revision id, commit time in ms) behind a DB-API cursor that answers the three
statements the resolver sends, and a server that answers `Meta` and `SeqOf`. The answers below are written by hand from
the table in `_REVS`, never read back from the resolver.

* a revision id, a `seq` and a time each name one revision, and the result says which (scenarios 1 and 2);
* a time is served by the revision just before the first revision, in sequence order, whose commit time is later; a
  clock that ran backwards does not change that (scenario 2);
* a time before the genesis commit says there was no graph yet, and an id or seq that is not in the ledger is an
  unknown revision, never no rows (scenarios 3 and 4);
* a ledger that was never enabled has nothing to read as of.
"""

import json
import re
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.ledger import client as CL
from iris_vector_graph.ledger import asof as A
from iris_vector_graph.ledger.errors import (
    LedgerNotEnabledError,
    LedgerVerificationReadError,
    NoGraphYetError,
    UnknownRevisionError,
)

T0 = 1_700_000_000_000  # an instant, in ms since the epoch

# seq, revision id, commit time. seq 4's clock ran backwards: it is earlier than seq 3's.
_REVS = [
    (1, "rev1", T0 + 1000),
    (2, "rev2", T0 + 2000),
    (3, "rev3", T0 + 5000),
    (4, "rev4", T0 + 3000),
    (5, "rev5", T0 + 6000),
]


class _DataRow(tuple):
    """A DB-API row that dies with its cursor, as the IRIS driver's DataRow does (a read after close() raises)."""

    def __new__(cls, values, cursor):
        obj = super().__new__(cls, values)
        obj._cursor = cursor
        return obj

    def __getitem__(self, i):
        if self._cursor.closed:
            raise RuntimeError("DataRow is inaccessible and/or Cursor is closed")
        return super().__getitem__(i)


class Cursor:
    def __init__(self, revs, fail=None):
        self.revs, self.fail, self._rows, self.closed = revs, fail, [], False

    def execute(self, sql, params=None):
        if self.fail and self.fail in sql:
            raise RuntimeError(f"injected failure: {self.fail}")
        params = list(params or [])
        if re.search(r"SELECT MIN\(seq\) FROM \S*ledger_revisions WHERE committed_ms > \?", sql):
            later = [r[0] for r in self.revs if r[2] > params[0]]
            self._rows = [(min(later) if later else None,)]
        elif re.search(r"FROM \S*ledger_revisions WHERE seq = \?", sql):
            self._rows = [
                (s, rid, f"rev{s - 1}" if s > 1 else None, "changeset", "a", "human", "_SYSTEM", ms, None, None, None, None, 1)
                for s, rid, ms in self.revs
                if s == params[0]
            ]
        else:
            raise AssertionError(f"unexpected SQL: {sql}")

    def fetchone(self):
        if not self._rows:
            return None
        return _DataRow(self._rows[0], self)

    def fetchall(self):
        return list(self._rows)

    def close(self):
        self.closed = True


class Server:
    def __init__(self, revs, state="enabled"):
        self.revs, self.state = revs, state

    def classMethodValue(self, cls, method, *args):
        if method == "Meta":
            return json.dumps(
                {"ok": True, "state": self.state, "head_seq": len(self.revs), "recon_bound": 250000}
            )
        if method == "InProgress":
            return json.dumps({"ok": True, "in_progress": False})
        if method == "SeqOf":
            for s, rid, _ in self.revs:
                if rid == args[0]:
                    return json.dumps({"ok": True, "seq": s})
            return json.dumps({"ok": False, "error": "unknown_head", "reason": f"unknown revision {args[0]}"})
        return ""


def _ledger(revs=_REVS, state="enabled", fail=None):
    eng = MagicMock()
    eng._iris_obj.return_value = Server(revs, state)
    eng._schema_prefix = "Graph_KG"
    eng.conn.cursor.side_effect = lambda: Cursor(revs, fail)
    return CL.GraphLedger(eng)


def ms(offset):
    return datetime.fromtimestamp((T0 + offset) / 1000, tz=timezone.utc)


# --------------------------------------------------------------------------- #
# by revision id and by seq
# --------------------------------------------------------------------------- #


def test_a_revision_id_is_served_by_that_revision_and_the_result_says_so():
    got = _ledger().resolve_as_of(A.AsOf.revision("rev3"))
    assert (got.revision.seq, got.revision.revision_id) == (3, "rev3")
    assert got.selector == "revision_id" and got.requested == "rev3"
    assert got.commit_time_ms == T0 + 5000


def test_a_seq_is_served_by_that_revision():
    got = _ledger().resolve_as_of(A.AsOf.seq(2))
    assert (got.revision.seq, got.revision.revision_id, got.selector) == (2, "rev2", "seq")


def test_a_bare_string_is_a_revision_id_and_a_bare_int_is_a_seq():
    led = _ledger()
    assert led.resolve_as_of("rev4").revision.seq == 4
    assert led.resolve_as_of(5).revision.revision_id == "rev5"


def test_a_revision_id_that_is_not_in_the_ledger_is_an_unknown_revision_naming_it():
    with pytest.raises(UnknownRevisionError, match="nope"):
        _ledger().resolve_as_of("nope")


@pytest.mark.parametrize("seq", [0, 6, -1, 999])
def test_a_seq_outside_the_ledger_is_an_unknown_revision(seq):
    with pytest.raises(UnknownRevisionError, match=str(seq)):
        _ledger().resolve_as_of(seq)


def test_a_bool_is_not_a_seq():
    with pytest.raises(TypeError):
        _ledger().resolve_as_of(True)


# --------------------------------------------------------------------------- #
# by time
# --------------------------------------------------------------------------- #


def test_a_time_is_served_by_the_revision_just_before_the_first_one_committed_later():
    got = _ledger().resolve_as_of(A.AsOf.time(ms(2500)))
    assert got.revision.seq == 2  # seq 3 (committed at +5000) is the first later than +2500
    assert got.selector == "time" and got.commit_time_ms == T0 + 2000
    assert got.requested_time_ms == T0 + 2500


def test_a_time_equal_to_a_commit_time_is_served_by_that_commit():
    # "later than": a revision committed at exactly the time is not later
    assert _ledger().resolve_as_of(A.AsOf.time(ms(2000))).revision.seq == 2


def test_a_clock_that_ran_backwards_does_not_change_the_rule():
    # seq 4 was committed at +3000, earlier than seq 3's +5000. At +4000 the first revision in sequence order
    # committed later than the time is seq 3 (+5000), so the read is served by seq 2, though seq 4's commit time is
    # before +4000.
    got = _ledger().resolve_as_of(A.AsOf.time(ms(4000)))
    assert got.revision.seq == 2
    # at +5500: seq 3 and seq 4 are both before it, seq 5 (+6000) is the first later, so seq 4 serves
    assert _ledger().resolve_as_of(A.AsOf.time(ms(5500))).revision.seq == 4


def test_a_time_after_the_head_is_served_by_the_head():
    got = _ledger().resolve_as_of(A.AsOf.time(ms(60_000)))
    assert got.revision.seq == 5 and got.selector == "time"


def test_a_time_before_the_genesis_commit_says_there_was_no_graph_yet():
    with pytest.raises(NoGraphYetError, match="no graph"):
        _ledger().resolve_as_of(A.AsOf.time(ms(999)))


def test_the_genesis_commit_time_itself_is_served_by_the_genesis():
    assert _ledger().resolve_as_of(A.AsOf.time(ms(1000))).revision.seq == 1


def test_sub_millisecond_times_round_down_so_they_never_reach_a_later_revision():
    t = ms(2000) + timedelta(microseconds=999)
    assert _ledger().resolve_as_of(A.AsOf.time(t)).revision.seq == 2


def test_a_time_may_be_an_iso_string_with_an_offset():
    iso = ms(2500).isoformat()
    assert _ledger().resolve_as_of(A.AsOf.time(iso)).revision.seq == 2
    assert _ledger().resolve_as_of(A.AsOf.time(iso.replace("+00:00", "Z"))).revision.seq == 2


def test_a_time_without_a_zone_is_refused_rather_than_read_as_some_zone():
    naive = datetime(2023, 11, 14, 22, 13, 21)
    with pytest.raises(ValueError, match="time zone"):
        _ledger().resolve_as_of(A.AsOf.time(naive))
    with pytest.raises(ValueError, match="time zone"):
        _ledger().resolve_as_of(A.AsOf.time("2023-11-14T22:13:21"))


def test_a_bare_datetime_is_a_time():
    assert _ledger().resolve_as_of(ms(2500)).revision.seq == 2


def test_an_unparseable_time_is_a_value_error_not_the_head():
    with pytest.raises(ValueError, match="not a time"):
        _ledger().resolve_as_of(A.AsOf.time("yesterday"))


# --------------------------------------------------------------------------- #
# not enabled, reads that fail
# --------------------------------------------------------------------------- #


def test_a_ledger_never_enabled_has_nothing_to_read_as_of():
    with pytest.raises(LedgerNotEnabledError):
        _ledger(state="never-enabled").resolve_as_of("rev1")


def test_a_read_of_the_revision_table_that_fails_is_a_failed_read_not_no_graph_yet():
    with pytest.raises(LedgerVerificationReadError, match="ledger_revisions"):
        _ledger(fail="MIN(seq)").resolve_as_of(A.AsOf.time(ms(2500)))


def test_a_revision_row_that_is_missing_for_a_seq_the_ledger_knows_is_a_failed_read():
    revs = [r for r in _REVS if r[0] != 3]
    led = _ledger(revs)
    # the server's Meta says head_seq 4 (len of revs), so seq 3 is in range, and its row is not there
    with pytest.raises(LedgerVerificationReadError, match="seq 3"):
        led.resolve_as_of(A.AsOf.seq(3))


def test_exactly_one_selector_is_given():
    with pytest.raises(TypeError):
        _ledger().resolve_as_of()
    with pytest.raises(TypeError):
        _ledger().resolve_as_of(3.5)
    with pytest.raises(TypeError):
        _ledger().resolve_as_of(None)
