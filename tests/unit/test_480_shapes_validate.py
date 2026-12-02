"""4.8.0 (spec 265 story 5, FR-028, FR-029, FR-033): what a changeset does to the graph, checked against the shapes.

The check is a projection: the entities a changeset touches, and the ones they are tied to (a relationship away), are
read from the tables, the changeset's operations are applied to that copy in memory, and the validator looks at the copy.
Nothing is written. The tables are faked here by a dict (``World``); the live cases are tests/e2e/test_480_shacl_e2e.py.

The answers are written by hand from what each case builds, never from the validator's own report of a graph the case
did not control.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.ledger.changeset import Changeset
from iris_vector_graph.ledger.errors import CouldNotValidateError
from iris_vector_graph.ledger.shape_gate import EdgeRow, check_changeset
from iris_vector_graph.ledger.shapes import Shape, ShapeSet

PREFIX = "@prefix sh: <http://www.w3.org/ns/shacl#> .\n@prefix ivg: <urn:ivg:> .\n"

PERSON_NAME = PREFIX + """
ivg:PersonShape a sh:NodeShape ;
    sh:targetClass ivg:Person ;
    sh:property [ sh:path <urn:ivg:prop/name> ; sh:minCount 1 ; sh:message "a Person has a name" ] .
"""

PERSON_AGE = PREFIX + """
ivg:AgeShape a sh:NodeShape ;
    sh:targetClass ivg:Person ;
    sh:property [ sh:path <urn:ivg:prop/age> ; sh:datatype <http://www.w3.org/2001/XMLSchema#integer> ;
                  sh:minInclusive 0 ] .
"""

PERSON_EMAIL_WARN = PREFIX + """
ivg:EmailShape a sh:NodeShape ;
    sh:targetClass ivg:Person ;
    sh:property [ sh:path <urn:ivg:prop/email> ; sh:minCount 1 ; sh:severity sh:Warning ] .
"""


class World:
    """The tables, as the reader the gate uses answers from them."""

    def __init__(self, nodes=None, edges=()):
        self.nodes = {k: {"labels": set(v.get("labels", ())), "props": dict(v.get("props", {}))} for k, v in (nodes or {}).items()}
        self.edges = [EdgeRow(*e) if not isinstance(e, EdgeRow) else e for e in edges]
        self.reads = []
        self.hierarchy_limits = []

    def edges_incident(self, ids):
        self.reads.append(("edges", sorted(ids)))
        ids = set(ids)
        return [e for e in self.edges if e.s in ids or e.o in ids]

    def labels(self, ids):
        self.reads.append(("labels", sorted(ids)))
        return {i: set(self.nodes[i]["labels"]) for i in ids if i in self.nodes}

    def props(self, ids):
        self.reads.append(("props", sorted(ids)))
        return {i: dict(self.nodes[i]["props"]) for i in ids if i in self.nodes}

    def class_hierarchy(self, limit):
        self.reads.append(("hierarchy", []))  # names no node: the whole hierarchy, every graph
        self.hierarchy_limits.append(limit)
        return [e for e in self.edges if e.p == "http://www.w3.org/2000/01/rdf-schema#subClassOf"][: limit + 1]


def shapes(*pairs):
    return ShapeSet(tuple(Shape(n, t) for n, t in pairs))


def cs(build):
    c = Changeset(actor="t", actor_type="system")
    build(c)
    return c


# --------------------------------------------------------------------------- #
# node and property shapes
# --------------------------------------------------------------------------- #


def test_a_changeset_that_conforms_has_no_violations():
    w = World()
    rep = check_changeset(cs(lambda c: c.create_node("ada", ["Person"], {"name": "Ada"})), shapes(("names", PERSON_NAME)), w)
    assert rep.violations == [] and rep.conforms


def test_a_node_missing_a_required_property_is_a_violation_naming_shape_focus_constraint_and_operation():
    w = World()

    def build(c):
        c.create_node("ok", ["Person"], {"name": "Ok"})
        c.create_node("nameless", ["Person"])  # operation 1

    rep = check_changeset(cs(build), shapes(("names", PERSON_NAME)), w)
    assert not rep.conforms
    (v,) = rep.violations
    assert v.focus == "nameless"
    assert v.shape_name == "names"
    assert v.shape == "urn:ivg:PersonShape"  # the node shape the property shape belongs to, not its blank node
    assert v.constraint == "http://www.w3.org/ns/shacl#MinCountConstraintComponent"
    assert v.message == "a Person has a name"
    assert v.path == "urn:ivg:prop/name"
    assert v.operation_index == 1


def test_the_operation_named_is_the_last_one_that_touched_the_focus_entity():
    w = World()

    def build(c):
        c.create_node("p", ["Person"], {"name": "P"})  # 0
        c.create_node("other", ["Thing"])  # 1
        c.remove_property("p", "name")  # 2: the violating state
        c.set_property("other", "k", "v")  # 3

    (v,) = check_changeset(cs(build), shapes(("names", PERSON_NAME)), w).violations
    assert (v.focus, v.operation_index) == ("p", 2)


def test_a_violation_that_a_later_operation_repairs_is_not_a_violation_of_the_changeset():
    w = World()

    def build(c):
        c.create_node("p", ["Person"])  # violates here
        c.set_property("p", "name", "P")  # and is repaired here

    assert check_changeset(cs(build), shapes(("names", PERSON_NAME)), w).conforms


def test_every_violating_entity_is_reported_not_only_the_first():
    w = World()

    def build(c):
        for i in range(3):
            c.create_node(f"n{i}", ["Person"])

    rep = check_changeset(cs(build), shapes(("names", PERSON_NAME)), w)
    assert sorted(v.focus for v in rep.violations) == ["n0", "n1", "n2"]
    assert sorted(v.operation_index for v in rep.violations) == [0, 1, 2]


def test_a_value_of_the_wrong_type_or_range_is_a_violation_of_the_shape_that_says_so():
    w = World()
    bad = check_changeset(cs(lambda c: c.create_node("p", ["Person"], {"age": "-4"})), shapes(("age", PERSON_AGE)), w)
    assert [v.constraint.rsplit("#", 1)[1] for v in bad.violations] == ["MinInclusiveConstraintComponent"]
    worse = check_changeset(cs(lambda c: c.create_node("p", ["Person"], {"age": "old"})), shapes(("age", PERSON_AGE)), w)
    assert "DatatypeConstraintComponent" in {v.constraint.rsplit("#", 1)[1] for v in worse.violations}
    good = check_changeset(cs(lambda c: c.create_node("p", ["Person"], {"age": "41"})), shapes(("age", PERSON_AGE)), w)
    assert good.conforms


def test_each_shape_of_the_set_is_checked_and_each_violation_names_its_own_shape():
    w = World()
    rep = check_changeset(
        cs(lambda c: c.create_node("p", ["Person"], {"age": "-1"})),
        shapes(("names", PERSON_NAME), ("age", PERSON_AGE)),
        w,
    )
    assert sorted((v.shape_name, v.constraint.rsplit("#", 1)[1]) for v in rep.violations) == [
        ("age", "MinInclusiveConstraintComponent"),
        ("names", "MinCountConstraintComponent"),
    ]


def test_a_warning_does_not_reject_and_is_reported_apart():
    w = World()
    rep = check_changeset(
        cs(lambda c: c.create_node("p", ["Person"], {"name": "P"})), shapes(("email", PERSON_EMAIL_WARN)), w
    )
    assert rep.conforms and rep.violations == []
    assert [x.focus for x in rep.warnings] == ["p"] and rep.warnings[0].severity == "Warning"


# --------------------------------------------------------------------------- #
# FR-033: content that already violates the shape does not block what does not touch it
# --------------------------------------------------------------------------- #


def test_a_commit_that_does_not_touch_the_violating_entity_is_not_blocked_by_it():
    w = World({"old": {"labels": {"Person"}}})  # violates PERSON_NAME already
    rep = check_changeset(cs(lambda c: c.create_node("ada", ["Person"], {"name": "Ada"})), shapes(("names", PERSON_NAME)), w)
    assert rep.conforms
    assert ("props", ["old"]) not in w.reads and ("labels", ["old"]) not in w.reads


def test_touching_a_violating_entity_and_leaving_it_violating_is_rejected():
    w = World({"old": {"labels": {"Person"}}})
    rep = check_changeset(cs(lambda c: c.set_property("old", "age", "3")), shapes(("names", PERSON_NAME)), w)
    assert [(v.focus, v.operation_index) for v in rep.violations] == [("old", 0)]


def test_touching_a_violating_entity_and_repairing_it_is_accepted():
    w = World({"old": {"labels": {"Person"}}})
    assert check_changeset(cs(lambda c: c.set_property("old", "name", "Old")), shapes(("names", PERSON_NAME)), w).conforms


# --------------------------------------------------------------------------- #
# the projection follows what each operation does
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "build, conforms",
    [
        (lambda c: c.remove_label("p", "Person"), True),  # no longer a Person: out of the shape
        (lambda c: c.add_label("q", "Person"), False),  # q has no name
        (lambda c: c.remove_property("p", "name"), False),
        (lambda c: c.set_property("p", "name", "Renamed"), True),
        (lambda c: c.delete_node("p"), True),
        (lambda c: c.upsert_node("p", ["Person"], {"name": "P"}), True),
    ],
)
def test_the_operations_change_the_projected_state_as_the_server_applies_them(build, conforms):
    w = World({"p": {"labels": {"Person"}, "props": {"name": "P"}}, "q": {"labels": {"Thing"}}})
    assert check_changeset(cs(build), shapes(("names", PERSON_NAME)), w).conforms is conforms


def test_a_property_value_is_read_as_the_export_reads_it():
    """'-4' is an integer, 'old' a string: the same literal typing the RDF export and validate_shacl use."""
    w = World({"p": {"labels": {"Person"}, "props": {"age": "30"}}})
    assert check_changeset(cs(lambda c: c.set_property("p", "age", "31")), shapes(("age", PERSON_AGE)), w).conforms


# --------------------------------------------------------------------------- #
# reads are bounded and say what they could not do
# --------------------------------------------------------------------------- #


def test_a_scope_over_the_limit_is_could_not_validate_not_a_partial_check():
    edges = [(f"hub", "T", f"n{i}", None, {}) for i in range(50)]
    w = World({f"n{i}": {"labels": {"B"}} for i in range(50)} | {"hub": {"labels": {"A"}}}, edges)
    with pytest.raises(CouldNotValidateError) as e:
        check_changeset(cs(lambda c: c.set_property("hub", "k", "v")), shapes(("names", PERSON_NAME)), w, scope_limit=10)
    assert e.value.reason == "scope_too_large"


def test_a_shape_that_does_not_parse_is_could_not_validate_naming_the_shape():
    bad = ShapeSet((Shape("broken", "this { is not turtle"),))
    with pytest.raises(CouldNotValidateError) as e:
        check_changeset(cs(lambda c: c.create_node("p")), bad, World())
    assert e.value.reason == "malformed_shape" and "broken" in str(e.value)


def test_a_shape_the_validator_cannot_load_is_could_not_validate_not_conforms():
    broken = PREFIX + "ivg:S a sh:NodeShape ; sh:targetClass ivg:Person ; sh:property [ sh:minCount 1 ] ."
    with pytest.raises(CouldNotValidateError) as e:
        check_changeset(cs(lambda c: c.create_node("p", ["Person"])), ShapeSet((Shape("broken", broken),)), World())
    assert e.value.reason in ("malformed_shape", "validator_error")


def test_a_read_that_fails_is_could_not_validate_not_an_empty_scope():
    class Boom(World):
        def labels(self, ids):
            raise RuntimeError("table unreadable")

    with pytest.raises(CouldNotValidateError) as e:
        check_changeset(cs(lambda c: c.create_node("p", ["Person"])), shapes(("names", PERSON_NAME)), Boom())
    assert e.value.reason == "read_failed" and "table unreadable" in str(e.value)


def test_a_statement_reference_that_cannot_be_resolved_is_could_not_validate_naming_the_operation():
    w = World({"a": {"labels": {"A"}}, "b": {"labels": {"B"}}}, [("a", "T", "b", None, {})])
    c = Changeset(actor="t", actor_type="system")
    c.delete_relationship(stmt_id="41")
    with pytest.raises(CouldNotValidateError) as e:
        check_changeset(c, shapes(("names", PERSON_NAME)), w)
    assert e.value.reason == "unresolved_reference" and "operation 0" in str(e.value)
