"""Spec 265 story 2 (IVG 4.8.0), slice (b): a ledger read that fails is never an empty answer (FR-014).

No IRIS. A read that fails to read part of what it needs raises, or reports `could_not_verify` naming what it could not
read. It never reports `equal`, and never an empty or zero result for the part it could not read. The reads named in the
spec are the statement-identity lookup, the statistics record and a revision row; the others here are the same defect
found by reading every ledger read for a `None`, a zero or an empty list where a failure was caught.

(The statement-identity lookup, the recording of the result and the chain read are held by test_480_ledger_verify_chain.)
"""

import json
import random
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.ledger import client as CL
from iris_vector_graph.ledger import replay as R
from iris_vector_graph.ledger.errors import LedgerVerificationReadError, UnknownRevisionError
from tests.unit.test_480_ledger_verify_chain import FakeServer, _ledger, patched  # noqa: F401


class Cursor:
    """A DB-API cursor that answers one statement from a table of canned rows, or raises."""

    def __init__(self, rows=None, fail=None):
        self.rows, self.fail, self.sql = rows or {}, fail, ""

    def execute(self, sql, *a):
        self.sql = sql
        if self.fail and self.fail in sql:
            raise RuntimeError(f"injected failure reading {self.fail}")

    def fetchone(self):
        for key, row in self.rows.items():
            if key in self.sql:
                return row
        return None

    def fetchall(self):
        row = self.fetchone()
        return [] if row is None else [row]

    def close(self):
        pass


def _led_with_cursor(cursor, meta=None):
    class Srv(FakeServer):
        def classMethodValue(self, cls, method, *args):
            if method == "Meta" and meta is not None:
                return json.dumps(meta)
            return super().classMethodValue(cls, method, *args)

    led, eng = _ledger(Srv())
    conn = MagicMock()
    conn.cursor.return_value = cursor
    eng.conn = conn
    return led, eng


# --------------------------------------------------------------------------- #
# the statistics record
# --------------------------------------------------------------------------- #

_STATS_ROW = (7, 1, *([0] * len(CL._REJECTION_COLUMNS)), 1700000000000, "equal", 1699999999000, None, 0)


def test_a_statistics_read_that_fails_raises_instead_of_answering_zero_counters():
    led, _ = _led_with_cursor(Cursor(fail="ledger_stats"))
    with pytest.raises(LedgerVerificationReadError, match="statistics"):
        led.stats()


def test_a_missing_statistics_row_on_an_enabled_ledger_raises_instead_of_answering_zero():
    led, _ = _led_with_cursor(Cursor(rows={}), meta={"ok": True, "state": "enabled", "head_seq": 5})
    with pytest.raises(LedgerVerificationReadError, match="statistics"):
        led.stats()


def test_the_statistics_of_a_ledger_never_enabled_are_zero_because_there_is_nothing_to_read():
    led, _ = _led_with_cursor(Cursor(rows={}), meta={"ok": True, "state": "never-enabled", "head_seq": 0})
    c = led.stats()
    assert (c.state, c.commits_ok, c.last_verify_result) == ("never-enabled", 0, None)


def test_the_statistics_that_were_read_are_the_statistics_returned():
    led, _ = _led_with_cursor(Cursor(rows={"ledger_stats": _STATS_ROW}), meta={"ok": True, "state": "enabled", "head_seq": 7})
    c = led.stats()
    assert (c.commits_ok, c.replays_idem, c.last_verify_ms, c.last_verify_result) == (7, 1, 1700000000000, "equal")


def test_a_meta_read_that_is_refused_is_not_a_ledger_that_was_never_enabled():
    led, _ = _led_with_cursor(Cursor(), meta={"ok": False, "error": "inconsistent", "reason": "boom"})
    with pytest.raises(LedgerVerificationReadError, match="boom"):
        led.stats()


# --------------------------------------------------------------------------- #
# a revision row
# --------------------------------------------------------------------------- #


def test_a_revision_whose_seq_is_known_but_whose_row_is_missing_is_a_failed_read_not_an_unknown_revision():
    led, _ = _led_with_cursor(Cursor(rows={}))
    with pytest.raises(LedgerVerificationReadError, match="revision row.*seq 4"):
        led.get_revision("rev000004")


def test_an_unknown_revision_id_is_still_an_unknown_revision():
    srv = FakeServer()
    real = srv.classMethodValue

    def answer(cls, method, *args):
        if method == "SeqOf":
            return json.dumps({"ok": False, "error": "unknown_head", "reason": "unknown revision x"})
        return real(cls, method, *args)

    srv.classMethodValue = answer
    led, eng = _ledger(srv)
    eng.conn = MagicMock()
    with pytest.raises(UnknownRevisionError):
        led.get_revision("x")


def test_a_failed_read_of_a_revision_row_raises():
    led, _ = _led_with_cursor(Cursor(fail="ledger_revisions"))
    with pytest.raises(RuntimeError, match="injected"):
        led.get_revision("rev000004")


def test_history_that_cannot_be_read_raises_and_is_not_an_empty_page():
    cur = Cursor(fail="ledger_revisions")
    with pytest.raises(RuntimeError, match="injected"):
        R.fetch_history(MagicMock(cursor=MagicMock(return_value=cur)), "Graph_KG")


# --------------------------------------------------------------------------- #
# a redaction marker
# --------------------------------------------------------------------------- #


def test_a_redaction_marker_read_that_is_refused_is_not_no_redaction_in_progress():
    srv = FakeServer()
    real = srv.classMethodValue

    def answer(cls, method, *args):
        if method == "InProgress":
            return json.dumps({"ok": False, "error": "inconsistent", "reason": "marker unreadable"})
        return real(cls, method, *args)

    srv.classMethodValue = answer
    led, _ = _ledger(srv)
    with pytest.raises(LedgerVerificationReadError, match="marker unreadable"):
        led.redaction_in_progress()


def test_verify_does_not_run_when_the_redaction_marker_cannot_be_read(patched):  # noqa: F811
    srv = FakeServer()
    real = srv.classMethodValue

    def answer(cls, method, *args):
        if method == "InProgress":
            return json.dumps({"ok": False, "error": "inconsistent", "reason": "marker unreadable"})
        return real(cls, method, *args)

    srv.classMethodValue = answer
    led, _ = _ledger(srv)
    with pytest.raises(LedgerVerificationReadError):
        led.verify()
    assert srv.recorded() == []


# --------------------------------------------------------------------------- #
# verify's other reads, with failures injected (SC-006: 0 false "equal" in at least 200)
# --------------------------------------------------------------------------- #


def test_a_failed_read_of_the_records_raises_and_records_nothing(patched, monkeypatch):  # noqa: F811
    def boom(*a, **k):
        raise RuntimeError("injected failure reading ledger_records")

    monkeypatch.setattr(R, "iter_records_sql", boom)
    srv = FakeServer()
    led, _ = _ledger(srv)
    with pytest.raises(RuntimeError, match="ledger_records"):
        led.verify()
    assert srv.recorded() == []


def test_a_failed_read_of_the_tables_raises_and_records_nothing(patched, monkeypatch):  # noqa: F811
    def boom(*a, **k):
        raise RuntimeError("injected failure reading the canonical tables")

    monkeypatch.setattr(R, "read_canonical", boom)
    srv = FakeServer()
    led, _ = _ledger(srv)
    with pytest.raises(RuntimeError, match="canonical tables"):
        led.verify()
    assert srv.recorded() == []


def test_two_hundred_injected_failures_across_every_read_never_report_equal(patched, monkeypatch):  # noqa: F811
    rng = random.Random(2650)
    server_points = ["Head", "InProgress", "Summary", "Inspect", "RecordVerify"]
    local_points = ["records", "canonical"]
    for _ in range(240):
        n_failures = rng.randint(1, 3)
        chosen = rng.sample(server_points + local_points, n_failures)
        monkeypatch.setattr(R, "iter_records_sql", lambda conn, schema, a, b, **kw: iter(()))
        if "records" in chosen:
            monkeypatch.setattr(R, "iter_records_sql", _raiser("records"))
        monkeypatch.setattr(R, "read_canonical", lambda conn, schema, lookup=None, rel_markers=None: R.GraphState())
        if "canonical" in chosen:
            monkeypatch.setattr(R, "read_canonical", _raiser("canonical"))
        srv = FakeServer(n_revs=rng.randint(1, 20), fail={p: 1 for p in chosen if p in server_points})
        led, _ = _ledger(srv)
        try:
            report = led.verify()
        except Exception:
            continue
        assert not report.equal and not report.ok, chosen
        assert report.result == "could_not_verify" and report.unread, chosen


def _raiser(what):
    def boom(*a, **k):
        raise RuntimeError(f"injected failure reading {what}")

    return boom


# --------------------------------------------------------------------------- #
# the listing of what is unreadable
# --------------------------------------------------------------------------- #


def test_the_listing_of_unreadable_items_is_the_servers_list_and_a_failure_raises():
    items = [{"attr": "prop:k", "detail": None, "id": "n", "kind": "node", "reason": "error", "seq": 3}]

    class Srv(FakeServer):
        def classMethodValue(self, cls, method, *args):
            if method == "UnreadableItems":
                if self.fail.get("UnreadableItems"):
                    raise RuntimeError("injected failure of UnreadableItems")
                return json.dumps(items)
            return super().classMethodValue(cls, method, *args)

    led, _ = _ledger(Srv())
    assert led.unreadable_items() == items
    led, _ = _ledger(Srv(fail={"UnreadableItems": 1}))
    with pytest.raises(LedgerVerificationReadError, match="unreadable"):
        led.unreadable_items()
