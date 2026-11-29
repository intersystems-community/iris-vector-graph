"""4.8.0 (spec 265 story 5 scenario 6, FR-031, edge case "Shapes and unreadable items"): could not validate.

A check that cannot be made is an error that says so. It is never "conforms" and never "no violations" (story 2). A
shape that needs an item recorded as unreadable cannot be shown satisfied, so the commit is refused naming the item,
unless the shape was registered with an explicit allowance. The unreadable items are the ledger's own list
(``ledger.unreadable_items()``): ``{"kind", "id", "attr"}``, a relationship's id being its tuple as canonical JSON.
"""

from __future__ import annotations

import json

import pytest

from iris_vector_graph.ledger.changeset import Changeset
from iris_vector_graph.ledger.errors import CouldNotValidateError
from iris_vector_graph.ledger.shape_gate import check_changeset
from iris_vector_graph.ledger.shapes import Shape, ShapeSet
from tests.unit.test_480_shapes_edges import EDGE_ON_SOURCE
from tests.unit.test_480_shapes_validate import PERSON_NAME, PREFIX, World


def cs(build):
    c = Changeset(actor="t", actor_type="system")
    build(c)
    return c


def item(kind, id, attr=""):
    return {"kind": kind, "id": id, "attr": attr, "seq": 3, "reason": "timeout", "detail": ""}


def rel(s, p, o, attr="", graph=None):
    return item("rel", json.dumps({"graph": graph, "o": o, "p": p, "s": s}, sort_keys=True, separators=(",", ":")), attr)


NAMES = ShapeSet((Shape("names", PERSON_NAME),))
NAMES_TOLERANT = ShapeSet((Shape("names", PERSON_NAME, allow_unreadable=True),))
W = lambda: World({"p": {"labels": {"Person"}, "props": {"name": "P"}}})  # noqa: E731


def refused(shape_set, items, build, world=None):
    with pytest.raises(CouldNotValidateError) as e:
        check_changeset(cs(build), shape_set, world or W(), unreadable=items)
    assert e.value.reason == "unreadable"
    return e.value


def test_a_property_a_shape_needs_that_is_unreadable_refuses_the_commit_naming_the_item():
    e = refused(NAMES, [item("node", "p", "prop:name")], lambda c: c.set_property("p", "age", "3"))
    assert e.items == [("node", "p", "prop:name")] and "p" in str(e) and "prop:name" in str(e)


def test_an_unreadable_item_is_not_read_as_an_absent_one_even_when_absent_would_violate_and_when_it_would_not():
    # absent name violates PERSON_NAME; unreadable is neither a violation nor a pass
    e = refused(NAMES, [item("node", "p", "prop:name")], lambda c: c.set_property("p", "age", "3"))
    assert not hasattr(e, "report")


def test_a_shape_registered_with_the_allowance_lets_the_commit_through_and_is_still_checked():
    ok = check_changeset(
        cs(lambda c: c.set_property("p", "age", "3")), NAMES_TOLERANT, W(), unreadable=[item("node", "p", "prop:name")]
    )
    assert ok.conforms
    bad = check_changeset(
        cs(lambda c: c.create_node("q", ["Person"])), NAMES_TOLERANT, W(), unreadable=[item("node", "p", "prop:name")]
    )
    assert [v.focus for v in bad.violations] == ["q"]


def test_marking_the_property_a_tolerant_shape_needs_unreadable_is_not_a_violation_of_that_shape():
    """The mark commit takes the value out of sight: under the allowance an unreadable property satisfies the shape,
    so the commit that records it is not refused for the absence it records."""
    w = World({"p": {"labels": {"Person"}}})
    ok = check_changeset(cs(lambda c: c.mark_property_unreadable("p", "name", "timeout")), NAMES_TOLERANT, w)
    assert ok.conforms
    # the same mark under a strict shape is refused (could not validate), tested above
    # an unrelated violation in the same changeset is still reported
    def build(c):
        c.mark_property_unreadable("p", "name", "timeout")
        c.create_node("q", ["Person"])

    bad = check_changeset(cs(build), NAMES_TOLERANT, w)
    assert [v.focus for v in bad.violations] == ["q"]


def test_the_allowance_is_per_shape():
    mixed = ShapeSet((Shape("names", PERSON_NAME, allow_unreadable=True), Shape("edges", EDGE_ON_SOURCE)))
    w = World({"a": {"labels": {"A"}}, "b": {"labels": {"B"}}}, [("a", "T", "b", None, {})])
    # the unreadable property is needed by the tolerant shape only: through
    assert check_changeset(cs(lambda c: c.set_property("a", "k", "v")), mixed, w,
                           unreadable=[item("node", "a", "prop:name")]).conforms
    # a relationship the strict shape needs: refused
    refused(mixed, [rel("a", "T", "b")], lambda c: c.set_property("a", "k", "v"), w)


def test_an_unreadable_property_no_shape_mentions_does_not_matter():
    assert check_changeset(
        cs(lambda c: c.set_property("p", "age", "3")), NAMES, W(), unreadable=[item("node", "p", "prop:nickname")]
    ).conforms


def test_an_unreadable_item_outside_what_the_changeset_reaches_does_not_matter():
    assert check_changeset(
        cs(lambda c: c.set_property("p", "age", "3")), NAMES, W(), unreadable=[item("node", "far-away", "prop:name")]
    ).conforms


def test_a_changeset_that_resolves_the_item_is_checked_normally():
    ok = check_changeset(
        cs(lambda c: c.set_property("p", "name", "P2")), NAMES, W(), unreadable=[item("node", "p", "prop:name")]
    )
    assert ok.conforms


def test_a_changeset_that_marks_an_item_unreadable_that_a_shape_needs_is_refused():
    e = refused(NAMES, [], lambda c: c.mark_property_unreadable("p", "name", "timeout"))
    assert e.items == [("node", "p", "prop:name")]


def test_an_unreadable_label_set_refuses_when_a_shape_is_about_classes():
    e = refused(NAMES, [item("node", "p", "labels")], lambda c: c.set_property("p", "age", "3"))
    assert e.items == [("node", "p", "labels")]


def test_an_unreadable_node_refuses():
    refused(NAMES, [item("node", "p", "")], lambda c: c.set_property("p", "age", "3"))


def test_an_unreadable_relationship_of_a_type_a_shape_names_refuses_and_of_another_type_does_not():
    w = World({"a": {"labels": {"A"}}, "b": {"labels": {"B"}}}, [("a", "T", "b", None, {})])
    e = refused(ShapeSet((Shape("edges", EDGE_ON_SOURCE),)), [rel("a", "T", "c")], lambda c: c.set_property("a", "k", "v"), w)
    assert e.items == [("rel", json.dumps({"graph": None, "o": "c", "p": "T", "s": "a"}, sort_keys=True, separators=(",", ":")), "")]
    assert check_changeset(cs(lambda c: c.set_property("a", "k", "v")), ShapeSet((Shape("edges", EDGE_ON_SOURCE),)), w,
                           unreadable=[rel("a", "OTHER", "c")]).conforms


def test_every_item_is_named_not_only_the_first():
    e = refused(NAMES, [item("node", "p", "prop:name"), item("node", "p", "labels")], lambda c: c.set_property("p", "k", "v"))
    assert sorted(e.items) == [("node", "p", "labels"), ("node", "p", "prop:name")]


def test_the_unreadable_check_comes_before_the_violation_check():
    """A changeset that would violate and also depends on an unreadable item says it could not look, not that it
    violated: the violation might be an artefact of what could not be read."""
    def build(c):
        c.create_node("q", ["Person"])  # violates the shape
        c.set_property("p", "age", "3")  # and reaches the node whose name could not be read

    refused(NAMES, [item("node", "p", "prop:name")], build)


# --------------------------------------------------------------------------- #
# the ledger reads the list; a read that fails is could not validate
# --------------------------------------------------------------------------- #


def test_the_gate_reads_the_ledgers_unreadable_items_and_a_failed_read_is_could_not_validate():
    from unittest.mock import patch

    from tests.unit.test_480_shapes_gate import Rig, cs_of, person

    world = World({"ada": {"labels": {"Person"}}})
    with Rig([Shape("names", PERSON_NAME)], world=world) as r:
        r.ledger.unreadable_items = lambda: [item("node", "ada", "prop:name")]
        with pytest.raises(CouldNotValidateError) as e:
            r.ledger.commit(cs_of(lambda c: c.set_property("ada", "age", "3")))
        assert e.value.reason == "unreadable" and r.sent == []

        from iris_vector_graph.ledger.errors import LedgerVerificationReadError

        def boom():
            raise LedgerVerificationReadError("could not read the unreadable items")

        r.ledger.unreadable_items = boom
        with pytest.raises(CouldNotValidateError) as e2:
            r.ledger.commit(cs_of(lambda c: c.set_property("ada", "age", "3")))
        assert e2.value.reason == "read_failed" and r.sent == []
