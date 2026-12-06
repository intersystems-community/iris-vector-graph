"""4.9.0 plan item 1: the caller names the graphs the SHACL class hierarchy is read from (``hierarchy_graphs``).

4.8.0 read the ``rdfs:subClassOf`` edges of every graph, so an edge in graph A changed how graph B was checked and the
10,000-edge limit counted every graph. ``validate_shacl(hierarchy_graphs=[...])`` and
``ledger.register_shape(..., hierarchy_graphs=[...])`` name the graphs; ``rdfs:subClassOf`` edges of other graphs are
left out of the data the validator checks, and the limit counts only the named graphs. The default (``None``) is every
graph, as in 4.8.0. The default graph is named ``""``.

The tables are faked: the gate's by ``World`` (tests/unit/test_480_shapes_validate.py) with a graph-aware hierarchy
read, ``validate_shacl``'s by a cursor that answers the statements it sends. Every answer is written by hand from the
world each case builds:

* graph ``onto``: Technician < IndividualContributor < Employee (two edges) and Employee < Person (three in all);
* graph ``other``: Contractor < Employee (one edge; with ``onto`` it makes a Contractor an Employee).

The shape says an Employee has a badge. The live cases are tests/e2e/test_490_shacl_hierarchy_graphs_e2e.py.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from iris_vector_graph.ledger.changeset import Changeset
from iris_vector_graph.ledger.errors import CouldNotValidateError, LedgerVerificationReadError
from iris_vector_graph.ledger.shape_gate import EdgeRow, check_changeset
from iris_vector_graph.ledger.shapes import Shape, ShapeSet
from tests.unit.test_480_shapes_validate import World

# pyshacl and rdflib are in the dev extra: a missing one fails the import, never skips the file
import pyshacl  # noqa: E402,F401
import rdflib  # noqa: E402,F401

EX = "http://example.org/"
SUB = "http://www.w3.org/2000/01/rdf-schema#subClassOf"
TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
TECH, IC, EMP, PERSON, CONTRACTOR = (
    EX + n for n in ("Technician", "IndividualContributor", "Employee", "Person", "Contractor")
)

ONTO = [EdgeRow(TECH, SUB, IC, "onto"), EdgeRow(IC, SUB, EMP, "onto"), EdgeRow(EMP, SUB, PERSON, "onto")]
OTHER = [EdgeRow(CONTRACTOR, SUB, EMP, "other")]


def shape_on(cls: str, key: str = "badge", name: str = "EmpShape") -> str:
    return f"""
@prefix sh: <http://www.w3.org/ns/shacl#> .
<{EX}{name}> a sh:NodeShape ;
    sh:targetClass <{cls}> ;
    sh:property [ sh:path <urn:ivg:prop/{key}> ; sh:minCount 1 ; sh:message "needs a {key}" ] .
"""


EMPLOYEE_BADGE = shape_on(EMP)

# sh:class through the hierarchy: a manager edge ends at an Employee
MANAGER_IS_EMPLOYEE = f"""
@prefix sh: <http://www.w3.org/ns/shacl#> .
<{EX}ManagerShape> a sh:NodeShape ;
    sh:targetSubjectsOf <{EX}manager> ;
    sh:property [ sh:path <{EX}manager> ; sh:class <{EMP}> ] .
"""


def cs(build):
    c = Changeset(actor="t", actor_type="system")
    build(c)
    return c


def one(name, text, graphs=None):
    return ShapeSet((Shape(name, text, hierarchy_graphs=graphs),))


# --------------------------------------------------------------------------- #
# the argument
# --------------------------------------------------------------------------- #


def test_hierarchy_graphs_are_kept_sorted_and_once_and_none_means_every_graph():
    from iris_vector_graph._engine._rdf_utils import normalize_hierarchy_graphs

    assert normalize_hierarchy_graphs(None) is None
    assert normalize_hierarchy_graphs(["other", "onto", "onto"]) == ("onto", "other")
    assert normalize_hierarchy_graphs([]) == ()
    assert normalize_hierarchy_graphs([None, "onto"]) == ("", "onto")  # None in the list is the default graph


@pytest.mark.parametrize("bad", ["onto", [1], [b"onto"], 5])
def test_hierarchy_graphs_that_are_not_a_list_of_graph_ids_are_refused(bad):
    from iris_vector_graph._engine._rdf_utils import normalize_hierarchy_graphs

    with pytest.raises(TypeError):
        normalize_hierarchy_graphs(bad)


# --------------------------------------------------------------------------- #
# the shape set and its digest
# --------------------------------------------------------------------------- #


def test_a_shape_without_hierarchy_graphs_keeps_the_4_8_0_digest():
    """Pinned by hand: the 4.8.0 construction, with no key for the hierarchy, so every recorded digest still matches."""
    text = "x"
    canon = json.dumps([{"allow_unreadable": False, "name": "n", "sha256": hashlib.sha256(text.encode()).hexdigest()}],
                       sort_keys=True, separators=(",", ":"))
    assert ShapeSet((Shape("n", text),)).digest == hashlib.sha256(canon.encode()).hexdigest()


def test_the_digest_with_hierarchy_graphs_is_pinned_by_hand():
    text = "x"
    canon = json.dumps([{"allow_unreadable": False, "hierarchy_graphs": ["", "onto"], "name": "n",
                         "sha256": hashlib.sha256(text.encode()).hexdigest()}], sort_keys=True, separators=(",", ":"))
    assert ShapeSet((Shape("n", text, hierarchy_graphs=["onto", ""]),)).digest == hashlib.sha256(canon.encode()).hexdigest()


def test_the_digest_changes_when_the_hierarchy_graphs_change():
    every = one("emp", EMPLOYEE_BADGE).digest
    onto = one("emp", EMPLOYEE_BADGE, ["onto"]).digest
    both = one("emp", EMPLOYEE_BADGE, ["onto", "other"]).digest
    none = one("emp", EMPLOYEE_BADGE, []).digest
    assert len({every, onto, both, none}) == 4
    assert one("emp", EMPLOYEE_BADGE, ["other", "onto"]).digest == both  # order is not content


def test_hierarchy_graphs_are_a_property_of_the_shape_node_and_read_back():
    s = Shape("emp", EMPLOYEE_BADGE, hierarchy_graphs=["onto"])
    props = s.props()
    assert props["hierarchy_graphs"] == '["onto"]'
    back = ShapeSet.from_nodes([(s.node_id, props)])
    assert back.get("emp") == s and back.get("emp").hierarchy_graphs == ("onto",)
    assert back.digest == ShapeSet((s,)).digest


def test_a_shape_without_hierarchy_graphs_writes_no_property_for_them():
    assert "hierarchy_graphs" not in Shape("emp", EMPLOYEE_BADGE).props()
    assert ShapeSet.from_nodes([("ivg:shape:emp", Shape("emp", EMPLOYEE_BADGE).props())]).get("emp").hierarchy_graphs is None


@pytest.mark.parametrize("stored", ["onto", "[1]", "{}", "not json"])
def test_a_shape_node_with_unreadable_hierarchy_graphs_is_a_read_failure(stored):
    props = dict(Shape("emp", EMPLOYEE_BADGE).props(), hierarchy_graphs=stored)
    with pytest.raises(LedgerVerificationReadError, match="emp"):
        ShapeSet.from_nodes([("ivg:shape:emp", props)])


# --------------------------------------------------------------------------- #
# the gate
# --------------------------------------------------------------------------- #


class GraphWorld(World):
    """``World`` with a node for each end of its edges, and a hierarchy read that keeps to the graphs it is given."""

    def __init__(self, nodes=None, edges=()):
        nodes = dict(nodes or {})
        for e in edges:
            for n in (e.s, e.o):
                nodes.setdefault(n, {})
        super().__init__(nodes, edges)
        self.hierarchy_graphs = []

    def class_hierarchy(self, limit, graphs=None):
        self.hierarchy_graphs.append(graphs)
        self.hierarchy_limits.append(limit)
        rows = [e for e in self.edges if e.p == SUB and (graphs is None or (e.graph or "") in graphs)]
        return rows[: limit + 1]


def test_gate_an_ontology_in_its_own_graph_applies_to_the_data():
    w = GraphWorld(edges=ONTO + OTHER)
    rep = check_changeset(cs(lambda c: c.create_node("t1", [TECH])), one("emp", EMPLOYEE_BADGE, ["onto"]), w)
    assert [(v.focus, v.path) for v in rep.violations] == [("t1", "urn:ivg:prop/badge")]
    assert w.hierarchy_graphs == [("onto",)]


def test_gate_a_subclass_edge_in_a_graph_not_named_does_not_make_a_node_a_target():
    w = GraphWorld(edges=ONTO + OTHER)
    rep = check_changeset(cs(lambda c: c.create_node("c1", [CONTRACTOR])), one("emp", EMPLOYEE_BADGE, ["onto"]), w)
    assert rep.conforms


def test_gate_by_default_the_edge_in_the_other_graph_makes_the_node_a_target_as_in_4_8_0():
    w = GraphWorld(edges=ONTO + OTHER)
    rep = check_changeset(cs(lambda c: c.create_node("c1", [CONTRACTOR])), one("emp", EMPLOYEE_BADGE), w)
    assert [v.focus for v in rep.violations] == ["c1"]
    assert w.hierarchy_graphs == [None]


def test_gate_naming_both_graphs_makes_the_node_a_target():
    w = GraphWorld(edges=ONTO + OTHER)
    rep = check_changeset(cs(lambda c: c.create_node("c1", [CONTRACTOR])), one("emp", EMPLOYEE_BADGE, ["onto", "other"]), w)
    assert [v.focus for v in rep.violations] == ["c1"]


def test_gate_sh_class_does_not_accept_a_subclass_known_only_in_a_graph_not_named():
    w = GraphWorld(nodes={"boss": {"labels": {CONTRACTOR}}}, edges=ONTO + OTHER)
    bad = check_changeset(cs(lambda c: c.create_relationship("x", EX + "manager", "boss")),
                          one("m", MANAGER_IS_EMPLOYEE, ["onto"]), w)
    assert [(v.focus, v.value) for v in bad.violations] == [("x", "boss")]


def test_gate_sh_class_accepts_a_subclass_known_in_a_named_graph():
    w = GraphWorld(nodes={"boss": {"labels": {TECH}}}, edges=ONTO + OTHER)
    ok = check_changeset(cs(lambda c: c.create_relationship("x", EX + "manager", "boss")),
                         one("m", MANAGER_IS_EMPLOYEE, ["onto"]), w)
    assert ok.conforms


def test_gate_sh_class_by_default_accepts_the_subclass_from_every_graph_as_in_4_8_0():
    w = GraphWorld(nodes={"boss": {"labels": {CONTRACTOR}}}, edges=ONTO + OTHER)
    ok = check_changeset(cs(lambda c: c.create_relationship("x", EX + "manager", "boss")), one("m", MANAGER_IS_EMPLOYEE), w)
    assert ok.conforms


def test_gate_a_subclass_edge_read_with_the_scope_from_a_graph_not_named_does_not_count():
    # the rdf:type edge makes the Contractor class node touched, so its subClassOf edge in `other` is read with the
    # scope (edges_incident), not by the hierarchy read: it is left out of the check all the same
    w = GraphWorld(edges=ONTO + OTHER)

    def build(c):
        c.create_node("c1")
        c.create_relationship("c1", TYPE, CONTRACTOR)

    assert check_changeset(cs(build), one("emp", EMPLOYEE_BADGE, ["onto"]), w).conforms
    assert [v.focus for v in check_changeset(cs(build), one("emp", EMPLOYEE_BADGE), w).violations] == ["c1"]


def test_gate_the_changesets_own_subclass_edge_counts_only_in_a_named_graph():
    def build(graph):
        def b(c):
            c.create_node("c1", [CONTRACTOR])
            c.create_relationship(CONTRACTOR, SUB, EMP, graph=graph)
        return b

    w = GraphWorld(edges=ONTO)
    assert check_changeset(cs(build("other")), one("emp", EMPLOYEE_BADGE, ["onto"]), w).conforms
    rep = check_changeset(cs(build("onto")), one("emp", EMPLOYEE_BADGE, ["onto"]), w)
    assert [v.focus for v in rep.violations] == ["c1"]


def test_gate_the_default_graph_is_named_by_the_empty_string():
    w = GraphWorld(edges=[EdgeRow(CONTRACTOR, SUB, EMP, None)] + ONTO)
    assert [v.focus for v in check_changeset(cs(lambda c: c.create_node("c1", [CONTRACTOR])),
                                             one("emp", EMPLOYEE_BADGE, [""]), w).violations] == ["c1"]
    assert check_changeset(cs(lambda c: c.create_node("t1", [TECH])), one("emp", EMPLOYEE_BADGE, [""]), w).conforms


def test_gate_no_hierarchy_graph_means_no_hierarchy():
    w = GraphWorld(edges=ONTO + OTHER)
    assert check_changeset(cs(lambda c: c.create_node("t1", [TECH])), one("emp", EMPLOYEE_BADGE, []), w).conforms
    rep = check_changeset(cs(lambda c: c.create_node("e1", [EMP])), one("emp", EMPLOYEE_BADGE, []), w)
    assert [v.focus for v in rep.violations] == ["e1"]


def test_gate_the_limit_counts_only_the_named_graphs():
    # onto holds 3 edges, other 1: a limit of 3 lets the onto-only check through and refuses every graph together
    w = GraphWorld(edges=ONTO + OTHER)
    rep = check_changeset(cs(lambda c: c.create_node("t1", [TECH], {"badge": "B"})), one("emp", EMPLOYEE_BADGE, ["onto"]), w,
                          hierarchy_limit=3)
    assert rep.conforms
    with pytest.raises(CouldNotValidateError) as e:
        check_changeset(cs(lambda c: c.create_node("t1", [TECH], {"badge": "B"})), one("emp", EMPLOYEE_BADGE), w,
                        hierarchy_limit=3)
    assert e.value.reason == "hierarchy_too_large"
    with pytest.raises(CouldNotValidateError) as e:
        check_changeset(cs(lambda c: c.create_node("t1", [TECH], {"badge": "B"})),
                        one("emp", EMPLOYEE_BADGE, ["onto", "other"]), w, hierarchy_limit=3)
    assert e.value.reason == "hierarchy_too_large" and "onto" in str(e.value) and "other" in str(e.value)


def test_gate_each_shape_follows_its_own_hierarchy_graphs():
    # two shapes on Employee in one set: `strict` reads onto only (needs a badge), `wide` every graph (needs a code).
    # A Contractor is an Employee only through `other`, so only `wide` targets it
    strict = Shape("strict", shape_on(EMP, "badge", "StrictShape"), hierarchy_graphs=["onto"])
    wide = Shape("wide", shape_on(EMP, "code", "WideShape"))
    w = GraphWorld(edges=ONTO + OTHER)
    rep = check_changeset(cs(lambda c: c.create_node("c1", [CONTRACTOR])), ShapeSet((strict, wide)), w)
    assert [(v.focus, v.shape_name, v.path) for v in rep.violations] == [("c1", "wide", "urn:ivg:prop/code")]
    rep = check_changeset(cs(lambda c: c.create_node("t1", [TECH])), ShapeSet((strict, wide)), w)
    assert sorted((v.shape_name, v.path) for v in rep.violations) == [
        ("strict", "urn:ivg:prop/badge"), ("wide", "urn:ivg:prop/code")]
    assert sorted(w.hierarchy_graphs, key=str) == sorted([("onto",), None, ("onto",), None], key=str)


def test_gate_a_tied_node_is_held_to_the_named_graphs_before_and_after():
    # c1 -rdf:type-> Contractor ties c1 to the class node the changeset names. A subClassOf edge in `onto` makes c1 an
    # Employee without a badge, a new violation; the same edge in `other` is not part of the hierarchy
    w = GraphWorld(nodes={"c1": {}}, edges=ONTO + [EdgeRow("c1", TYPE, CONTRACTOR)])
    onto = check_changeset(cs(lambda c: c.create_relationship(CONTRACTOR, SUB, EMP, graph="onto")),
                           one("emp", EMPLOYEE_BADGE, ["onto"]), w)
    assert [v.focus for v in onto.violations] == ["c1"]
    other = check_changeset(cs(lambda c: c.create_relationship(CONTRACTOR, SUB, EMP, graph="other")),
                            one("emp", EMPLOYEE_BADGE, ["onto"]), w)
    assert other.conforms
    # a tied Technician (through onto) that already lacks its badge is an old violation: it never rejects
    w2 = GraphWorld(nodes={"t1": {"labels": {TECH}}}, edges=ONTO + [EdgeRow("t1", EX + "worksAt", "site")])
    assert check_changeset(cs(lambda c: c.set_property("site", "name", "S")), one("emp", EMPLOYEE_BADGE, ["onto"]), w2).conforms


# --------------------------------------------------------------------------- #
# validate_shacl
# --------------------------------------------------------------------------- #


class FakeCursor:
    """Answers the statements validate_shacl sends: the label, property and edge reads of ``_build_rdflib_graph``
    (``s IN (...)`` when ``node_ids`` is given) and the hierarchy read (``WHERE p = ?``), which keeps to the graphs
    bound after the predicate and to the default graph when the statement names it."""

    def __init__(self, tables, log):
        self.t = tables
        self.log = log
        self._rows = []

    def execute(self, sql, params=()):
        params = list(params)
        self.log.append((sql, params))
        scoped = set(params) if " s IN (" in sql else None
        if ".rdf_labels" in sql:
            rows = [(s, lbl, g) for s, lbl, g in self.t["labels"]]
        elif ".rdf_props" in sql:
            rows = [(s, k, v, g) for s, k, v, g in self.t["props"]]
        elif ".rdf_edges" in sql and "WHERE p = ?" in sql:
            rows = [(s, o, g) for s, p, o, g in self.t["edges"] if p == params[0]]
            if " AND " in sql:
                named = set(params[1:])
                default = "COALESCE(graph_id, '') = ''" in sql
                rows = [r for r in rows if (r[2] or "") in named or (default and not r[2])]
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


ONTO_ROWS = [(TECH, SUB, IC, "onto"), (IC, SUB, EMP, "onto"), (EMP, SUB, PERSON, "onto")]
OTHER_ROWS = [(CONTRACTOR, SUB, EMP, "other")]
# t1 is a Technician, c1 a Contractor, both in the data graph `data`, neither with a badge
DATA_LABELS = [("t1", TECH, "data"), ("c1", CONTRACTOR, "data")]


def _focus(rep):
    return sorted(v.focus_node for v in rep.violations)


@pytest.mark.parametrize("node_ids", [None, ["t1", "c1"]], ids=["whole-graph", "node-ids"])
def test_validate_an_ontology_in_its_own_graph_applies_and_an_edge_in_another_graph_does_not(node_ids):
    conn = FakeConn(labels=DATA_LABELS, edges=ONTO_ROWS + OTHER_ROWS)
    rep = engine_on(conn).validate_shacl(EMPLOYEE_BADGE, node_ids=node_ids, hierarchy_graphs=["onto"])
    assert _focus(rep) == ["urn:ivg:t1"]


@pytest.mark.parametrize("node_ids", [None, ["t1", "c1"]], ids=["whole-graph", "node-ids"])
def test_validate_by_default_every_graph_is_the_hierarchy_as_in_4_8_0(node_ids):
    conn = FakeConn(labels=DATA_LABELS, edges=ONTO_ROWS + OTHER_ROWS)
    rep = engine_on(conn).validate_shacl(EMPLOYEE_BADGE, node_ids=node_ids)
    assert _focus(rep) == ["urn:ivg:c1", "urn:ivg:t1"]


@pytest.mark.parametrize("node_ids", [None, ["x", "boss"]], ids=["whole-graph", "node-ids"])
def test_validate_sh_class_accepts_a_subclass_only_from_the_named_graphs(node_ids):
    edges = ONTO_ROWS + OTHER_ROWS + [("x", EX + "manager", "boss", "data")]
    contractor = FakeConn(labels=[("boss", CONTRACTOR, "data")], edges=edges)
    rep = engine_on(contractor).validate_shacl(MANAGER_IS_EMPLOYEE, node_ids=node_ids, hierarchy_graphs=["onto"])
    assert [(v.focus_node, v.value) for v in rep.violations] == [("urn:ivg:x", "urn:ivg:boss")]
    assert engine_on(contractor).validate_shacl(MANAGER_IS_EMPLOYEE, node_ids=node_ids).conforms  # every graph
    tech = FakeConn(labels=[("boss", TECH, "data")], edges=edges)
    assert engine_on(tech).validate_shacl(MANAGER_IS_EMPLOYEE, node_ids=node_ids, hierarchy_graphs=["onto"]).conforms


@pytest.mark.parametrize("node_ids", [None, ["t1", "c1"]], ids=["whole-graph", "node-ids"])
def test_validate_the_limit_counts_only_the_named_graphs(node_ids, monkeypatch):
    from iris_vector_graph._engine import _rdf_utils

    monkeypatch.setattr(_rdf_utils, "HIERARCHY_LIMIT", 3)
    conn = FakeConn(labels=DATA_LABELS, edges=ONTO_ROWS + OTHER_ROWS)
    assert _focus(engine_on(conn).validate_shacl(EMPLOYEE_BADGE, node_ids=node_ids, hierarchy_graphs=["onto"])) == [
        "urn:ivg:t1"]
    with pytest.raises(CouldNotValidateError) as e:
        engine_on(conn).validate_shacl(EMPLOYEE_BADGE, node_ids=node_ids, hierarchy_graphs=["onto", "other"])
    assert e.value.reason == "hierarchy_too_large" and "nothing was validated" in str(e.value)


def test_validate_node_ids_by_default_the_limit_counts_every_graph_as_in_4_8_0(monkeypatch):
    from iris_vector_graph._engine import _rdf_utils

    monkeypatch.setattr(_rdf_utils, "HIERARCHY_LIMIT", 3)
    conn = FakeConn(labels=DATA_LABELS, edges=ONTO_ROWS + OTHER_ROWS)
    with pytest.raises(CouldNotValidateError) as e:
        engine_on(conn).validate_shacl(EMPLOYEE_BADGE, node_ids=["t1"])
    assert e.value.reason == "hierarchy_too_large"


@pytest.mark.parametrize("node_ids", [None, ["t1", "c1"]], ids=["whole-graph", "node-ids"])
def test_validate_the_default_graph_is_named_by_the_empty_string(node_ids):
    rows = [(CONTRACTOR, SUB, EMP, "")] + ONTO_ROWS
    conn = FakeConn(labels=DATA_LABELS, edges=rows)
    assert _focus(engine_on(conn).validate_shacl(EMPLOYEE_BADGE, node_ids=node_ids, hierarchy_graphs=[""])) == [
        "urn:ivg:c1"]


@pytest.mark.parametrize("node_ids", [None, ["t1", "c1", "e1"]], ids=["whole-graph", "node-ids"])
def test_validate_no_hierarchy_graph_means_no_hierarchy(node_ids):
    conn = FakeConn(labels=DATA_LABELS + [("e1", EMP, "data")], edges=ONTO_ROWS + OTHER_ROWS)
    assert _focus(engine_on(conn).validate_shacl(EMPLOYEE_BADGE, node_ids=node_ids, hierarchy_graphs=[])) == [
        "urn:ivg:e1"]


def test_validate_the_default_sends_the_4_8_0_statements():
    conn = FakeConn(labels=DATA_LABELS, edges=ONTO_ROWS + OTHER_ROWS)
    engine_on(conn).validate_shacl(EMPLOYEE_BADGE)
    assert [s for s, _ in conn.log if "WHERE p = ?" in s] == []
    engine_on(conn).validate_shacl(EMPLOYEE_BADGE, node_ids=["t1"])
    assert [s for s, _ in conn.log if "WHERE p = ?" in s] == [
        "SELECT TOP 10001 s, o_id, graph_id FROM Graph_KG.rdf_edges WHERE p = ?"]


def test_validate_hierarchy_graphs_binds_the_graph_ids():
    conn = FakeConn(labels=DATA_LABELS, edges=ONTO_ROWS + OTHER_ROWS)
    engine_on(conn).validate_shacl(EMPLOYEE_BADGE, hierarchy_graphs=["onto", "o'ther"])
    ((sql, params),) = [(s, p) for s, p in conn.log if "WHERE p = ?" in s]
    assert params == [SUB, "o'ther", "onto"] and "o'ther" not in sql


# --------------------------------------------------------------------------- #
# register_shape
# --------------------------------------------------------------------------- #


def _ledger_with(shapes=()):
    from unittest.mock import MagicMock

    from iris_vector_graph._engine.shacl import ValidationReport
    from iris_vector_graph.ledger.client import GraphLedger

    class Reader:
        def __init__(self):
            self.set = ShapeSet(tuple(shapes))

        def has_shapes(self):
            return bool(self.set)

        def read(self):
            return self.set

    eng = MagicMock()
    eng.conn = MagicMock()
    eng._schema_prefix = "Graph_KG"
    eng.namespace = "USER"
    eng._nkg_dirty = False
    eng.validate_shacl.return_value = ValidationReport(conforms=True)
    gl = GraphLedger(eng)
    reader = Reader()
    gl._shape_reader = lambda: reader
    return gl, eng


def _capture(gl):
    from unittest.mock import patch

    from tests.unit.test_480_shapes_registry import _wire

    sent = []

    def send(cs, *, kind="changeset", via=None):
        sent.append(cs)
        return _wire()

    return sent, patch.object(gl, "_send_changeset", side_effect=send)


def test_register_shape_records_the_hierarchy_graphs_on_the_shape_node_and_in_the_digest():
    gl, eng = _ledger_with()
    sent, p = _capture(gl)
    with p:
        reg = gl.register_shape("emp", EMPLOYEE_BADGE, hierarchy_graphs=["onto"])
    (cs,) = sent
    assert cs.ops[0]["props"]["hierarchy_graphs"] == '["onto"]'
    assert reg.shape_set_digest == one("emp", EMPLOYEE_BADGE, ["onto"]).digest != one("emp", EMPLOYEE_BADGE).digest
    # the look at the existing content reads the same hierarchy the gate will
    assert eng.validate_shacl.call_args.kwargs["hierarchy_graphs"] == ("onto",)


def test_register_shape_without_hierarchy_graphs_writes_what_4_8_0_wrote():
    gl, eng = _ledger_with()
    sent, p = _capture(gl)
    with p:
        reg = gl.register_shape("emp", EMPLOYEE_BADGE)
    assert set(sent[0].ops[0]["props"]) == {"name", "turtle", "format", "allow_unreadable"}
    assert reg.shape_set_digest == one("emp", EMPLOYEE_BADGE).digest
    assert eng.validate_shacl.call_args.kwargs["hierarchy_graphs"] is None


def test_register_shape_again_with_other_hierarchy_graphs_is_a_change():
    gl, _ = _ledger_with([Shape("emp", EMPLOYEE_BADGE, hierarchy_graphs=["onto"])])
    sent, p = _capture(gl)
    with p:
        same = gl.register_shape("emp", EMPLOYEE_BADGE, hierarchy_graphs=["onto"])
        changed = gl.register_shape("emp", EMPLOYEE_BADGE, hierarchy_graphs=["onto", "other"])
    assert not same.changed and changed.changed and len(sent) == 1
    assert sent[0].ops[0]["props"]["hierarchy_graphs"] == '["onto","other"]'


def test_register_shape_refuses_hierarchy_graphs_that_are_not_a_list_and_records_nothing():
    gl, _ = _ledger_with()
    sent, p = _capture(gl)
    with p, pytest.raises(TypeError):
        gl.register_shape("emp", EMPLOYEE_BADGE, hierarchy_graphs="onto")
    assert sent == []


def test_register_shape_again_without_hierarchy_graphs_removes_the_property():
    """upsert_node merges properties: without a remove_prop the node kept the old graphs, and the shape read back with
    them (found live, test_490 e2e g3 and g5)."""
    gl, _ = _ledger_with([Shape("emp", EMPLOYEE_BADGE, hierarchy_graphs=["onto"])])
    sent, p = _capture(gl)
    with p:
        reg = gl.register_shape("emp", EMPLOYEE_BADGE)
    (cs,) = sent
    assert "hierarchy_graphs" not in cs.ops[0]["props"]
    assert cs.ops[1:] == [{"op": "remove_prop", "id": "ivg:shape:emp", "key": "hierarchy_graphs"}]
    assert reg.shape_set_digest == one("emp", EMPLOYEE_BADGE).digest
