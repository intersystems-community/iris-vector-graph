"""4.8.0 (spec 265 story 5, scenario 3, FR-029): validation covers both ends of a relationship.

"A relationship of type T must have a source of class A and a target of class B." A changeset can break that by creating
a relationship to the wrong class, and by changing a node that an existing relationship ends at (taking class B from the
target). The second names only the target; the shape is on the source. The entities a shape ties to the ones a changeset
names are the nodes one relationship away, in either direction.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.ledger.changeset import Changeset
from iris_vector_graph.ledger.shape_gate import check_changeset
from iris_vector_graph.ledger.shapes import Shape, ShapeSet
from tests.unit.test_480_shapes_validate import PREFIX, World

# the story's shape, on the source: a T edge starts at an A and ends at a B
EDGE_ON_SOURCE = PREFIX + """
ivg:TEdge a sh:NodeShape ;
    sh:targetSubjectsOf ivg:T ;
    sh:class ivg:A ;
    sh:property [ sh:path ivg:T ; sh:class ivg:B ; sh:message "a T edge ends at a B" ] .
"""

# the same constraint written on the target: whatever a T edge ends at is a B
EDGE_ON_TARGET = PREFIX + """
ivg:TTarget a sh:NodeShape ;
    sh:targetObjectsOf ivg:T ;
    sh:class ivg:B .
"""

# a source must have at least one T edge
NEEDS_EDGE = PREFIX + """
ivg:NeedsT a sh:NodeShape ;
    sh:targetClass ivg:A ;
    sh:property [ sh:path ivg:T ; sh:minCount 1 ; sh:message "an A has a T edge" ] .
"""


def S(text, name="edges"):
    return ShapeSet((Shape(name, text),))


def cs(build):
    c = Changeset(actor="t", actor_type="system")
    build(c)
    return c


def linked():
    """a [A] -T-> b [B]: conforming."""
    return World({"a": {"labels": {"A"}}, "b": {"labels": {"B"}}}, [("a", "T", "b", None, {})])


def comps(rep):
    return sorted((v.focus, v.constraint.rsplit("#", 1)[1], v.value, v.operation_index) for v in rep.violations)


# --------------------------------------------------------------------------- #
# a changeset that names both ends
# --------------------------------------------------------------------------- #


def test_a_conforming_edge_commits():
    def build(c):
        c.create_node("a", ["A"])
        c.create_node("b", ["B"])
        c.create_relationship("a", "T", "b")

    assert check_changeset(cs(build), S(EDGE_ON_SOURCE), World()).conforms


def test_an_edge_to_a_target_of_the_wrong_class_is_rejected_naming_the_operation_and_the_shape():
    def build(c):
        c.create_node("a", ["A"])  # 0
        c.create_node("b", ["Wrong"])  # 1
        c.create_relationship("a", "T", "b")  # 2

    rep = check_changeset(cs(build), S(EDGE_ON_SOURCE), World())
    assert comps(rep) == [("a", "ClassConstraintComponent", "b", 2)]
    v = rep.violations[0]
    assert (v.shape, v.shape_name, v.path, v.message) == ("urn:ivg:TEdge", "edges", "urn:ivg:T", "a T edge ends at a B")


def test_an_edge_from_a_source_of_the_wrong_class_is_rejected():
    def build(c):
        c.create_node("a", ["Wrong"])
        c.create_node("b", ["B"])
        c.create_relationship("a", "T", "b")

    # a node-level constraint's value is the focus node itself (SHACL 4.1, sh:value of a node shape's result)
    assert comps(check_changeset(cs(build), S(EDGE_ON_SOURCE), World())) == [("a", "ClassConstraintComponent", "a", 2)]


def test_an_edge_between_existing_nodes_is_checked_against_the_classes_the_tables_hold():
    w = World({"a": {"labels": {"A"}}, "b": {"labels": {"Wrong"}}})
    rep = check_changeset(cs(lambda c: c.create_relationship("a", "T", "b")), S(EDGE_ON_SOURCE), w)
    assert comps(rep) == [("a", "ClassConstraintComponent", "b", 0)]
    ok = World({"a": {"labels": {"A"}}, "b": {"labels": {"B"}}})
    assert check_changeset(cs(lambda c: c.create_relationship("a", "T", "b")), S(EDGE_ON_SOURCE), ok).conforms


# --------------------------------------------------------------------------- #
# scenario 3: a change to one end of an existing edge
# --------------------------------------------------------------------------- #


def test_taking_the_class_from_the_target_of_an_existing_edge_is_rejected_though_the_shape_is_on_the_source():
    rep = check_changeset(cs(lambda c: c.remove_label("b", "B")), S(EDGE_ON_SOURCE), linked())
    assert comps(rep) == [("a", "ClassConstraintComponent", "b", 0)]


def test_the_same_change_is_rejected_when_the_shape_is_written_on_the_target():
    rep = check_changeset(cs(lambda c: c.remove_label("b", "B")), S(EDGE_ON_TARGET), linked())
    assert comps(rep) == [("b", "ClassConstraintComponent", "b", 0)]


def test_taking_the_class_from_the_source_of_an_existing_edge_is_rejected():
    rep = check_changeset(cs(lambda c: c.remove_label("a", "A")), S(EDGE_ON_SOURCE), linked())
    assert comps(rep) == [("a", "ClassConstraintComponent", "a", 0)]


def test_a_change_that_keeps_both_ends_in_their_classes_is_accepted():
    assert check_changeset(cs(lambda c: c.add_label("b", "Extra")), S(EDGE_ON_SOURCE), linked()).conforms
    assert check_changeset(cs(lambda c: c.set_property("b", "k", "v")), S(EDGE_ON_SOURCE), linked()).conforms


def test_deleting_the_target_of_an_edge_leaves_the_source_short_of_its_edge():
    rep = check_changeset(cs(lambda c: c.delete_node("b", mode="detach")), S(NEEDS_EDGE), linked())
    assert comps(rep) == [("a", "MinCountConstraintComponent", None, 0)]


def test_deleting_the_edge_itself_is_checked_against_both_ends():
    rep = check_changeset(cs(lambda c: c.delete_relationship(("a", "T", "b"))), S(NEEDS_EDGE), linked())
    assert comps(rep) == [("a", "MinCountConstraintComponent", None, 0)]
    other = World(
        {"a": {"labels": {"A"}}, "b": {"labels": {"B"}}, "c": {"labels": {"B"}}},
        [("a", "T", "b", None, {}), ("a", "T", "c", None, {})],
    )
    assert check_changeset(cs(lambda c: c.delete_relationship(("a", "T", "b"))), S(NEEDS_EDGE), other).conforms


def test_an_edge_in_a_named_graph_ties_its_ends_too():
    w = World({"a": {"labels": {"A"}}, "b": {"labels": {"B"}}}, [("a", "T", "b", "g1", {})])
    assert comps(check_changeset(cs(lambda c: c.remove_label("b", "B")), S(EDGE_ON_SOURCE), w)) == [
        ("a", "ClassConstraintComponent", "b", 0)
    ]


def test_an_edge_made_earlier_in_the_same_changeset_is_resolved_by_its_reference():
    def build(c):
        c.create_node("a", ["A"])
        c.create_node("b", ["B"])
        ref = c.create_relationship("a", "T", "b")  # 2
        c.delete_relationship(ref)  # 3: made and unmade

    assert check_changeset(cs(build), S(NEEDS_EDGE), World()).violations[0].focus == "a"


# --------------------------------------------------------------------------- #
# FR-033 across edges: what a commit did not cause does not block it
# --------------------------------------------------------------------------- #


def test_a_violation_on_a_tied_entity_that_was_there_before_does_not_block_the_commit():
    # a already violates: its edge to c ends at a Wrong. The commit changes b, which a is also tied to, without
    # making a worse
    w = World(
        {"a": {"labels": {"A"}}, "b": {"labels": {"B"}}, "c": {"labels": {"Wrong"}}},
        [("a", "T", "b", None, {}), ("a", "T", "c", None, {})],
    )
    assert check_changeset(cs(lambda c: c.set_property("b", "k", "v")), S(EDGE_ON_SOURCE), w).conforms


def test_a_new_violation_on_a_tied_entity_blocks_even_when_it_already_had_another():
    w = World(
        {"a": {"labels": {"A"}}, "b": {"labels": {"B"}}, "c": {"labels": {"Wrong"}}},
        [("a", "T", "b", None, {}), ("a", "T", "c", None, {})],
    )
    rep = check_changeset(cs(lambda c: c.remove_label("b", "B")), S(EDGE_ON_SOURCE), w)
    assert comps(rep) == [("a", "ClassConstraintComponent", "b", 0)], "only the value this commit broke, not c"


def test_a_touched_entity_is_held_to_the_shape_even_for_a_violation_it_already_had():
    w = World({"a": {"labels": {"A"}}, "c": {"labels": {"Wrong"}}}, [("a", "T", "c", None, {})])
    rep = check_changeset(cs(lambda c: c.set_property("a", "k", "v")), S(EDGE_ON_SOURCE), w)
    assert comps(rep) == [("a", "ClassConstraintComponent", "c", 0)]


# --------------------------------------------------------------------------- #
# the scope is the entities a changeset reaches, not the graph
# --------------------------------------------------------------------------- #


def test_the_reach_is_one_relationship_in_either_direction_and_nothing_else_is_a_focus():
    # a -T-> b -U-> c : a changeset on c reaches b (tied) and b's other end a only as a value-holder, never as focus
    w = World(
        {"a": {"labels": {"A"}}, "b": {"labels": {"B"}}, "c": {"labels": {"C"}}},
        [("a", "T", "b", None, {}), ("b", "U", "c", None, {})],
    )
    only_a_checks_c = PREFIX + """
    ivg:Far a sh:NodeShape ; sh:targetClass ivg:A ;
        sh:property [ sh:path ( ivg:T ivg:U ) ; sh:class ivg:C ] .
    """
    assert check_changeset(cs(lambda c: c.remove_label("c", "C")), S(only_a_checks_c), w).conforms


def test_a_large_graph_is_not_read_beyond_what_the_changeset_reaches():
    nodes = {f"n{i}": {"labels": {"B"}} for i in range(2000)} | {"a": {"labels": {"A"}}, "b": {"labels": {"B"}}}
    w = World(nodes, [("a", "T", "b", None, {})] + [(f"n{i}", "T", f"n{i + 1}", None, {}) for i in range(1999)])
    check_changeset(cs(lambda c: c.set_property("a", "k", "v")), S(EDGE_ON_SOURCE), w)
    read = {i for kind, ids in w.reads for i in ids}
    assert read == {"a", "b"}


def test_the_number_of_reads_does_not_grow_with_the_size_of_the_changeset():
    w = World({f"n{i}": {"labels": {"B"}} for i in range(300)})

    def build(c):
        for i in range(300):
            c.set_property(f"n{i}", "k", "v")

    check_changeset(cs(build), S(EDGE_ON_SOURCE), w)
    assert len(w.reads) <= 4, w.reads  # edges, edges of the tied ring, labels, props


INVERSE_ON_TARGET = PREFIX + """
ivg:Back a sh:NodeShape ; sh:targetClass ivg:B ;
    sh:property [ sh:path [ sh:inversePath ivg:T ] ; sh:class ivg:A ] .
"""


@pytest.mark.parametrize(
    "shape, build, focus",
    [
        (EDGE_ON_SOURCE, lambda c: c.remove_label("b", "B"), "a"),  # the target changed; the shape is on the source
        (INVERSE_ON_TARGET, lambda c: c.remove_label("a", "A"), "b"),  # the source changed; the shape is on the target
    ],
)
def test_tied_means_either_direction(shape, build, focus):
    rep = check_changeset(cs(build), S(shape), linked())
    assert [v.focus for v in rep.violations] == [focus] and rep.violations[0].operation_index == 0
