"""4.8.0 (spec 265 story 5, FR-027, FR-033, FR-034): shapes are ledger records.

A shape is a node of the ledger's own graph state (id ``ivg:shape:<name>``, label ``IvgShape``), registered, changed
and removed by ordinary changesets. That is what makes the shape set versioned: an as-of read of a revision, a
``reconstruct`` of it and ``verify`` all see the shapes in force there.

No container: the ledger's transport and the live reader are faked; the live cases are tests/e2e/test_480_shacl_e2e.py.
"""

from __future__ import annotations

import json
import sys
from unittest.mock import MagicMock, patch

import pytest

from iris_vector_graph._engine.shacl import ValidationReport, Violation
from iris_vector_graph.ledger.changeset import Changeset
from iris_vector_graph.ledger.client import GraphLedger, _CommitWireResult
from iris_vector_graph.ledger.errors import (
    LedgerError,
    ShapeMalformedError,
    UnknownShapeError,
    ValidatorNotInstalledError,
)
from iris_vector_graph.ledger.replay import GraphState, MutationRecord
from iris_vector_graph.ledger.shapes import (
    SHAPE_ID_PREFIX,
    SHAPE_LABEL,
    Shape,
    ShapeSet,
)

EDGE_SHAPE = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ivg: <urn:ivg:> .
ivg:TEdgeShape a sh:NodeShape ;
    sh:targetSubjectsOf ivg:T ;
    sh:class ivg:A ;
    sh:property [ sh:path ivg:T ; sh:class ivg:B ] .
"""

NAME_SHAPE = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ivg: <urn:ivg:> .
ivg:PersonShape a sh:NodeShape ;
    sh:targetClass ivg:Person ;
    sh:property [ sh:path <urn:ivg:prop/name> ; sh:minCount 1 ] .
"""


def _wire(seq=7):
    return _CommitWireResult(
        ok=True, revision_id=f"rev{seq}", replayed=False, stmt_ids={}, error_code=None, reason=None,
        raw_resp={"ok": True, "replayed": False, "stmt_ids": {}, "revision": {
            "seq": seq, "revision_id": f"rev{seq}", "parent_id": None, "kind": "changeset", "actor": "a",
            "actor_type": "system", "conn_user": "u", "committed_ms": 1, "op_count": 1}},
    )


class FakeReader:
    """What the live reader answers: the shape set at head."""

    def __init__(self, shapes=()):
        self.set = ShapeSet(tuple(shapes))
        self.reads = 0

    def has_shapes(self):
        return bool(self.set)

    def read(self):
        self.reads += 1
        return self.set


def _ledger(reader=None):
    eng = MagicMock()
    eng.conn = MagicMock()
    eng._schema_prefix = "Graph_KG"
    eng.namespace = "USER"
    eng._nkg_dirty = False
    eng.validate_shacl.return_value = ValidationReport(conforms=True)
    gl = GraphLedger(eng)
    reader = reader or FakeReader()
    gl._shape_reader = lambda: reader
    return gl, eng, reader


# --------------------------------------------------------------------------- #
# the shape set and its digest (FR-034)
# --------------------------------------------------------------------------- #


def test_the_digest_of_no_shapes_is_none():
    assert ShapeSet(()).digest is None
    assert not ShapeSet(())


def test_the_digest_is_a_function_of_content_not_of_registration_order():
    a, b = Shape("a", EDGE_SHAPE), Shape("b", NAME_SHAPE)
    assert ShapeSet((a, b)).digest == ShapeSet((b, a)).digest
    assert len(ShapeSet((a, b)).digest) == 64


def test_the_digest_changes_with_the_text_the_name_and_the_unreadable_allowance():
    base = ShapeSet((Shape("a", EDGE_SHAPE),)).digest
    assert ShapeSet((Shape("a", EDGE_SHAPE + " "),)).digest != base
    assert ShapeSet((Shape("b", EDGE_SHAPE),)).digest != base
    assert ShapeSet((Shape("a", EDGE_SHAPE, allow_unreadable=True),)).digest != base
    assert ShapeSet((Shape("a", EDGE_SHAPE),)).digest == base


def test_the_digest_is_pinned_by_hand():
    """Not read from the code under test: the construction, written out (sorted name, allowance, SHA-256 of the text)."""
    import hashlib

    text = "x"
    inner = hashlib.sha256(text.encode()).hexdigest()
    canon = json.dumps([{"allow_unreadable": False, "name": "n", "sha256": inner}], sort_keys=True,
                       separators=(",", ":"))
    assert ShapeSet((Shape("n", text),)).digest == hashlib.sha256(canon.encode()).hexdigest()


# --------------------------------------------------------------------------- #
# reading the shapes back from a state (FR-027: the set in force at any revision)
# --------------------------------------------------------------------------- #


def _rec(seq, ordinal, op, kind, eid, attr="", new=None):
    return MutationRecord(seq, ordinal, op, kind, eid, attr, None, new, None)


def _state_with(shapes):
    st = GraphState()
    o = 0
    for s in shapes:
        nid = SHAPE_ID_PREFIX + s.name
        o += 1
        st.apply(_rec(1, o, "create_node", "node", nid, new=""))
        o += 1
        st.apply(_rec(1, o, "add_label", "node", nid, SHAPE_LABEL, new=""))
        for k, v in s.props().items():
            o += 1
            st.apply(_rec(1, o, "set_prop", "node", nid, k, new=v))
    st.apply(_rec(1, 99, "create_node", "node", "plain", new=""))
    st.apply(_rec(1, 100, "add_label", "node", "plain", "Person", new=""))
    return st


def test_a_graph_state_gives_back_exactly_the_registered_shapes():
    a, b = Shape("edges", EDGE_SHAPE), Shape("names", NAME_SHAPE, allow_unreadable=True)
    got = ShapeSet.from_state(_state_with([a, b]))
    assert [(s.name, s.text, s.allow_unreadable) for s in got.shapes] == [
        ("edges", EDGE_SHAPE, False), ("names", NAME_SHAPE, True)]
    assert got.digest == ShapeSet((a, b)).digest


def test_a_state_without_shapes_gives_an_empty_set():
    assert not ShapeSet.from_state(_state_with([]))


def test_a_shape_node_missing_its_text_is_a_read_failure_not_an_absent_shape():
    st = GraphState()
    st.apply(_rec(1, 1, "create_node", "node", SHAPE_ID_PREFIX + "x", new=""))
    st.apply(_rec(1, 2, "add_label", "node", SHAPE_ID_PREFIX + "x", SHAPE_LABEL, new=""))
    with pytest.raises(LedgerError, match="x"):
        ShapeSet.from_state(st)


# --------------------------------------------------------------------------- #
# registering (story 5 scenario 8: recorded in the ledger)
# --------------------------------------------------------------------------- #


def _commit_capture(gl):
    sent = []

    def send(cs, *, kind="changeset", via=None):
        sent.append((cs, kind))
        return _wire()

    return sent, patch.object(gl, "_send_changeset", side_effect=send)


def test_registering_a_shape_commits_one_changeset_that_writes_the_shape_node():
    gl, eng, _ = _ledger()
    sent, p = _commit_capture(gl)
    with p:
        reg = gl.register_shape("edges", EDGE_SHAPE, actor="user:ada", message="edge classes")
    assert len(sent) == 1
    cs, kind = sent[0]
    assert kind == "changeset" and cs.actor == "user:ada" and cs.message == "edge classes"
    assert len(cs.ops) == 1
    op = cs.ops[0]
    assert op["op"] == "upsert_node" and op["id"] == "ivg:shape:edges" and op["labels"] == ["IvgShape"]
    assert op["props"]["turtle"] == EDGE_SHAPE and op["props"]["format"] == "turtle"
    assert op["props"]["allow_unreadable"] == "false" and op["props"]["name"] == "edges"
    assert reg.changed and reg.revision.seq == 7
    assert reg.shape_set_digest == ShapeSet((Shape("edges", EDGE_SHAPE),)).digest


def test_registering_is_not_gated_by_the_shapes_in_force_it_replaces():
    """A shape set that the head's own shapes would refuse to change can still be changed: nothing is validated."""
    gl, eng, reader = _ledger(FakeReader([Shape("edges", EDGE_SHAPE)]))
    sent, p = _commit_capture(gl)
    with p:
        gl.register_shape("edges", NAME_SHAPE)
    assert len(sent) == 1
    assert reader.reads == 1  # the read of the set it replaces; the gate (test_480_shapes_gate) would have read it too


def test_changing_a_shape_replaces_its_text_in_one_changeset_and_names_the_new_digest():
    gl, _, _ = _ledger(FakeReader([Shape("edges", EDGE_SHAPE)]))
    sent, p = _commit_capture(gl)
    with p:
        reg = gl.register_shape("edges", NAME_SHAPE)
    assert sent[0][0].ops[0]["props"]["turtle"] == NAME_SHAPE
    assert reg.shape_set_digest == ShapeSet((Shape("edges", NAME_SHAPE),)).digest


def test_registering_the_same_text_again_records_nothing():
    gl, _, _ = _ledger(FakeReader([Shape("edges", EDGE_SHAPE)]))
    sent, p = _commit_capture(gl)
    with p:
        reg = gl.register_shape("edges", EDGE_SHAPE)
    assert sent == []
    assert not reg.changed and reg.revision is None
    assert reg.shape_set_digest == ShapeSet((Shape("edges", EDGE_SHAPE),)).digest


def test_removing_a_shape_deletes_its_node_in_one_changeset():
    gl, _, _ = _ledger(FakeReader([Shape("edges", EDGE_SHAPE), Shape("names", NAME_SHAPE)]))
    sent, p = _commit_capture(gl)
    with p:
        rev = gl.remove_shape("edges", actor="user:ada")
    cs, _ = sent[0]
    assert cs.ops == [{"op": "delete_node", "id": "ivg:shape:edges", "mode": "detach"}]
    assert rev.seq == 7


def test_removing_a_shape_that_is_not_registered_is_an_error_and_records_nothing():
    gl, _, _ = _ledger(FakeReader([Shape("names", NAME_SHAPE)]))
    sent, p = _commit_capture(gl)
    with p, pytest.raises(UnknownShapeError, match="edges"):
        gl.remove_shape("edges")
    assert sent == []


def test_listing_the_shapes_in_force_reads_the_head():
    gl, _, reader = _ledger(FakeReader([Shape("edges", EDGE_SHAPE)]))
    got = gl.shapes()
    assert [s.name for s in got.shapes] == ["edges"] and reader.reads == 1


def test_listing_the_shapes_as_of_a_revision_reads_the_reconstruction_there():
    gl, _, reader = _ledger()
    state = _state_with([Shape("edges", EDGE_SHAPE)])
    with patch("iris_vector_graph.ledger.asof.read_state", return_value=(state, MagicMock())) as rs, \
            patch.object(gl, "_refuse_while_redacting"):
        got = gl.shapes(at="rev3")
    rs.assert_called_once()
    assert [s.name for s in got.shapes] == ["edges"] and reader.reads == 0


# --------------------------------------------------------------------------- #
# what registration refuses, and what it never skips
# --------------------------------------------------------------------------- #


def test_text_that_is_not_turtle_is_refused_by_name_and_nothing_is_recorded():
    gl, _, _ = _ledger()
    sent, p = _commit_capture(gl)
    with p, pytest.raises(ShapeMalformedError, match="bad"):
        gl.register_shape("bad", "this is { not turtle")
    assert sent == []


def test_a_shape_the_validator_cannot_load_is_refused_and_nothing_is_recorded():
    gl, _, _ = _ledger()
    sent, p = _commit_capture(gl)
    broken = """
    @prefix sh: <http://www.w3.org/ns/shacl#> .
    @prefix ivg: <urn:ivg:> .
    ivg:S a sh:NodeShape ; sh:targetClass ivg:A ; sh:property [ sh:minCount 1 ] .
    """  # a property shape with no sh:path
    with p, pytest.raises(ShapeMalformedError):
        gl.register_shape("broken", broken)
    assert sent == []


def test_registering_without_the_validator_is_a_named_error_not_a_silent_skip(monkeypatch):
    gl, _, _ = _ledger()
    sent, p = _commit_capture(gl)
    monkeypatch.setitem(sys.modules, "pyshacl", None)
    with p, pytest.raises(ValidatorNotInstalledError, match="pyshacl"):
        gl.register_shape("edges", EDGE_SHAPE)
    assert sent == []


def test_a_shape_name_that_cannot_be_an_id_is_refused():
    gl, _, _ = _ledger()
    for bad in ("", " ", None, 7):
        with pytest.raises((ValueError, TypeError)):
            gl.register_shape(bad, EDGE_SHAPE)


# --------------------------------------------------------------------------- #
# scenario 4: existing content that already violates the shape
# --------------------------------------------------------------------------- #


def test_registering_on_content_that_already_violates_succeeds_and_reports_the_violations():
    gl, eng, _ = _ledger()
    eng.validate_shacl.return_value = ValidationReport(
        conforms=False,
        violations=[Violation(focus_node="urn:ivg:old", shape="urn:ivg:PersonShape", message="m", severity="Violation")],
    )
    sent, p = _commit_capture(gl)
    with p:
        reg = gl.register_shape("names", NAME_SHAPE)
    assert len(sent) == 1 and reg.changed
    assert reg.existing_violations is not None and not reg.existing_violations.conforms
    assert [v.focus_node for v in reg.existing_violations.violations] == ["urn:ivg:old"]


def test_registration_says_when_it_did_not_look_at_existing_content():
    gl, eng, _ = _ledger()
    sent, p = _commit_capture(gl)
    with p:
        reg = gl.register_shape("names", NAME_SHAPE, check_existing=False)
    eng.validate_shacl.assert_not_called()
    assert reg.existing_violations is None


def test_a_failed_look_at_existing_content_refuses_the_registration():
    """Could not look is not conforms (story 2): nothing is recorded when the existing content could not be checked."""
    from iris_vector_graph.ledger.errors import CouldNotValidateError

    gl, eng, _ = _ledger()
    eng.validate_shacl.side_effect = RuntimeError("table unreadable")
    sent, p = _commit_capture(gl)
    with p, pytest.raises(CouldNotValidateError, match="table unreadable"):
        gl.register_shape("names", NAME_SHAPE)
    assert sent == []
