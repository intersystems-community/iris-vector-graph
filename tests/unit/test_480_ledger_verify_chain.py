"""Spec 265 story 1 (IVG 4.8.0): what `ledger.verify()` says now, with no database.

The server is a fake that answers the calls the client makes (`Graph.KG.Ledger`, `Graph.KG.LedgerChain`); the reads the
code does through SQL are patched where the code calls them (`replay.iter_records_sql`, `replay.read_canonical`).

* a ledger whose chain holds and whose store equals the replay passes, and says so as two findings;
* a broken chain names the revision and the record, and does not turn the store comparison into "diverges";
* a read that fails (the statement-identity lookup, the chain read, recording the result) never ends in "equal"
  (the 4.7.2 defect: the lookup returned "none" when it raised, and recording its own result swallowed errors).
"""

import json
import random
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.ledger import chain as C
from iris_vector_graph.ledger import client as CL
from iris_vector_graph.ledger import replay as R
from iris_vector_graph.ledger.errors import LedgerNotSealedError, LedgerVerificationReadError
from tests.unit.test_480_ledger_chain import _build

REV = {
    "seq": 9, "revision_id": "rev000009", "parent_id": "rev000008", "kind": "changeset", "actor": "a",
    "actor_type": "user", "conn_user": "_SYSTEM", "committed_ms": 1700000009000, "op_count": 3,
}


class FakeServer:
    def __init__(self, n_revs=9, chained=True, sealed_through=0, fail=None):
        self.entries, self.summary = _build(n_revs, sealed_through=sealed_through)
        self.summary["chained"] = chained
        if not chained:
            for e in self.entries:
                e["chain"] = None
        self.calls = []
        self.fail = fail or {}
        self.n = n_revs

    def classMethodValue(self, cls, method, *args):
        self.calls.append((cls, method, args))
        if method in self.fail:
            raise RuntimeError(f"injected failure of {method}")
        if method == "Head":
            return json.dumps({"ok": True, "revision": dict(REV, seq=self.n, revision_id=f"rev{self.n:06d}")})
        if method == "InProgress":
            return json.dumps({"ok": True, "in_progress": False})
        if method == "Meta":
            return json.dumps({"ok": True, "state": "enabled", "recon_bound": 250000, "head_seq": self.n})
        if method == "SeqOf":
            return json.dumps({"ok": True, "seq": 4})
        if method == "Summary":
            return json.dumps(dict(self.summary, ok=True))
        if method == "Inspect":
            start, limit = int(args[0]), int(args[1])
            page = self.entries[start - 1 : start - 1 + limit]
            nxt = start + limit if start + limit <= len(self.entries) else None
            return json.dumps({"ok": True, "revisions": page, "next": nxt})
        if method == "Anchor":
            last = self.entries[-1]["chain"]
            return json.dumps({"ok": True, "seq": self.n, "hash": last["hash"] if last else None})
        if method == "Seal":
            return json.dumps(
                {"ok": True, "created": True, "sealed_through": 8, "seal_seq": 9, "revision": dict(REV, kind="seal")}
            )
        if method == "RecordVerify":
            return 1
        return ""

    def recorded(self):
        return [c[2][0] for c in self.calls if c[1] == "RecordVerify"]


@pytest.fixture
def patched(monkeypatch):
    """The replay's reads, replaced where verify calls them: an empty store equal to an empty replay."""
    state = {"canonical": R.GraphState()}

    def fake_read_canonical(conn, schema, lookup=None, rel_markers=None):
        return state["canonical"]

    monkeypatch.setattr(R, "iter_records_sql", lambda conn, schema, a, b, **kw: iter(()))
    monkeypatch.setattr(R, "read_canonical", fake_read_canonical)
    return state


def _ledger(server):
    eng = MagicMock()
    eng._iris_obj.return_value = server
    eng._schema_prefix = "Graph_KG"
    return CL.GraphLedger(eng), eng


# --------------------------------------------------------------------------- #
# what an honest ledger says
# --------------------------------------------------------------------------- #


def test_an_untouched_ledger_passes_both_checks(patched):
    srv = FakeServer()
    led, _ = _ledger(srv)
    report = led.verify()
    assert report.result == "equal" and report.equal
    assert report.chain.intact and report.chain.revisions_checked == 9
    assert report.ok and report.unread == []
    assert srv.recorded() == ["equal"]


def test_the_chain_is_read_in_pages_covering_every_revision(patched):
    srv = FakeServer(n_revs=1000)
    led, _ = _ledger(srv)
    report = led.verify()
    assert report.chain.revisions_checked == 1000 and report.chain.intact
    pages = [c for c in srv.calls if c[1] == "Inspect"]
    assert pages[0][2][0] == 1 and len(pages) >= 2
    # every page starts where the one before it ended
    starts = [c[2][0] for c in pages]
    [size] = {c[2][1] for c in pages}
    assert starts == [1 + i * size for i in range(len(pages))]


def test_a_broken_chain_names_the_revision_and_the_record_and_leaves_the_store_finding_alone(patched):
    srv = FakeServer(n_revs=20)
    srv.entries[5]["records"]["bad"] = {"ordinal": 2, "stored": "1" * 64, "computed": "2" * 64}
    led, _ = _ledger(srv)
    report = led.verify()
    assert report.result == "equal"  # the store still equals the replay: two findings, not one
    assert not report.chain.intact and not report.ok
    [f] = report.chain.failures
    assert (f.kind, f.seq, f.ordinal, f.revision_id) == ("record_digest_mismatch", 6, 2, "rev000006")
    assert f.found == "2" * 64 and f.expected == "1" * 64
    assert srv.recorded() == ["chain_broken"]


def test_a_divergent_store_is_still_reported_with_an_intact_chain(patched):
    patched["canonical"].nodes["stray"] = R.NodeState()
    led, _ = _ledger(FakeServer())
    report = led.verify()
    assert report.result == "diverges" and report.classification == "unrecorded_writes"
    assert report.chain.intact and not report.ok


def test_an_unsealed_ledger_is_not_reported_as_intact(patched):
    srv = FakeServer(chained=False)
    led, _ = _ledger(srv)
    report = led.verify()
    assert report.equal  # the store comparison is what it was
    assert report.chain.status == "unsealed" and not report.chain.intact and not report.ok
    assert srv.recorded() == ["equal"]


def test_a_sealed_ledger_reports_where_the_chain_is_original(patched):
    led, _ = _ledger(FakeServer(n_revs=9, sealed_through=6))
    report = led.verify()
    assert report.ok and report.chain.sealed_through == 6 and report.chain.original_from == 7


def test_an_anchor_is_passed_through_and_checked(patched):
    srv = FakeServer(n_revs=9)
    led, _ = _ledger(srv)
    good = C.Anchor(seq=5, hash=srv.entries[4]["chain"]["hash"])
    assert led.verify(anchor=good).ok
    report = led.verify(anchor=C.Anchor(seq=12, hash="a" * 64))
    assert [f.kind for f in report.chain.failures] == ["anchor_beyond_head"] and not report.ok
    report = led.verify(anchor=C.Anchor(seq=5, hash="b" * 64))
    assert [f.kind for f in report.chain.failures] == ["anchor_hash_differs"]


def test_anchor_returns_the_head_seq_and_hash(patched):
    srv = FakeServer(n_revs=9)
    led, _ = _ledger(srv)
    a = led.anchor()
    assert a == C.Anchor(seq=9, hash=srv.entries[-1]["chain"]["hash"])


def test_an_anchor_of_an_unsealed_ledger_is_refused():
    srv = FakeServer(chained=False)
    led, _ = _ledger(srv)
    with pytest.raises(LedgerNotSealedError, match="seal"):
        led.anchor()


# --------------------------------------------------------------------------- #
# a read that fails is never "equal"
# --------------------------------------------------------------------------- #


def test_a_failed_statement_identity_lookup_raises_instead_of_reading_as_none(monkeypatch):
    # the real read_canonical, with one edge row, so the lookup is called
    class Cur:
        def __init__(self):
            self.sql = ""

        def execute(self, sql, *a):
            self.sql = sql

        def fetchall(self):
            if "rdf_edges" in self.sql:
                return [("a", "R", "b", None, None)]
            return []

        def close(self):
            pass

    conn = MagicMock()
    conn.cursor.return_value = Cur()
    monkeypatch.setattr(R, "iter_records_sql", lambda *a, **k: iter(()))
    srv = FakeServer(fail={"StmtForTuple": 1})
    led, eng = _ledger(srv)
    eng.conn = conn
    with pytest.raises(LedgerVerificationReadError, match="statement identity"):
        led.verify()
    assert "equal" not in srv.recorded()


def test_a_malformed_qualifier_is_a_read_failure_not_an_empty_qualifier_set():
    class Cur:
        sql = ""

        def execute(self, sql, *a):
            self.sql = sql

        def fetchall(self):
            return [("a", "R", "b", None, "{not json")] if "rdf_edges" in self.sql else []

        def close(self):
            pass

    conn = MagicMock()
    conn.cursor.return_value = Cur()
    with pytest.raises(LedgerVerificationReadError, match="qualifiers"):
        R.read_canonical(conn, "Graph_KG", lambda t: "7")


def test_a_failure_to_record_the_result_is_could_not_verify_not_equal(patched):
    srv = FakeServer(fail={"RecordVerify": 1})
    led, _ = _ledger(srv)
    report = led.verify()
    assert report.result == "could_not_verify" and not report.equal and not report.ok
    assert len(report.unread) == 1 and "verification result" in report.unread[0]


def test_a_failed_chain_read_raises(patched):
    srv = FakeServer(fail={"Inspect": 1})
    led, _ = _ledger(srv)
    with pytest.raises(LedgerVerificationReadError, match="chain"):
        led.verify()
    assert srv.recorded() == []


def test_a_chain_read_that_answers_not_ok_raises(patched):
    srv = FakeServer()
    real = srv.classMethodValue

    def answer(cls, method, *args):
        if method == "Summary":
            return json.dumps({"ok": False, "error": "inconsistent", "reason": "boom"})
        return real(cls, method, *args)

    srv.classMethodValue = answer
    led, _ = _ledger(srv)
    with pytest.raises(LedgerVerificationReadError, match="boom"):
        led.verify()


def test_no_injected_failure_ever_reports_equal(patched):
    """SC-006: the ledger's own reads fail at random; 0 false `equal` in 200 injected failures."""
    rng = random.Random(265)
    points = ["Summary", "Inspect", "RecordVerify", "Head"]
    equal_without_failure = 0
    for _ in range(200):
        point = rng.choice(points)
        srv = FakeServer(n_revs=rng.randint(1, 30), fail={point: 1})
        led, _ = _ledger(srv)
        try:
            report = led.verify()
        except Exception:
            continue
        assert not report.equal and not report.ok, point
        assert report.result == "could_not_verify", point
    # and with nothing injected the same ledgers pass
    for n in (1, 7, 30):
        led, _ = _ledger(FakeServer(n_revs=n))
        report = led.verify()
        assert report.equal and report.ok
        equal_without_failure += 1
    assert equal_without_failure == 3


def test_a_redaction_in_progress_is_neither_equal_nor_chain_checked(patched):
    srv = FakeServer()
    real = srv.classMethodValue

    def answer(cls, method, *args):
        if method == "InProgress":
            return json.dumps({"ok": True, "in_progress": True, "target_sha256": "d" * 64, "started_ms": 1, "actor": "x"})
        return real(cls, method, *args)

    srv.classMethodValue = answer
    led, _ = _ledger(srv)
    report = led.verify()
    assert report.result == "redaction_in_progress" and not report.equal and report.chain is None
    assert not any(c[1] == "Inspect" for c in srv.calls)


# --------------------------------------------------------------------------- #
# seal, chain hash on the revision, state root of a revision
# --------------------------------------------------------------------------- #


def test_seal_calls_the_server_and_decodes_the_answer():
    srv = FakeServer()
    led, _ = _ledger(srv)
    res = led.seal(actor="ops:upgrade")
    assert ("Graph.KG.LedgerChain", "Seal", ("ops:upgrade",)) in srv.calls
    assert res.created and res.sealed_through == 8 and res.seal_seq == 9 and res.revision.kind == "seal"


def test_seal_refuses_in_a_callers_transaction(monkeypatch):
    from iris_vector_graph.ledger.errors import LedgerTransactionOpenError

    srv = FakeServer()
    led, _ = _ledger(srv)
    monkeypatch.setattr("iris_vector_graph._write_txn.caller_transaction_level", lambda conn: 1)
    with pytest.raises(LedgerTransactionOpenError):
        led.seal()
    assert not any(c[1] == "Seal" for c in srv.calls)


def test_a_revision_carries_its_chain_hash():
    info = CL.RevisionInfo.from_wire(dict(REV, chain_hash="c" * 64))
    assert info.chain_hash == "c" * 64
    assert CL.RevisionInfo.from_wire(dict(REV, chain_hash=None)).chain_hash is None
    assert CL.RevisionInfo.from_wire(REV).chain_hash is None


def test_state_root_of_a_revision_is_the_root_of_its_reconstruction(monkeypatch):
    from iris_vector_graph.ledger import state_root as SR

    recs = [
        R.MutationRecord(1, 1, "create_node", "node", "a", "", None, "", None),
        R.MutationRecord(1, 2, "set_prop", "node", "a", "k", None, "v", None),
    ]
    seen = {}

    def fake_iter(conn, schema, a, b, **kw):
        seen["range"] = (a, b)
        return iter(recs)

    monkeypatch.setattr(R, "iter_records_sql", fake_iter)
    srv = FakeServer()
    led, _ = _ledger(srv)
    root = led.state_root("rev000004")
    assert seen["range"] == (1, 4)  # SeqOf says 4
    assert root == SR.state_root_hex({"a": ([], {"k": "v"})}, {})
