"""4.8.0 review (spec 265 FR-014): a ledger read that failed is not "no ledger". No IRIS.

The guard read the ledger's state and, on any error, answered "never enabled, not strict" for five seconds, so a
refused read let structural writes through a strict ledger. FR-014: no ledger code path may catch a read failure and
continue as though nothing was found.
"""

import json
import logging
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.ledger import guard as G
from iris_vector_graph.ledger.client import GraphLedger
from iris_vector_graph.ledger.errors import LedgerStrictModeError, LedgerVerificationReadError
from tests.unit.test_ledger_guard import FakeIris, _engine

STRICT = {"ok": True, "state": "enabled", "strict": True}


def test_a_meta_read_that_fails_refuses_the_structural_write_and_names_the_read():
    fake = FakeIris(raise_on_meta=True, meta=STRICT)  # the ledger is strict; the read of it fails
    g = G.LedgerGuard(_engine(fake))
    with pytest.raises(LedgerVerificationReadError, match=r"Meta.*RuntimeError: boom"):
        g.check_structural_write("create_node")


@pytest.mark.parametrize("answer", ["not json", json.dumps({"ok": False, "error": "inconsistent", "reason": "x"})])
def test_a_meta_answer_that_is_not_a_state_refuses_the_structural_write(answer):
    fake = FakeIris(meta=STRICT)
    fake.classMethodValue = lambda cls, method, *a: (
        1 if method == "%ExistsId" else answer if method == "Meta" else ""
    )
    g = G.LedgerGuard(_engine(fake))
    with pytest.raises(LedgerVerificationReadError, match="Meta"):
        g.check_structural_write("create_edge")


def test_a_dictionary_read_that_fails_refuses_too():
    fake = FakeIris(meta=STRICT)
    eng = _engine(fake)
    eng.conn.cursor.side_effect = RuntimeError("dictionary unreadable")
    with pytest.raises(LedgerVerificationReadError, match="dictionary unreadable"):
        G.LedgerGuard(eng).check_structural_write("create_node")


def test_a_failed_read_is_not_cached_the_next_write_reads_again_and_meets_strict_mode():
    fake = FakeIris(raise_on_meta=True, meta=STRICT)
    g = G.LedgerGuard(_engine(fake))
    with pytest.raises(LedgerVerificationReadError):
        g.check_structural_write("a")
    fake.raise_on_meta = False
    with pytest.raises(LedgerStrictModeError):  # the ledger is strict, and now it is known
        g.check_structural_write("b")


def test_a_failed_read_does_not_answer_the_state_queries_as_never_enabled():
    g = G.LedgerGuard(_engine(FakeIris(raise_on_meta=True)))
    for query in (g.state, g.is_enabled, g.is_strict):
        with pytest.raises(LedgerVerificationReadError):
            query()


def test_an_engine_with_no_native_connection_has_nothing_to_read_through_and_stays_open(caplog):
    eng = MagicMock()
    eng._iris_obj.side_effect = TypeError("no native connection")
    g = G.LedgerGuard(eng)
    with caplog.at_level(logging.DEBUG, logger="iris_vector_graph.ledger"):
        g.check_structural_write("x")
    assert g.is_enabled() is False
    assert any("no native connection" in r.getMessage() for r in caplog.records), "the cause is logged"


def test_a_rejection_that_could_not_be_counted_is_logged_with_its_cause_and_the_refusal_stands(caplog):
    fake = FakeIris(meta=STRICT)
    original = fake.classMethodValue

    def flaky(cls, method, *args):
        if method == "Count":
            raise RuntimeError("counter unreachable")
        return original(cls, method, *args)

    fake.classMethodValue = flaky
    g = G.LedgerGuard(_engine(fake))
    with caplog.at_level(logging.WARNING, logger="iris_vector_graph.ledger"):
        with pytest.raises(LedgerStrictModeError):
            g.check_structural_write("create_node")
    assert any("counter unreachable" in r.getMessage() for r in caplog.records)


def test_a_staleness_probe_that_fails_marks_the_skeleton_stale_and_says_why(caplog):
    eng = MagicMock()
    eng._schema_prefix = "Graph_KG"
    eng._nkg_dirty = False
    led = GraphLedger(eng)
    eng._iris_obj.return_value.classMethodValue.side_effect = RuntimeError("meta global unreadable")
    with caplog.at_level(logging.WARNING, logger="iris_vector_graph.ledger"):
        led._mark_nkg_dirty_if_needed()
    assert eng._nkg_dirty is True
    assert any("meta global unreadable" in r.getMessage() for r in caplog.records)
