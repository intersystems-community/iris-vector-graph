"""4.8.0: a SHACL shape on a superclass applies to the nodes of its subclasses, through the graph's rdfs:subClassOf
edges, in validate_shacl and in the ledger's commit-time shape gate. Live, the `default` route.

Needs a scratch namespace for IVG_NAMESPACE (an IVG470*-style name made by scripts/dev/make_scratch_namespace.py) with
this checkout's classes deployed. Reuses the world of test_472_ledger_verify_graph_e2e (the ledger reset before and
after each case). The rows these cases own are the class nodes and imported instances (`http://example.org/...`,
`urn:ivg:...`), the instances created by id (`v472sc...`, removed by the world's reset) and the shapes' own nodes
(`ivg:shape:*`); this file's fixture deletes the first and last, then the world checks the namespace is empty.

The hierarchy is Technician < IndividualContributor < Employee < Person, loaded with import_rdf: rdfs:subClassOf edges
between nodes named by the class IRIs. The shape says an Employee has a badge. The answers are written by hand from
what each case built. The cases marked xfail(strict=True) state what the release branch answered before the fix
(e32c6652): a subclass instance named in node_ids, or written by a commit, was not checked.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.ledger import Changeset
from iris_vector_graph.ledger.errors import ShapeViolationError
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

# pyshacl and rdflib are in the dev extra: a missing one must fail the import, never skip the file
import pyshacl  # noqa: E402,F401
import rdflib  # noqa: E402,F401

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

EX = "http://example.org/"
P = "v472sc"  # the world's reset removes ids starting v472
TECH, IC, EMP, PERSON, CONTRACTOR = (EX + n for n in ("Technician", "IndividualContributor", "Employee", "Person", "Contractor"))
OWNED = ("http://example.org/%", "urn:ivg:%", "ivg:shape:%", f"{P}%")

HIERARCHY_TTL = """
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix ex: <http://example.org/> .
ex:Technician rdfs:subClassOf ex:IndividualContributor .
ex:IndividualContributor rdfs:subClassOf ex:Employee .
ex:Employee rdfs:subClassOf ex:Person .
ex:Contractor rdfs:subClassOf ex:Person .
"""

# the short-label form: the label `Technician` is exported as <urn:ivg:Technician>
SHORT_HIERARCHY_TTL = """
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<urn:ivg:Technician> rdfs:subClassOf <urn:ivg:IndividualContributor> .
<urn:ivg:IndividualContributor> rdfs:subClassOf <urn:ivg:Employee> .
"""


def badge_shape(cls: str = EMP) -> str:
    return f"""
@prefix sh: <http://www.w3.org/ns/shacl#> .
<{EX}EmpShape> a sh:NodeShape ;
    sh:targetClass <{cls}> ;
    sh:property [ sh:path <urn:ivg:prop/badge> ; sh:minCount 1 ; sh:message "an Employee has a badge" ] .
"""


EMPLOYEE_BADGE = badge_shape()


@pytest.fixture()
def w(world):  # noqa: F811
    _reset(world)
    yield world
    _reset(world)


def _delete_owned(world):
    s = world.schema
    for table, cols in (("rdf_edges", ("s", "o_id")), ("rdf_props", ("s",)), ("rdf_labels", ("s",)), ("nodes", ("node_id",))):
        where = " OR ".join(f"{c} LIKE ?" for c in cols for _ in OWNED)
        world.sql(f"DELETE FROM {s}.{table} WHERE {where}", [p for _ in cols for p in OWNED])
    world.conn.commit()


def _reset(world):
    world.native.classMethodValue("Graph.KG.Ledger", "PurgeAll")
    world.engine.ledger._refresh_guard()
    _delete_owned(world)
    world.native.classMethodValue("Graph.KG.LedgerShapeLog", "Clear")
    world.engine.ledger.shape_scope_limit = 20_000
    world.reset()  # the ledger purged again, the v472 ids wiped, and the namespace checked empty


def _import(w, tmp_path, ttl, name="h.ttl"):
    f = tmp_path / name
    f.write_text(ttl)
    return w.engine.import_rdf(str(f))


def _commit(w, build):
    cs = Changeset(actor="user:ada", actor_type="human")
    build(cs)
    return w.engine.ledger.commit(cs)


def _rows(w):
    """Every row these cases own, graph included."""
    s = w.schema

    def q(select, col, extra=""):
        like = " OR ".join(f"{col} LIKE ?" for _ in OWNED)
        rows = w.sql(f"{select} WHERE {extra}({like})", list(OWNED))
        return sorted(tuple("" if v is None else str(v) for v in r) for r in rows)

    return {
        "nodes": q(f"SELECT node_id, graph_id FROM {s}.nodes", "node_id"),
        "labels": q(f"SELECT s, label, graph_id FROM {s}.rdf_labels", "s"),
        "props": q(f'SELECT s, "key", val, graph_id FROM {s}.rdf_props', "s", "\"key\" <> 'id' AND "),
        "edges": q(f"SELECT s, p, o_id, graph_id FROM {s}.rdf_edges", "s"),
    }


def _snapshot(w):
    led = w.engine.ledger
    return {
        "head": led.head().revision_id,
        "history": [r.revision_id for r in led.history(limit=10_000).revisions],
        "commits_ok": led.stats().commits_ok,
        "rows": _rows(w),
    }


def _focus(report):
    return sorted(v.focus_node for v in report.violations)


# --------------------------------------------------------------------------- #
# (a) labels plus a hierarchy imported with import_rdf, then validate_shacl
# --------------------------------------------------------------------------- #


def test_a1_the_import_writes_the_hierarchy_as_subclass_edges_between_class_nodes(w, tmp_path):
    _import(w, tmp_path, HIERARCHY_TTL)
    sub = "http://www.w3.org/2000/01/rdf-schema#subClassOf"
    assert [e for e in _rows(w)["edges"]] == sorted(
        [(TECH, sub, IC, ""), (IC, sub, EMP, ""), (EMP, sub, PERSON, ""), (CONTRACTOR, sub, PERSON, "")])


def test_a2_validating_the_whole_graph_finds_the_labelled_technician_without_a_badge(w, tmp_path):
    _import(w, tmp_path, HIERARCHY_TTL)
    w.engine.create_node(f"{P}t1", labels=[TECH])
    w.engine.create_node(f"{P}t2", labels=[TECH], properties={"badge": "B2"})
    w.engine.create_node(f"{P}c1", labels=[CONTRACTOR])  # a Person, not an Employee
    rep = w.engine.validate_shacl(EMPLOYEE_BADGE)
    assert _focus(rep) == [f"urn:ivg:{P}t1"]
    assert [v.path for v in rep.violations] == ["urn:ivg:prop/badge"]


@pytest.mark.xfail(strict=True, reason="before the fix: node_ids left the class nodes' subClassOf edges out")
def test_a3_validating_node_ids_finds_the_labelled_technician_without_a_badge(w, tmp_path):
    _import(w, tmp_path, HIERARCHY_TTL)
    w.engine.create_node(f"{P}t1", labels=[TECH])
    w.engine.create_node(f"{P}t2", labels=[TECH], properties={"badge": "B2"})
    rep = w.engine.validate_shacl(EMPLOYEE_BADGE, node_ids=[f"{P}t1", f"{P}t2"])
    assert _focus(rep) == [f"urn:ivg:{P}t1"]


def test_a4_validating_node_ids_of_conforming_technicians_conforms(w, tmp_path):
    _import(w, tmp_path, HIERARCHY_TTL)
    w.engine.create_node(f"{P}t2", labels=[TECH], properties={"badge": "B2"})
    assert w.engine.validate_shacl(EMPLOYEE_BADGE, node_ids=[f"{P}t2"]).conforms


@pytest.mark.xfail(strict=True, reason="before the fix: node_ids left the class nodes' subClassOf edges out")
def test_a5_a_short_label_meets_a_hierarchy_named_by_urn_ivg_iris(w, tmp_path):
    _import(w, tmp_path, SHORT_HIERARCHY_TTL)
    w.engine.create_node(f"{P}t1", labels=["Technician"])
    rep = w.engine.validate_shacl(badge_shape("urn:ivg:Employee"), node_ids=[f"{P}t1"])
    assert _focus(rep) == [f"urn:ivg:{P}t1"]


def test_a6_a_short_label_does_not_meet_a_hierarchy_in_another_namespace(w, tmp_path):
    _import(w, tmp_path, HIERARCHY_TTL)
    w.engine.create_node(f"{P}t1", labels=["Technician"])  # <urn:ivg:Technician>, not <http://example.org/Technician>
    assert w.engine.validate_shacl(EMPLOYEE_BADGE).conforms


# --------------------------------------------------------------------------- #
# (b) the same through the ledger's shape gate
# --------------------------------------------------------------------------- #


def _ledger_with_shape(w, tmp_path, ttl=HIERARCHY_TTL):
    _import(w, tmp_path, ttl)
    led = w.engine.ledger
    led.enable()
    led.register_shape("emp", EMPLOYEE_BADGE)
    return led


@pytest.mark.xfail(strict=True, reason="before the fix: the gate never read the hierarchy, the commit was accepted")
def test_b1_a_commit_creating_a_technician_without_a_badge_is_rejected_and_nothing_is_written(w, tmp_path):
    _ledger_with_shape(w, tmp_path)
    before = _snapshot(w)
    with pytest.raises(ShapeViolationError) as e:
        _commit(w, lambda c: c.create_node(f"{P}t1", [TECH]))
    assert [(v.focus, v.shape, v.path, v.operation_index) for v in e.value.report.violations] == [
        (f"{P}t1", EX + "EmpShape", "urn:ivg:prop/badge", 0)]
    assert _snapshot(w) == before
    assert not [r for r in _rows(w)["nodes"] if r[0] == f"{P}t1"]


def test_b2_a_commit_creating_a_technician_with_a_badge_is_accepted(w, tmp_path):
    _ledger_with_shape(w, tmp_path)
    res = _commit(w, lambda c: c.create_node(f"{P}t2", [TECH], {"badge": "B2"}))
    assert res.validation.conforms
    rows = _rows(w)
    assert (f"{P}t2", TECH, "") in rows["labels"] and (f"{P}t2", "badge", "B2", "") in rows["props"]


# --------------------------------------------------------------------------- #
# (c) imported rdf:type edges, with and without materialize_inference("rdfs")
# --------------------------------------------------------------------------- #

INSTANCES_TTL = """
@prefix ex: <http://example.org/> .
ex:t1 a ex:Technician .
ex:t2 a ex:Technician ; ex:badge "B2" .
"""


def test_c1_imported_type_edges_whole_graph_finds_t1(w, tmp_path):
    _import(w, tmp_path, HIERARCHY_TTL)
    _import(w, tmp_path, INSTANCES_TTL, "i.ttl")
    assert _focus(w.engine.validate_shacl(EMPLOYEE_BADGE)) == [EX + "t1"]


@pytest.mark.xfail(strict=True, reason="before the fix: node_ids left the class nodes' subClassOf edges out")
def test_c2_imported_type_edges_node_ids_finds_t1(w, tmp_path):
    _import(w, tmp_path, HIERARCHY_TTL)
    _import(w, tmp_path, INSTANCES_TTL, "i.ttl")
    assert _focus(w.engine.validate_shacl(EMPLOYEE_BADGE, node_ids=[EX + "t1", EX + "t2"])) == [EX + "t1"]


def test_c3_after_materialize_inference_node_ids_finds_t1_through_the_inferred_type_edge(w, tmp_path):
    _import(w, tmp_path, HIERARCHY_TTL)
    _import(w, tmp_path, INSTANCES_TTL, "i.ttl")
    w.engine.materialize_inference("rdfs")
    typed = {(r[0], r[2]) for r in _rows(w)["edges"] if r[1].endswith("#type")}
    assert {(EX + "t1", EMP), (EX + "t1", PERSON)} <= typed  # the inferred rdf:type edges
    assert _focus(w.engine.validate_shacl(EMPLOYEE_BADGE, node_ids=[EX + "t1", EX + "t2"])) == [EX + "t1"]


def test_c4_materialize_inference_reads_no_label(w, tmp_path):
    # a node typed by a label gets no inferred rdf:type edge: materialize_inference reads rdf_edges only
    _import(w, tmp_path, HIERARCHY_TTL)
    w.engine.create_node(f"{P}t1", labels=[TECH])
    w.engine.materialize_inference("rdfs")
    rows = _rows(w)
    assert not [r for r in rows["edges"] if r[0] == f"{P}t1"]
    assert [r for r in rows["labels"] if r[0] == f"{P}t1"] == [(f"{P}t1", TECH, "")]


# --------------------------------------------------------------------------- #
# (d) a commit that adds a subClassOf edge, bringing existing nodes under a shape: a documented limit
# --------------------------------------------------------------------------- #


def test_d1_limit_a_new_subclass_edge_is_accepted_though_a_labelled_instance_now_breaks_the_shape(w, tmp_path):
    w.engine.create_node(f"{P}c1", labels=[CONTRACTOR])  # no badge
    _ledger_with_shape(w, tmp_path)
    res = _commit(w, lambda c: c.create_relationship(CONTRACTOR, "http://www.w3.org/2000/01/rdf-schema#subClassOf", EMP))
    assert res.validation.conforms  # the changeset names the two class nodes; c1 is tied to neither
    # the node does break the shape now, and validate_shacl says so
    assert _focus(w.engine.validate_shacl(EMPLOYEE_BADGE)) == [f"urn:ivg:{P}c1"]


def test_d2_a_new_subclass_edge_is_rejected_when_an_instance_is_typed_by_an_edge_to_that_class(w, tmp_path):
    _import(w, tmp_path, f"@prefix ex: <{EX}> .\nex:c2 a ex:Contractor .\n", "c.ttl")
    _ledger_with_shape(w, tmp_path)
    before = _snapshot(w)
    with pytest.raises(ShapeViolationError) as e:
        _commit(w, lambda c: c.create_relationship(CONTRACTOR, "http://www.w3.org/2000/01/rdf-schema#subClassOf", EMP))
    assert [v.focus for v in e.value.report.violations] == [EX + "c2"]
    assert _snapshot(w) == before
