"""4.9.0 plan item 1: the SHACL class hierarchy comes from the graphs the caller names (``hierarchy_graphs``), in
``validate_shacl`` (whole graph and ``node_ids``) and in the ledger's shape gate (``register_shape``). Live.

Needs a scratch namespace for IVG_NAMESPACE (an IVG470*-style name made by scripts/dev/make_scratch_namespace.py) with
this checkout's classes deployed. Reuses the world and the reset of test_480_shacl_subclass_e2e: the rows these cases
own are the class nodes (`http://example.org/...`), the data nodes (`v472sc9...`, removed by the world's reset) and the
shapes' own nodes (`ivg:shape:*`).

The world, loaded with import_rdf:

* graph ``onto``: Technician < IndividualContributor < Employee < Person (three rdfs:subClassOf edges);
* graph ``other``: Contractor < Employee (one edge);
* the data: a Technician and a Contractor, neither with a badge, in graph ``data`` (validate_shacl) or written by a
  commit (the gate).

The shape says an Employee has a badge. Under ``hierarchy_graphs=["onto"]`` the Technician is an Employee and the
Contractor is not; under the default (every graph, as 4.8.0) both are. Every answer is written by hand from that.
Before the change (release-4.9.0 at 52f2d14c) every case here failed: neither call took the argument.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from iris_vector_graph.ledger.errors import CouldNotValidateError, ShapeViolationError
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)
from tests.e2e.test_480_shacl_subclass_e2e import _commit, _import, _reset, _rows, _snapshot

# pyshacl and rdflib are in the dev extra: a missing one must fail the import, never skip the file
import pyshacl  # noqa: E402,F401
import rdflib  # noqa: E402,F401

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

EX = "http://example.org/"
P = "v472sc9"  # the world's reset removes ids starting v472
SUB = "http://www.w3.org/2000/01/rdf-schema#subClassOf"
TECH, EMP, CONTRACTOR = (EX + n for n in ("Technician", "Employee", "Contractor"))

ONTO_TTL = """
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix ex: <http://example.org/> .
ex:Technician rdfs:subClassOf ex:IndividualContributor .
ex:IndividualContributor rdfs:subClassOf ex:Employee .
ex:Employee rdfs:subClassOf ex:Person .
"""
OTHER_TTL = """
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix ex: <http://example.org/> .
ex:Contractor rdfs:subClassOf ex:Employee .
"""

EMPLOYEE_BADGE = f"""
@prefix sh: <http://www.w3.org/ns/shacl#> .
<{EX}EmpShape> a sh:NodeShape ;
    sh:targetClass <{EMP}> ;
    sh:property [ sh:path <urn:ivg:prop/badge> ; sh:minCount 1 ; sh:message "an Employee has a badge" ] .
"""

MANAGER_IS_EMPLOYEE = f"""
@prefix sh: <http://www.w3.org/ns/shacl#> .
<{EX}ManagerShape> a sh:NodeShape ;
    sh:targetSubjectsOf <{EX}manager> ;
    sh:property [ sh:path <{EX}manager> ; sh:class <{EMP}> ] .
"""


@pytest.fixture()
def w(world):  # noqa: F811
    _reset(world)
    world.engine.ledger.shape_hierarchy_limit = 10_000
    yield world
    world.engine.ledger.shape_hierarchy_limit = 10_000
    _reset(world)


def _write(tmp_path, name, text):
    f = tmp_path / name
    f.write_text(text)
    return f


def _import_into(w, tmp_path, ttl, graph):
    return w.engine.import_rdf(str(_write(tmp_path, f"{graph}.ttl", ttl)), graph=graph)


def _hierarchy(w, tmp_path):
    _import_into(w, tmp_path, ONTO_TTL, "onto")
    _import_into(w, tmp_path, OTHER_TTL, "other")
    sub = sorted((r[0], r[2], r[3]) for r in _rows(w)["edges"] if r[1] == SUB)
    assert sub == sorted([
        (TECH, EX + "IndividualContributor", "onto"), (EX + "IndividualContributor", EMP, "onto"),
        (EMP, EX + "Person", "onto"), (CONTRACTOR, EMP, "other"),
    ])


def _focus(report):
    return sorted(v.focus_node for v in report.violations)


# --------------------------------------------------------------------------- #
# validate_shacl, the whole graph and node_ids
# --------------------------------------------------------------------------- #

T1, C1, X, BOSS = (f"{P}{n}" for n in ("t1", "c1", "x", "boss"))
NODE_IDS = {"whole-graph": None, "node-ids": [T1, C1]}


@pytest.mark.parametrize("scope", list(NODE_IDS))
def test_v1_an_ontology_in_its_own_graph_applies_and_an_edge_in_another_graph_does_not(w, tmp_path, scope):
    _hierarchy(w, tmp_path)
    w.engine.create_node(T1, labels=[TECH], graph="data")
    w.engine.create_node(C1, labels=[CONTRACTOR], graph="data")
    before = _rows(w)
    node_ids = NODE_IDS[scope]
    assert _focus(w.engine.validate_shacl(EMPLOYEE_BADGE, node_ids=node_ids, hierarchy_graphs=["onto"])) == [
        f"urn:ivg:{T1}"]
    assert _focus(w.engine.validate_shacl(EMPLOYEE_BADGE, node_ids=node_ids)) == [f"urn:ivg:{C1}", f"urn:ivg:{T1}"]
    assert _focus(w.engine.validate_shacl(EMPLOYEE_BADGE, node_ids=node_ids, hierarchy_graphs=["onto", "other"])) == [
        f"urn:ivg:{C1}", f"urn:ivg:{T1}"]
    assert _rows(w) == before  # reads only


@pytest.mark.parametrize("scope", list(NODE_IDS))
def test_v2_sh_class_accepts_a_subclass_only_from_the_named_graphs(w, tmp_path, scope):
    _hierarchy(w, tmp_path)
    w.engine.create_node(X, graph="data")
    w.engine.create_node(BOSS, labels=[CONTRACTOR], graph="data")
    w.engine.create_edge(X, EX + "manager", BOSS, graph="data")
    node_ids = None if scope == "whole-graph" else [X, BOSS]
    rep = w.engine.validate_shacl(MANAGER_IS_EMPLOYEE, node_ids=node_ids, hierarchy_graphs=["onto"])
    assert [(v.focus_node, v.value) for v in rep.violations] == [(f"urn:ivg:{X}", f"urn:ivg:{BOSS}")]
    assert w.engine.validate_shacl(MANAGER_IS_EMPLOYEE, node_ids=node_ids).conforms  # every graph: a Contractor is one
    w.engine.create_node(f"{P}x2", graph="data")
    w.engine.create_node(f"{P}boss2", labels=[TECH], graph="data")
    w.engine.create_edge(f"{P}x2", EX + "manager", f"{P}boss2", graph="data")
    ids2 = None if scope == "whole-graph" else [f"{P}x2", f"{P}boss2"]
    rep2 = w.engine.validate_shacl(MANAGER_IS_EMPLOYEE, node_ids=ids2, hierarchy_graphs=["onto"])
    assert [v.focus_node for v in rep2.violations] == ([f"urn:ivg:{X}"] if ids2 is None else [])


@pytest.mark.parametrize("scope", list(NODE_IDS))
def test_v3_the_limit_counts_only_the_named_graphs(w, tmp_path, scope, monkeypatch):
    from iris_vector_graph._engine import _rdf_utils

    _hierarchy(w, tmp_path)
    w.engine.create_node(T1, labels=[TECH], graph="data")
    w.engine.create_node(C1, labels=[CONTRACTOR], graph="data")
    monkeypatch.setattr(_rdf_utils, "HIERARCHY_LIMIT", 3)  # onto holds 3, onto and other 4
    node_ids = NODE_IDS[scope]
    assert _focus(w.engine.validate_shacl(EMPLOYEE_BADGE, node_ids=node_ids, hierarchy_graphs=["onto"])) == [
        f"urn:ivg:{T1}"]
    with pytest.raises(CouldNotValidateError) as e:
        w.engine.validate_shacl(EMPLOYEE_BADGE, node_ids=node_ids, hierarchy_graphs=["onto", "other"])
    assert e.value.reason == "hierarchy_too_large"
    if node_ids is not None:  # 4.8.0's default counts every graph, with node_ids only
        with pytest.raises(CouldNotValidateError) as e:
            w.engine.validate_shacl(EMPLOYEE_BADGE, node_ids=node_ids)
        assert e.value.reason == "hierarchy_too_large"


def test_v4_the_default_graph_is_named_by_the_empty_string(w, tmp_path):
    _import(w, tmp_path, OTHER_TTL, "default.ttl")  # Contractor < Employee in the default graph
    _import_into(w, tmp_path, ONTO_TTL, "onto")
    w.engine.create_node(T1, labels=[TECH], graph="data")
    w.engine.create_node(C1, labels=[CONTRACTOR], graph="data")
    assert _focus(w.engine.validate_shacl(EMPLOYEE_BADGE, hierarchy_graphs=[""])) == [f"urn:ivg:{C1}"]
    assert _focus(w.engine.validate_shacl(EMPLOYEE_BADGE, node_ids=[T1, C1], hierarchy_graphs=[""])) == [
        f"urn:ivg:{C1}"]


# --------------------------------------------------------------------------- #
# the ledger's shape gate
# --------------------------------------------------------------------------- #


def _ledger(w, tmp_path, text=EMPLOYEE_BADGE, graphs=None, name="emp"):
    _hierarchy(w, tmp_path)
    led = w.engine.ledger
    led.enable()
    reg = led.register_shape(name, text, hierarchy_graphs=graphs)
    return led, reg


def _digest(name, text, graphs=None):
    """The shape set's digest, written out: 4.8.0's construction, plus the sorted graphs when they are named."""
    entry = {"allow_unreadable": False, "name": name, "sha256": hashlib.sha256(text.encode()).hexdigest()}
    if graphs is not None:
        entry["hierarchy_graphs"] = sorted(set(graphs))
    canon = json.dumps([entry], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()


def test_g1_a_commit_is_checked_against_the_named_graphs_only(w, tmp_path):
    led, _ = _ledger(w, tmp_path, graphs=["onto"])
    res = _commit(w, lambda c: c.create_node(C1, [CONTRACTOR]))  # not an Employee under onto
    assert res.validation.conforms
    assert (C1, CONTRACTOR, "") in _rows(w)["labels"]
    before = _snapshot(w)
    with pytest.raises(ShapeViolationError) as e:
        _commit(w, lambda c: c.create_node(T1, [TECH]))
    assert [(v.focus, v.path) for v in e.value.report.violations] == [(T1, "urn:ivg:prop/badge")]
    assert _snapshot(w) == before


def test_g2_by_default_the_gate_reads_every_graph_as_in_4_8_0(w, tmp_path):
    _ledger(w, tmp_path)
    before = _snapshot(w)
    with pytest.raises(ShapeViolationError) as e:
        _commit(w, lambda c: c.create_node(C1, [CONTRACTOR]))
    assert [v.focus for v in e.value.report.violations] == [C1]
    assert _snapshot(w) == before


def test_g3_sh_class_in_the_gate_accepts_a_subclass_only_from_the_named_graphs(w, tmp_path):
    def build(c):
        c.create_node(BOSS, [CONTRACTOR])
        c.create_node(X)
        c.create_relationship(X, EX + "manager", BOSS)

    led, _ = _ledger(w, tmp_path, MANAGER_IS_EMPLOYEE, graphs=["onto"], name="m")
    before = _snapshot(w)
    with pytest.raises(ShapeViolationError) as e:
        _commit(w, build)
    assert [(v.focus, v.value) for v in e.value.report.violations] == [(X, BOSS)]
    assert _snapshot(w) == before
    led.register_shape("m", MANAGER_IS_EMPLOYEE)  # every graph: a Contractor is an Employee
    assert led.shapes().get("m").hierarchy_graphs is None
    assert not [r for r in _rows(w)["props"] if r[0] == "ivg:shape:m" and r[1] == "hierarchy_graphs"]
    res = _commit(w, build)
    assert res.validation.conforms
    assert (X, EX + "manager", BOSS, "") in _rows(w)["edges"]


def test_g4_the_shape_set_digest_records_the_hierarchy_graphs(w, tmp_path):
    led, reg = _ledger(w, tmp_path, graphs=["onto"])
    assert reg.shape_set_digest == _digest("emp", EMPLOYEE_BADGE, ["onto"]) != _digest("emp", EMPLOYEE_BADGE)
    assert led.shapes().get("emp").hierarchy_graphs == ("onto",)
    assert led.shapes().digest == reg.shape_set_digest
    res = _commit(w, lambda c: c.create_node(C1, [CONTRACTOR]))
    assert led.validated_against(res.revision.revision_id) == _digest("emp", EMPLOYEE_BADGE, ["onto"])
    # naming both graphs is a new registration with a new digest, and the Contractor is now an Employee
    again = led.register_shape("emp", EMPLOYEE_BADGE, hierarchy_graphs=["other", "onto"])
    assert again.changed and again.shape_set_digest == _digest("emp", EMPLOYEE_BADGE, ["onto", "other"])
    assert led.shapes(at=reg.revision.revision_id).get("emp").hierarchy_graphs == ("onto",)
    with pytest.raises(ShapeViolationError) as e:
        _commit(w, lambda c: c.create_node(f"{P}c2", [CONTRACTOR]))
    assert [v.focus for v in e.value.report.violations] == [f"{P}c2"]


def test_g5_the_gates_limit_counts_only_the_named_graphs(w, tmp_path):
    led, _ = _ledger(w, tmp_path, graphs=["onto"])
    led.shape_hierarchy_limit = 3  # onto holds 3, every graph 4
    res = _commit(w, lambda c: c.create_node(T1, [TECH], {"badge": "B1"}))
    assert res.validation.conforms
    led.register_shape("emp", EMPLOYEE_BADGE)
    before = _snapshot(w)
    with pytest.raises(CouldNotValidateError) as e:
        _commit(w, lambda c: c.create_node(f"{P}t2", [TECH], {"badge": "B2"}))
    assert e.value.reason == "hierarchy_too_large"
    assert _snapshot(w) == before
