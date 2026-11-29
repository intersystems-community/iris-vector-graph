"""Spec 265 story 2 (IVG 4.8.0), slice (a): a changeset marks an item unreadable.

No IRIS. The wire shape of the `mark_unreadable` operation (a reason from a closed set, an optional detail), what the
builder refuses before anything is sent, and that the idempotency fingerprint tells a reason from a value.
"""

import json

import pytest

from iris_vector_graph.ledger import Changeset
from iris_vector_graph.ledger.changeset import UNREADABLE_REASONS
from iris_vector_graph.ledger.errors import ChangesetOperationError


def _cs():
    return Changeset(actor="a", actor_type="system")


def test_the_reasons_are_a_small_closed_set():
    assert set(UNREADABLE_REASONS) == {"error", "timeout", "refused", "unavailable"}


def test_a_property_marked_unreadable_has_the_documented_wire_shape():
    cs = _cs().mark_property_unreadable("pump-7", "status", "timeout", detail="no answer in 5 s")
    assert cs.ops == [
        {
            "op": "mark_unreadable",
            "item": "prop",
            "id": "pump-7",
            "key": "status",
            "reason": "timeout",
            "detail": "no answer in 5 s",
        }
    ]


def test_the_detail_is_optional_and_left_out_when_absent():
    cs = _cs().mark_property_unreadable("n", "k", "refused")
    assert "detail" not in cs.ops[0]


def test_a_node_a_label_set_a_relationship_and_a_qualifier_can_each_be_marked():
    cs = _cs()
    cs.mark_node_unreadable("n", "error")
    cs.mark_labels_unreadable("n", "unavailable")
    cs.mark_relationship_unreadable("a", "KNOWS", "b", "timeout", graph="g1")
    cs.mark_qualifier_unreadable(("a", "KNOWS", "b"), "w", "refused")
    cs.mark_qualifier_unreadable(stmt_id="12", key="w", reason="error")
    ops = cs.ops
    assert [(o["item"], o["reason"]) for o in ops] == [
        ("node", "error"),
        ("labels", "unavailable"),
        ("rel", "timeout"),
        ("qual", "refused"),
        ("qual", "error"),
    ]
    assert ops[0]["id"] == "n" and ops[1]["id"] == "n"
    assert ops[2]["tuple"] == {"s": "a", "p": "KNOWS", "o": "b", "graph": "g1"}
    assert ops[3]["ref"] == {"tuple": {"s": "a", "p": "KNOWS", "o": "b", "graph": None}} and ops[3]["key"] == "w"
    assert ops[4]["ref"] == {"stmt_id": "12"}
    cs.validate()


def test_an_unknown_reason_is_refused_naming_the_operation_and_the_allowed_set():
    with pytest.raises(ChangesetOperationError) as e:
        _cs().create_node("x").mark_property_unreadable("n", "k", "lost")
    assert "lost" in str(e.value) and "timeout" in str(e.value)
    assert e.value.op_index == 1


def test_a_reserved_property_cannot_be_marked():
    with pytest.raises(ChangesetOperationError, match="reserved_property"):
        _cs().mark_property_unreadable("n", "id", "error")


def test_a_detail_must_be_text():
    with pytest.raises(ChangesetOperationError, match="detail"):
        _cs().mark_property_unreadable("n", "k", "error", detail=5)


def test_the_wire_form_carries_the_marker_and_survives_canonical_json():
    cs = _cs().mark_node_unreadable("n", "timeout", detail="é")
    wire = json.loads(cs.canonical_json())
    assert wire["ops"][0]["item"] == "node" and wire["ops"][0]["detail"] == "é"


def test_the_fingerprint_tells_unreadable_from_a_value_and_one_reason_from_another():
    value = _cs().set_property("n", "k", "")
    unreadable = _cs().mark_property_unreadable("n", "k", "timeout")
    other_reason = _cs().mark_property_unreadable("n", "k", "refused")
    assert len({value.fingerprint(), unreadable.fingerprint(), other_reason.fingerprint()}) == 3


def test_a_changeset_of_only_marks_is_not_empty():
    _cs().mark_node_unreadable("n", "error").validate()


def test_a_mark_record_and_a_resolving_record_validate_against_the_published_record_schema():
    jsonschema = pytest.importorskip("jsonschema")
    from iris_vector_graph.ledger.replay import MutationRecord
    from tests.unit.test_ledger_changeset import SCHEMA_PATH

    with open(SCHEMA_PATH, encoding="utf-8") as f:
        schema = json.load(f)
    validator = jsonschema.Draft202012Validator({"$ref": "#/$defs/MutationRecord", "$defs": schema["$defs"]})
    new = json.dumps({"detail": None, "reason": "timeout"}, sort_keys=True, separators=(",", ":"))
    marked = MutationRecord(2, 1, "mark_unreadable", "node", "n", "prop:k", "v", new, None, [])
    resolved = MutationRecord(3, 1, "set_prop", "node", "n", "k", None, "x", None, ["prior_unreadable"])
    for r in (marked, resolved):
        assert [e.message for e in validator.iter_errors(r.to_wire())] == []


def test_every_mark_builder_validates_against_the_published_changeset_schema():
    jsonschema = pytest.importorskip("jsonschema")
    from tests.unit.test_ledger_changeset import SCHEMA_PATH

    with open(SCHEMA_PATH, encoding="utf-8") as f:
        schema = json.load(f)
    validator = jsonschema.Draft202012Validator({"$ref": "#/$defs/Changeset", "$defs": schema["$defs"]})
    cs = (
        _cs()
        .mark_node_unreadable("a", "error")
        .mark_labels_unreadable("a", "timeout", detail="d")
        .mark_property_unreadable("a", "k", "refused")
        .mark_relationship_unreadable("a", "R", "b", "unavailable", graph="g")
        .mark_qualifier_unreadable(("a", "R", "b"), "w", "error")
    )
    assert [e.message for e in validator.iter_errors(cs.to_wire())] == []
    bad = {"actor": "a", "actor_type": "system", "ops": [{"op": "mark_unreadable", "item": "prop", "reason": "lost"}]}
    assert list(validator.iter_errors(bad)) != []
