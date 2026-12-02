"""4.8.0: a SHACL shape on a superclass applies to the nodes of its subclasses, through the graph's rdfs:subClassOf edges.

SHACL targets the instances of a class through ``rdf:type/rdfs:subClassOf*`` (SHACL 1.0 section 2.1.3.2). The validator
runs without inference, so it follows the hierarchy only when the hierarchy's triples are in the data graph it is given.
``validate_shacl`` and the commit-time shape gate build that data graph from part of the tables: ``validate_shacl`` with
``node_ids`` reads those nodes only, and the gate reads the nodes a changeset reaches. Neither read the class nodes'
``rdfs:subClassOf`` edges, so a node labelled ``Technician`` passed a shape on ``Employee`` that it breaks.

The tables are faked: the gate's by ``World`` (tests/unit/test_480_shapes_validate.py), ``validate_shacl``'s by a cursor
that answers the statements it sends. The answers are written by hand from the hierarchy each case builds:
Technician is a subclass of IndividualContributor, which is a subclass of Employee, which is a subclass of Person. The
live cases are tests/e2e/test_480_shacl_subclass_e2e.py.

The cases marked ``xfail(strict=True)`` state what 4.8.0's release branch answered before the fix (e32c6652): a
subclass instance was not checked.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.ledger.changeset import Changeset
from iris_vector_graph.ledger.errors import CouldNotValidateError
from iris_vector_graph.ledger.shape_gate import EdgeRow, check_changeset
from iris_vector_graph.ledger.shapes import Shape, ShapeSet
from tests.unit.test_480_shapes_validate import World

# pyshacl and rdflib are in the dev extra: a missing one fails the import, never skips the file
import pyshacl  # noqa: E402,F401
import rdflib  # noqa: E402,F401

EX = "http://example.org/"
SUB = "http://www.w3.org/2000/01/rdf-schema#subClassOf"
TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"

TECH, IC, EMP, PERSON = (EX + n for n in ("Technician", "IndividualContributor", "Employee", "Person"))

#: Technician < IndividualContributor < Employee < Person, as import_rdf writes it: edges between the class nodes
HIERARCHY = [EdgeRow(TECH, SUB, IC), EdgeRow(IC, SUB, EMP), EdgeRow(EMP, SUB, PERSON)]


def shape_on(cls: str, key: str = "badge", name: str = "EmpShape") -> str:
    return f"""
@prefix sh: <http://www.w3.org/ns/shacl#> .
<{EX}{name}> a sh:NodeShape ;
    sh:targetClass <{cls}> ;
    sh:property [ sh:path <urn:ivg:prop/{key}> ; sh:minCount 1 ; sh:message "needs a {key}" ] .
"""


EMPLOYEE_BADGE = shape_on(EMP)
PERSON_BADGE = shape_on(PERSON, name="PersonShape")

# sh:class through the hierarchy: a manager edge ends at an Employee
MANAGER_IS_EMPLOYEE = f"""
@prefix sh: <http://www.w3.org/ns/shacl#> .
<{EX}ManagerShape> a sh:NodeShape ;
    sh:targetSubjectsOf <{EX}manager> ;
    sh:property [ sh:path <{EX}manager> ; sh:class <{EMP}> ] .
"""

# no class anywhere: the hierarchy is not needed
NAMED_THING = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
<http://example.org/KnowsShape> a sh:NodeShape ;
    sh:targetSubjectsOf <http://example.org/knows> ;
    sh:property [ sh:path <urn:ivg:prop/name> ; sh:minCount 1 ] .
"""


def shapes(*pairs):
    return ShapeSet(tuple(Shape(n, t) for n, t in pairs))


def cs(build):
    c = Changeset(actor="t", actor_type="system")
    build(c)
    return c


class HierarchyWorld(World):
    """``World`` with the class nodes and their edges, and the hierarchy read the fixed gate makes."""

    def __init__(self, nodes=None, edges=()):
        nodes = dict(nodes or {})
        for e in edges:
            for n in (e.s, e.o):
                nodes.setdefault(n, {})
        super().__init__(nodes, edges)

    def class_hierarchy(self, limit):
        self.reads.append(("hierarchy", limit))
        return [e for e in self.edges if e.p == SUB][: limit + 1]


# --------------------------------------------------------------------------- #
# the commit gate, a node typed by a label
# --------------------------------------------------------------------------- #


@pytest.mark.xfail(strict=True, reason="before the fix: the gate never read the hierarchy, a Technician was no Employee")
def test_gate_a_labelled_technician_without_the_badge_breaks_the_employee_shape():
    w = HierarchyWorld(edges=HIERARCHY)
    rep = check_changeset(cs(lambda c: c.create_node("t1", [TECH])), shapes(("emp", EMPLOYEE_BADGE)), w)
    assert [(v.focus, v.shape, v.path, v.operation_index) for v in rep.violations] == [
        ("t1", EX + "EmpShape", "urn:ivg:prop/badge", 0)
    ]


def test_gate_a_labelled_technician_with_the_badge_conforms():
    w = HierarchyWorld(edges=HIERARCHY)
    rep = check_changeset(cs(lambda c: c.create_node("t1", [TECH], {"badge": "B1"})), shapes(("emp", EMPLOYEE_BADGE)), w)
    assert rep.conforms and rep.violations == []


@pytest.mark.xfail(strict=True, reason="before the fix: three steps up the hierarchy were never read")
def test_gate_the_shape_reaches_three_steps_up():
    w = HierarchyWorld(edges=HIERARCHY)
    rep = check_changeset(cs(lambda c: c.create_node("t1", [TECH])), shapes(("person", PERSON_BADGE)), w)
    assert [v.focus for v in rep.violations] == ["t1"]


def test_gate_a_node_of_an_unrelated_class_is_not_targeted():
    w = HierarchyWorld(edges=HIERARCHY + [EdgeRow(EX + "Contractor", SUB, PERSON)])
    rep = check_changeset(cs(lambda c: c.create_node("c1", [EX + "Contractor"])), shapes(("emp", EMPLOYEE_BADGE)), w)
    assert rep.conforms


@pytest.mark.xfail(strict=True, reason="before the fix: a short label never met the hierarchy")
def test_gate_a_short_label_meets_a_hierarchy_named_by_urn_ivg_iris():
    # the label `Technician` is exported as <urn:ivg:Technician>; a hierarchy whose classes are named that way applies
    edges = [EdgeRow("urn:ivg:Technician", SUB, "urn:ivg:IndividualContributor"),
             EdgeRow("urn:ivg:IndividualContributor", SUB, "urn:ivg:Employee")]
    w = HierarchyWorld(edges=edges)
    rep = check_changeset(cs(lambda c: c.create_node("t1", ["Technician"])), shapes(("emp", shape_on("urn:ivg:Employee"))), w)
    assert [v.focus for v in rep.violations] == ["t1"]


def test_gate_a_short_label_does_not_meet_a_hierarchy_in_another_namespace():
    # `Technician` is <urn:ivg:Technician>, not <http://example.org/Technician>: the IRI rule, said in the docs
    w = HierarchyWorld(edges=HIERARCHY)
    rep = check_changeset(cs(lambda c: c.create_node("t1", ["Technician"])), shapes(("emp", EMPLOYEE_BADGE)), w)
    assert rep.conforms


@pytest.mark.xfail(strict=True, reason="before the fix: sh:class did not follow the hierarchy for a labelled target")
def test_gate_sh_class_follows_the_hierarchy():
    w = HierarchyWorld(nodes={"boss": {"labels": {TECH}}}, edges=HIERARCHY)
    ok = check_changeset(cs(lambda c: c.create_relationship("x", EX + "manager", "boss")), shapes(("m", MANAGER_IS_EMPLOYEE)), w)
    assert ok.conforms
    w2 = HierarchyWorld(nodes={"boss": {"labels": {EX + "Contractor"}}}, edges=HIERARCHY)
    bad = check_changeset(cs(lambda c: c.create_relationship("x", EX + "manager", "boss")), shapes(("m", MANAGER_IS_EMPLOYEE)), w2)
    assert [(v.focus, v.value) for v in bad.violations] == [("x", "boss")]


@pytest.mark.xfail(strict=True, reason="before the fix: the hierarchy was not read, whichever graph holds it")
def test_gate_a_hierarchy_in_a_named_graph_applies_as_the_gate_reads_every_graph_together():
    w = HierarchyWorld(edges=[EdgeRow(TECH, SUB, IC, "ontology"), EdgeRow(IC, SUB, EMP, "ontology")])
    rep = check_changeset(cs(lambda c: c.create_node("t1", [TECH])), shapes(("emp", EMPLOYEE_BADGE)), w)
    assert [v.focus for v in rep.violations] == ["t1"]


def test_gate_a_changeset_that_removes_the_subclass_edge_frees_the_node_from_the_shape():
    w = HierarchyWorld(nodes={"t1": {"labels": {TECH}}}, edges=HIERARCHY)

    def build(c):
        c.delete_relationship((IC, SUB, EMP, None))
        c.set_property("t1", "note", "x")

    rep = check_changeset(cs(build), shapes(("emp", EMPLOYEE_BADGE)), w)
    assert rep.conforms


@pytest.mark.xfail(strict=True, reason="before the fix: there was no hierarchy read and so no limit on it")
def test_gate_a_hierarchy_over_the_limit_is_could_not_validate_never_a_partial_check():
    w = HierarchyWorld(edges=HIERARCHY)
    with pytest.raises(CouldNotValidateError) as e:
        check_changeset(cs(lambda c: c.create_node("t1", [TECH], {"badge": "B"})), shapes(("emp", EMPLOYEE_BADGE)), w,
                        hierarchy_limit=2)
    assert e.value.reason == "hierarchy_too_large"
    assert "more than 2 rdfs:subClassOf edges" in str(e.value) and "nothing was recorded" in str(e.value)


def test_gate_shapes_without_a_class_never_read_the_hierarchy():
    w = HierarchyWorld(edges=HIERARCHY)
    check_changeset(cs(lambda c: c.create_relationship("a", EX + "knows", "b")), shapes(("k", NAMED_THING)), w)
    assert not [r for r in w.reads if r[0] == "hierarchy"]


@pytest.mark.xfail(strict=True, reason="before the fix: the hierarchy was not read at all")
def test_gate_reads_the_hierarchy_once_per_check_even_when_it_validates_twice():
    # a violation on a tied node makes the gate validate the state before the changeset as well
    w = HierarchyWorld(nodes={"t1": {"labels": {TECH}, "props": {"badge": "B"}}},
                       edges=HIERARCHY + [EdgeRow("t1", EX + "worksAt", "site")])
    check_changeset(cs(lambda c: c.remove_property("t1", "badge")), shapes(("emp", EMPLOYEE_BADGE)), w)
    assert [r for r in w.reads if r[0] == "hierarchy"] == [("hierarchy", 10_000)]


# --------------------------------------------------------------------------- #
# the commit gate, a node typed by an rdf:type edge (what import_rdf writes)
# --------------------------------------------------------------------------- #


def test_gate_an_rdf_type_edge_two_steps_below_the_shape_was_already_checked():
    # the class node is touched (an end of the new edge), its superclass is tied, and the tied node's edges are read:
    # two steps of the hierarchy were in the projection before the fix
    w = HierarchyWorld(edges=HIERARCHY)

    def build(c):
        c.create_node("t1")
        c.create_relationship("t1", TYPE, TECH)

    rep = check_changeset(cs(build), shapes(("emp", EMPLOYEE_BADGE)), w)
    assert [v.focus for v in rep.violations] == ["t1"]


@pytest.mark.xfail(strict=True, reason="before the fix: the third step up was outside the projection")
def test_gate_an_rdf_type_edge_three_steps_below_the_shape():
    w = HierarchyWorld(edges=HIERARCHY)

    def build(c):
        c.create_node("t1")
        c.create_relationship("t1", TYPE, TECH)

    rep = check_changeset(cs(build), shapes(("person", PERSON_BADGE)), w)
    assert [v.focus for v in rep.violations] == ["t1"]


# --------------------------------------------------------------------------- #
# limit (d): a changeset that changes the hierarchy is checked on the class nodes it names
# --------------------------------------------------------------------------- #


def test_limit_a_new_subclass_edge_does_not_check_the_labelled_instances_it_brings_under_a_shape():
    # Contractor becomes a subclass of Employee; c1 (labelled Contractor, no badge) now breaks the shape. The changeset
    # names the two class nodes only, and c1 is not tied to them by any relationship: it is not checked (documented)
    w = HierarchyWorld(nodes={"c1": {"labels": {EX + "Contractor"}}}, edges=HIERARCHY)
    rep = check_changeset(cs(lambda c: c.create_relationship(EX + "Contractor", SUB, EMP)), shapes(("emp", EMPLOYEE_BADGE)), w)
    assert rep.conforms


def test_limit_a_new_subclass_edge_rejects_an_instance_typed_by_an_edge_to_that_class():
    # c1 -rdf:type-> Contractor ties c1 to the class node the changeset names, so the new violation is found
    w = HierarchyWorld(nodes={"c1": {}}, edges=HIERARCHY + [EdgeRow("c1", TYPE, EX + "Contractor")])
    rep = check_changeset(cs(lambda c: c.create_relationship(EX + "Contractor", SUB, EMP)), shapes(("emp", EMPLOYEE_BADGE)), w)
    assert [v.focus for v in rep.violations] == ["c1"]


# --------------------------------------------------------------------------- #
# validate_shacl
# --------------------------------------------------------------------------- #


class FakeCursor:
    """Answers the statements validate_shacl sends: the label, property and edge reads of ``_build_rdflib_graph``
    (``s IN (...)`` when ``node_ids`` is given) and the hierarchy read (``WHERE p = ?``)."""

    def __init__(self, tables, log):
        self.t = tables
        self.log = log
        self._rows = []

    def execute(self, sql, params=()):
        params = list(params)
        self.log.append(sql)
        scoped = set(params) if " s IN (" in sql else None
        if ".rdf_labels" in sql:
            rows = [(s, lbl, g) for s, lbl, g in self.t["labels"]]
        elif ".rdf_props" in sql:
            rows = [(s, k, v, g) for s, k, v, g in self.t["props"]]
        elif ".rdf_edges" in sql and "WHERE p = ?" in sql:
            rows = [(s, o, g) for s, p, o, g in self.t["edges"] if p == params[0]]
            scoped = None
        elif ".rdf_edges" in sql:
            rows = [(s, p, o, None, g) for s, p, o, g in self.t["edges"]]
        else:
            raise AssertionError(f"a statement the fake does not know: {sql}")
        if scoped is not None:
            rows = [r for r in rows if r[0] in scoped]
        if sql.lstrip().upper().startswith("SELECT TOP"):
            n = int(sql.split()[2])
            rows = rows[:n]
        self._rows = rows

    def fetchmany(self, n):
        out, self._rows = self._rows[:n], self._rows[n:]
        return out

    def fetchall(self):
        out, self._rows = self._rows, []
        return out

    def close(self):
        pass


class FakeConn:
    def __init__(self, labels=(), props=(), edges=()):
        self.tables = {"labels": list(labels), "props": list(props), "edges": list(edges)}
        self.log = []

    def cursor(self):
        return FakeCursor(self.tables, self.log)


def engine_on(conn):
    from iris_vector_graph.engine import IRISGraphEngine

    eng = IRISGraphEngine.__new__(IRISGraphEngine)
    eng.conn = conn
    eng._schema_prefix = "Graph_KG"
    return eng


HIER_ROWS = [(TECH, SUB, IC, ""), (IC, SUB, EMP, ""), (EMP, SUB, PERSON, "")]


def test_validate_the_whole_graph_already_held_the_hierarchy():
    conn = FakeConn(labels=[("t1", TECH, "")], edges=HIER_ROWS)
    rep = engine_on(conn).validate_shacl(EMPLOYEE_BADGE)
    assert [(v.focus_node, v.path) for v in rep.violations] == [("urn:ivg:t1", "urn:ivg:prop/badge")]


@pytest.mark.xfail(strict=True, reason="before the fix: node_ids left the class nodes' edges out of the data graph")
def test_validate_node_ids_keeps_the_hierarchy():
    conn = FakeConn(labels=[("t1", TECH, ""), ("t2", TECH, "")], props=[("t2", "badge", "B2", "")], edges=HIER_ROWS)
    rep = engine_on(conn).validate_shacl(EMPLOYEE_BADGE, node_ids=["t1", "t2"])
    assert [v.focus_node for v in rep.violations] == ["urn:ivg:t1"]


@pytest.mark.xfail(strict=True, reason="before the fix: a hierarchy in a named graph was outside node_ids' read")
def test_validate_node_ids_a_hierarchy_in_a_named_graph_applies_as_every_graph_is_validated_together():
    conn = FakeConn(labels=[("t1", TECH, "")], edges=[(TECH, SUB, IC, "onto"), (IC, SUB, EMP, "onto")])
    rep = engine_on(conn).validate_shacl(EMPLOYEE_BADGE, node_ids=["t1"])
    assert [v.focus_node for v in rep.violations] == ["urn:ivg:t1"]


def test_validate_node_ids_with_the_badge_conforms():
    conn = FakeConn(labels=[("t1", TECH, "")], props=[("t1", "badge", "B", "")], edges=HIER_ROWS)
    assert engine_on(conn).validate_shacl(EMPLOYEE_BADGE, node_ids=["t1"]).conforms


@pytest.mark.xfail(strict=True, reason="before the fix: no hierarchy read, no limit")
def test_validate_node_ids_a_hierarchy_over_the_limit_is_could_not_validate(monkeypatch):
    from iris_vector_graph._engine import _rdf_utils

    monkeypatch.setattr(_rdf_utils, "HIERARCHY_LIMIT", 2)
    conn = FakeConn(labels=[("t1", TECH, "")], props=[("t1", "badge", "B", "")], edges=HIER_ROWS)
    with pytest.raises(CouldNotValidateError) as e:
        engine_on(conn).validate_shacl(EMPLOYEE_BADGE, node_ids=["t1"])
    assert e.value.reason == "hierarchy_too_large" and "more than 2 rdfs:subClassOf edges" in str(e.value)


def test_validate_the_whole_graph_sends_no_hierarchy_read():
    conn = FakeConn(labels=[("t1", TECH, "")], edges=HIER_ROWS)
    engine_on(conn).validate_shacl(EMPLOYEE_BADGE)
    assert not [s for s in conn.log if "WHERE p = ?" in s]
