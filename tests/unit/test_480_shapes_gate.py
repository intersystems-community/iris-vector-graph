"""4.8.0 (spec 265 story 5, FR-028, FR-030, FR-031, FR-032, FR-034): the gate in the commit path.

The ledger's transport, its head and its tables are faked; what is asserted is what the gate sends to the server and
what it refuses to. The live cases are tests/e2e/test_480_shacl_e2e.py.
"""

from __future__ import annotations

import json
import sys
from unittest.mock import MagicMock, patch

import pytest

from iris_vector_graph.ledger import shape_gate
from iris_vector_graph.ledger.changeset import Changeset
from iris_vector_graph.ledger.client import GraphLedger, RevisionInfo, _CommitWireResult
from iris_vector_graph.ledger.errors import (
    CouldNotValidateError,
    LedgerError,
    LedgerNotEnabledError,
    ShapeViolationError,
    StaleHeadError,
    ValidatorNotInstalledError,
)
from iris_vector_graph.ledger.shape_gate import EdgeRow
from iris_vector_graph.ledger.shapes import Shape, ShapeSet
from tests.unit.test_480_shapes_validate import PERSON_NAME, World

EDGE_SHAPE = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ivg: <urn:ivg:> .
ivg:TEdgeShape a sh:NodeShape ;
    sh:targetSubjectsOf ivg:T ;
    sh:class ivg:A ;
    sh:property [ sh:path ivg:T ; sh:class ivg:B ] .
"""


def _info(seq, rid=None):
    return RevisionInfo(seq=seq, revision_id=rid or f"rev{seq}", parent_id=None, kind="changeset", actor="a",
                        actor_type="human", conn_user="u", committed_ms=1)


def _wire(seq):
    return _CommitWireResult(
        ok=True, revision_id=f"rev{seq}", replayed=False, stmt_ids={}, error_code=None, reason=None,
        raw_resp={"ok": True, "replayed": False, "stmt_ids": {}, "revision": {
            "seq": seq, "revision_id": f"rev{seq}", "parent_id": None, "kind": "changeset", "actor": "a",
            "actor_type": "human", "conn_user": "u", "committed_ms": 1, "op_count": 1}},
    )


class FakeHost:
    def __init__(self):
        self.calls = []

    def classMethodValue(self, cls, method, *args):
        self.calls.append((cls, method, args))
        return "ok"


class FakeTxn:
    def __init__(self, host):
        self.host = host
        self.events = []

    def native(self):
        return self.host

    def __enter__(self):
        self.events.append("begin")
        return self

    def __exit__(self, et, e, tb):
        self.events.append("commit" if et is None else "rollback")
        return False


class FakeReader:
    def __init__(self, shapes=()):
        self.set = ShapeSet(tuple(shapes))
        self.probes = 0
        self.reads = 0

    def has_shapes(self):
        self.probes += 1
        return bool(self.set)

    def read(self):
        self.reads += 1
        return self.set


class Rig:
    def __init__(self, shapes=(), world=None, head_seq=5):
        eng = MagicMock()
        eng.conn = MagicMock()
        eng._schema_prefix = "Graph_KG"
        eng._nkg_dirty = False
        self.ledger = GraphLedger(eng)
        self.reader = FakeReader(shapes)
        self.world = world or World()
        self.host = FakeHost()
        self.txn = FakeTxn(self.host)
        self.head_seq = head_seq
        self.heads = 0
        self.sent = []
        self.ledger._shape_reader = lambda: self.reader
        self.ledger._scope_reader = lambda: self.world
        self.ledger.head = self._head
        self.ledger.unreadable_items = lambda: []
        self._patches = [
            patch.object(self.ledger, "_send_changeset", side_effect=self._send),
            patch.object(shape_gate, "open_txn", side_effect=lambda conn, schema: self.txn),
        ]

    def _head(self):
        self.heads += 1
        return _info(self.head_seq)

    def _send(self, cs, *, kind="changeset", via=None, unshaped=False):
        self.sent.append((cs, kind, via))
        return _wire(self.head_seq + 1)

    def __enter__(self):
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *a):
        for p in self._patches:
            p.stop()


def person(c, nid="p", **props):
    c.create_node(nid, ["Person"], props)
    return c


def cs_of(build):
    c = Changeset(actor="a", actor_type="human")
    build(c)
    return c


# --------------------------------------------------------------------------- #
# the opt-in: no shapes registered, nothing changes
# --------------------------------------------------------------------------- #


def test_with_no_shapes_a_commit_is_sent_as_it_was_built_after_one_probe():
    with Rig() as r:
        cs = cs_of(lambda c: c.create_node("p", ["Person"]))
        res = r.ledger.commit(cs)
    assert r.reader.probes == 1 and r.reader.reads == 0
    assert r.heads == 0, "no head is read when no shape is registered"
    sent, kind, via = r.sent[0]
    assert sent is cs and sent.expected_head is None and via is None  # the caller's own object, not pinned, no txn
    assert res.validation is None and r.txn.events == []


def test_the_cost_of_the_opt_in_is_one_indexed_probe_a_commit_when_no_shape_is_registered():
    """Budget (spec 265 SC-005's ceiling is a 25% median overhead): one SELECT TOP 1 on the label index, nothing else."""
    from iris_vector_graph.ledger.shapes import LiveShapeReader

    statements = []

    class Cur:
        def execute(self, sql, params=None):
            statements.append(sql)

        def fetchall(self):
            return []

        def close(self):
            pass

    conn = MagicMock()
    conn.cursor.return_value = Cur()
    eng = MagicMock()
    eng.conn = conn
    eng._schema_prefix = "Graph_KG"
    ledger = GraphLedger(eng)
    with patch.object(ledger, "_send_changeset", return_value=_wire(1)):
        ledger.commit(cs_of(lambda c: c.create_node("p")))
    probes = [s for s in statements if "rdf_labels" in s]
    assert len(probes) == 1 and "TOP 1" in probes[0] and "label = ?" in probes[0]
    assert LiveShapeReader  # the reader the probe belongs to


def test_an_adoption_is_never_gated_and_goes_by_the_system_path_alone():
    with Rig([Shape("names", PERSON_NAME)]) as r:
        r.ledger._commit_adoption(cs_of(lambda c: c.create_node("p", ["Person"])))
    assert r.reader.probes == 0 and r.reader.reads == 0 and [k for _, k, _ in r.sent] == ["adoption"]


@pytest.mark.parametrize("kind", ["adoption", "genesis", "seal", "redaction", "bogus", ""])
def test_a_caller_cannot_name_a_kind_of_revision_the_system_alone_writes(kind):
    """FR-032 exempts the system's own revisions from the shapes; it does not let a caller call its changeset one."""
    with Rig([Shape("names", PERSON_NAME)]) as r:
        with pytest.raises(LedgerError, match="kind"):
            r.ledger.commit(cs_of(lambda c: c.create_node("p", ["Person"])), kind=kind)
    assert r.sent == [] and r.reader.probes == 0


def test_the_transport_sends_an_adoption_to_its_own_entry_point_and_a_caller_changeset_to_commit():
    eng = MagicMock()
    eng._schema_prefix = "Graph_KG"
    gl = GraphLedger(eng)
    answered = json.dumps({"ok": True, "revision": {"revision_id": "r"}})
    with patch.object(gl, "_call", return_value=answered) as call:
        gl._send_changeset(cs_of(lambda c: c.create_node("p")), kind="adoption")
        gl._send_changeset(cs_of(lambda c: c.create_node("p")))
        gl._send_changeset(cs_of(lambda c: c.create_node("p")), unshaped=True)
    assert [c.args[0] for c in call.call_args_list] == ["CommitAdoption", "Commit", "Commit"]
    assert [json.loads(c.args[2]).get("unshaped", False) for c in call.call_args_list] == [False, False, True]


# --------------------------------------------------------------------------- #
# scenario 1 and 2: a conforming changeset commits and records the digest; a violating one is not sent
# --------------------------------------------------------------------------- #


def test_a_conforming_commit_is_pinned_to_the_head_it_was_checked_against_and_records_the_set_digest():
    shapes = [Shape("names", PERSON_NAME)]
    with Rig(shapes, head_seq=5) as r:
        cs = cs_of(lambda c: person(c, "ada", name="Ada"))
        res = r.ledger.commit(cs)
    sent, kind, via = r.sent[0]
    assert sent.expected_head == "rev5" and cs.expected_head is None  # a copy is pinned, the caller's is not touched
    assert via is r.host  # in the transaction the digest is recorded in
    assert r.host.calls == [("Graph.KG.LedgerShapeLog", "Record", ("rev6", ShapeSet(tuple(shapes)).digest))]
    assert r.txn.events == ["begin", "commit"]
    assert res.validation.conforms and res.validation.shape_set_digest == ShapeSet(tuple(shapes)).digest
    assert res.revision.revision_id == "rev6"


def test_a_violating_commit_is_refused_before_anything_is_sent_with_the_report():
    with Rig([Shape("names", PERSON_NAME)]) as r:
        cs = cs_of(lambda c: person(c, "nameless"))
        with pytest.raises(ShapeViolationError) as e:
            r.ledger.commit(cs)
    assert r.sent == [] and r.host.calls == []
    (v,) = e.value.report.violations
    assert (v.focus, v.shape_name, v.operation_index) == ("nameless", "names", 0)
    assert "nameless" in str(e.value) and "a Person has a name" in str(e.value)


def test_the_pinned_changeset_is_the_one_that_was_checked():
    with Rig([Shape("names", PERSON_NAME)]) as r:
        cs = cs_of(lambda c: person(c, "ada", name="Ada"))
        cs.message = "m"
        cs.correlation_id = "c"
        cs.idempotency_key = "k"
        r.ledger.commit(cs)
    sent = r.sent[0][0]
    assert (sent.ops, sent.actor, sent.message, sent.correlation_id, sent.idempotency_key) == (
        cs.ops, "a", "m", "c", "k")


# --------------------------------------------------------------------------- #
# scenario 9 and FR-030: validated against the head the commit is serialized after
# --------------------------------------------------------------------------- #


def test_the_head_is_read_before_the_shapes_and_the_data():
    order = []
    with Rig([Shape("names", PERSON_NAME)]) as r:
        orig_head, orig_read = r.ledger.head, r.reader.read
        r.ledger.head = lambda: (order.append("head"), orig_head())[1]
        r.reader.read = lambda: (order.append("shapes"), orig_read())[1]
        w = r.world
        orig_labels = w.labels
        w.labels = lambda ids: (order.append("data"), orig_labels(ids))[1]
        r.ledger.commit(cs_of(lambda c: person(c, "ada", name="Ada")))
    assert order == ["head", "shapes", "data"]


def test_a_caller_who_pins_a_head_that_is_not_the_head_is_refused_stale_without_validating():
    with Rig([Shape("names", PERSON_NAME)], head_seq=5) as r:
        cs = cs_of(lambda c: person(c, "ada", name="Ada"))
        cs.expected_head = "rev4"
        with pytest.raises(StaleHeadError) as e:
            r.ledger.commit(cs)
    assert e.value.current_head == "rev5"
    assert r.sent == [] and r.reader.reads == 0


def test_a_commit_that_races_a_writer_is_checked_again_against_the_new_head_and_then_recorded():
    heads = iter([5, 6])
    with Rig([Shape("names", PERSON_NAME)]) as r:
        r.ledger.head = lambda: _info(next(heads))
        calls = []

        def send(cs, *, kind="changeset", via=None):
            calls.append(cs.expected_head)
            if len(calls) == 1:
                return _CommitWireResult(ok=False, revision_id=None, replayed=False, stmt_ids={}, error_code="stale_head",
                                         reason="moved", raw_resp={"ok": False, "error": "stale_head", "reason": "moved",
                                                                   "head": "rev6"})
            return _wire(7)

        reads_before = []
        with patch.object(r.ledger, "_send_changeset", side_effect=send):
            r.world.reads = reads_before
            res = r.ledger.commit(cs_of(lambda c: person(c, "ada", name="Ada")))
    assert calls == ["rev5", "rev6"], "the second attempt is pinned to the head the second check was made against"
    assert sum(1 for kind, _ in reads_before if kind == "labels") == 2, "validated twice, once per head"
    assert res.revision.revision_id == "rev7"
    assert r.txn.events == ["begin", "rollback", "begin", "commit"]


def test_a_caller_who_pinned_the_head_is_told_it_moved_and_is_never_retried_for():
    with Rig([Shape("names", PERSON_NAME)]) as r:
        cs = cs_of(lambda c: person(c, "ada", name="Ada"))
        cs.expected_head = "rev5"

        def send(c, *, kind="changeset", via=None):
            return _CommitWireResult(ok=False, revision_id=None, replayed=False, stmt_ids={}, error_code="stale_head",
                                     reason="moved", raw_resp={"ok": False, "error": "stale_head", "reason": "moved",
                                                               "head": "rev6"})

        with patch.object(r.ledger, "_send_changeset", side_effect=send) as s:
            with pytest.raises(StaleHeadError):
                r.ledger.commit(cs)
    assert s.call_count == 1 and r.host.calls == []


def test_retries_for_a_moving_head_are_bounded():
    with Rig([Shape("names", PERSON_NAME)]) as r:
        n = {"i": 0}

        def head():
            n["i"] += 1
            return _info(n["i"])

        def send(c, *, kind="changeset", via=None):
            return _CommitWireResult(ok=False, revision_id=None, replayed=False, stmt_ids={}, error_code="stale_head",
                                     reason="moved", raw_resp={"ok": False, "error": "stale_head", "reason": "moved"})

        r.ledger.head = head
        with patch.object(r.ledger, "_send_changeset", side_effect=send) as s:
            with pytest.raises(StaleHeadError):
                r.ledger.commit(cs_of(lambda c: person(c, "ada", name="Ada")))
    assert s.call_count == shape_gate.MAX_ATTEMPTS


def test_a_ledger_that_is_not_enabled_says_so_it_is_not_a_pass_or_a_violation():
    with Rig([Shape("names", PERSON_NAME)]) as r:
        def head():
            raise LedgerNotEnabledError("ledger has not been enabled")

        r.ledger.head = head
        with pytest.raises(LedgerNotEnabledError):
            r.ledger.commit(cs_of(lambda c: person(c, "ada", name="Ada")))
    assert r.sent == []


# --------------------------------------------------------------------------- #
# scenario 5 and 6: could not validate is an error, never a pass
# --------------------------------------------------------------------------- #


def test_without_the_validator_a_commit_to_a_ledger_with_shapes_is_refused(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyshacl", None)
    with Rig([Shape("names", PERSON_NAME)]) as r:
        with pytest.raises(ValidatorNotInstalledError, match="pyshacl"):
            r.ledger.commit(cs_of(lambda c: person(c, "ada", name="Ada")))
    assert r.sent == [] and r.host.calls == []


def test_without_the_validator_a_commit_to_a_ledger_with_no_shapes_is_unaffected(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyshacl", None)
    with Rig() as r:
        r.ledger.commit(cs_of(lambda c: person(c, "ada", name="Ada")))
    assert len(r.sent) == 1


def test_a_validator_that_raises_is_could_not_validate_and_nothing_is_sent():
    with Rig([Shape("names", PERSON_NAME)]) as r:
        with patch("pyshacl.validate", side_effect=RuntimeError("boom")):
            with pytest.raises(CouldNotValidateError, match="boom") as e:
                r.ledger.commit(cs_of(lambda c: person(c, "ada", name="Ada")))
    assert e.value.reason == "validator_error" and not isinstance(e.value, ShapeViolationError)
    assert r.sent == []


def test_a_probe_that_fails_is_could_not_validate_not_no_shapes():
    with Rig() as r:
        r.reader.has_shapes = MagicMock(side_effect=RuntimeError("table gone"))
        with pytest.raises(CouldNotValidateError, match="table gone") as e:
            r.ledger.commit(cs_of(lambda c: person(c, "ada")))
    assert e.value.reason == "read_failed" and r.sent == []


def test_a_failure_to_record_the_digest_takes_the_commit_back():
    with Rig([Shape("names", PERSON_NAME)]) as r:
        r.host.classMethodValue = MagicMock(side_effect=RuntimeError("class not found"))
        with pytest.raises(Exception, match="class not found"):
            r.ledger.commit(cs_of(lambda c: person(c, "ada", name="Ada")))
    assert r.txn.events == ["begin", "rollback"]


# --------------------------------------------------------------------------- #
# FR-034: reading back which shape set a revision was validated against
# --------------------------------------------------------------------------- #


def test_a_revision_reports_the_digest_it_was_validated_against_and_none_when_none_was_recorded():
    engine = MagicMock()
    answers = {"rev6": "abc123", "rev2": None}  # the class method answers "" or None for a revision with no record
    engine._iris_obj.return_value.classMethodValue.side_effect = (
        lambda cls, method, rid: answers.get(rid, "") if (cls, method) == ("Graph.KG.LedgerShapeLog", "Get") else "wrong"
    )
    gl = GraphLedger(engine)
    assert gl.validated_against("rev6") == "abc123"
    assert gl.validated_against("rev1") is None
    assert gl.validated_against("rev2") is None


def test_the_shape_warnings_ride_on_the_result_not_on_the_error():
    warn = """
    @prefix sh: <http://www.w3.org/ns/shacl#> .
    @prefix ivg: <urn:ivg:> .
    ivg:E a sh:NodeShape ; sh:targetClass ivg:Person ;
        sh:property [ sh:path <urn:ivg:prop/email> ; sh:minCount 1 ; sh:severity sh:Warning ] .
    """
    with Rig([Shape("email", warn)]) as r:
        res = r.ledger.commit(cs_of(lambda c: person(c, "ada")))
    assert res.validation.conforms and [w.focus for w in res.validation.warnings] == ["ada"]


# --------------------------------------------------------------------------- #
# FR-034 x spec 265 story 6: an unchanged commit records no shape entry
# --------------------------------------------------------------------------- #


def _unchanged_wire(seq):
    w = _wire(seq)
    w.raw_resp["unchanged"] = True
    w.unchanged = True
    return w


def test_an_unchanged_commit_records_no_shape_entry_and_raises_nothing():
    """Shapes registered, the same state committed again: the call answers the head and says unchanged. The head's
    revision was validated against the digest it had, and an unchanged answer neither adds an entry (a second Record
    on it is refused, taking the commit back) nor rewrites which digest it was validated against."""
    shapes = [Shape("names", PERSON_NAME)]
    with Rig(shapes, head_seq=5) as r:
        r.ledger._send_changeset = MagicMock(side_effect=lambda cs, *, kind="changeset", via=None: _unchanged_wire(5))
        # Record answers "ok" for a first entry and refuses a second one, as Graph.KG.LedgerShapeLog does
        r.host.classMethodValue = MagicMock(return_value="refused: already recorded")
        res = r.ledger.commit(cs_of(lambda c: person(c, "ada", name="Ada")))
    assert res.unchanged is True and res.revision.revision_id == "rev5"
    assert r.host.classMethodValue.call_count == 0, "an unchanged commit records no validation entry"
    assert r.txn.events == ["begin", "commit"]


# --------------------------------------------------------------------------- #
# FR-030: a shape registered between the probe and the commit
# --------------------------------------------------------------------------- #


def test_a_shape_registered_between_the_probe_and_the_commit_is_checked_and_a_violation_refused():
    """The probe said no shape; a registration lands before the changeset reaches the server. The server holds the
    head lock and knows the shape is there: it refuses the unchecked commit and the gate checks it, as it would have
    had the probe seen the shape. The violating changeset is never recorded."""
    shapes = [Shape("names", PERSON_NAME)]
    with Rig() as r:  # no shape when the probe runs
        def probe():
            r.reader.probes += 1
            r.reader.set = ShapeSet(tuple(shapes))  # ... a registration lands right after the answer
            return False

        r.reader.has_shapes = probe

        def send(cs, *, kind="changeset", via=None, unshaped=False):
            r.sent.append((cs, kind, via))
            if unshaped and r.reader.set:
                return _CommitWireResult(ok=False, revision_id=None, replayed=False, stmt_ids={},
                                         error_code="shapes_registered", reason="a shape is registered",
                                         raw_resp={"ok": False, "error": "shapes_registered", "reason": "a shape is registered"})
            return _wire(6)

        r.ledger._send_changeset = send
        with pytest.raises(ShapeViolationError):
            r.ledger.commit(cs_of(lambda c: person(c, "ada")))  # no name: breaks PERSON_NAME
    assert [(k, s.expected_head) for s, k, _ in r.sent] == [("changeset", None)], "only the refused attempt was sent"
    assert r.host.calls == []


def test_a_shape_registered_between_the_probe_and_the_commit_lets_a_conforming_commit_through_recorded():
    shapes = [Shape("names", PERSON_NAME)]
    with Rig() as r:
        def probe():
            r.reader.set = ShapeSet(tuple(shapes))
            return False

        r.reader.has_shapes = probe

        def send(cs, *, kind="changeset", via=None, unshaped=False):
            r.sent.append((cs, kind, via))
            if unshaped and r.reader.set:
                return _CommitWireResult(ok=False, revision_id=None, replayed=False, stmt_ids={},
                                         error_code="shapes_registered", reason="x",
                                         raw_resp={"ok": False, "error": "shapes_registered", "reason": "x"})
            return _wire(6)

        r.ledger._send_changeset = send
        res = r.ledger.commit(cs_of(lambda c: person(c, "ada", name="Ada")))
    assert res.validation.shape_set_digest == ShapeSet(tuple(shapes)).digest
    assert r.host.calls == [("Graph.KG.LedgerShapeLog", "Record", ("rev6", ShapeSet(tuple(shapes)).digest))]


def test_with_no_shape_the_plain_commit_tells_the_server_it_was_sent_unshaped():
    with Rig() as r:
        sent = []
        r.ledger._send_changeset = lambda cs, *, kind="changeset", via=None, unshaped=False: (sent.append(unshaped), _wire(6))[1]
        r.ledger.commit(cs_of(lambda c: c.create_node("p")))
    assert sent == [True]
