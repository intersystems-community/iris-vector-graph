"""Spec 266 T060/T064, unit: ``status().typed_storage`` (FR-015) from the probe's answers, and its report line.

The probe asks ``Graph.KG.TypedStore`` (``On``, ``Deployed``) and ``Graph.KG.TypedAdmin.Counts``; the fake below
answers what each would, so the test pins how the answers become the contract's dict
(``{"on", "classes_typed", "markers": {graph: n}}``) and what the report says.
"""

from __future__ import annotations

import json

from iris_vector_graph.status import STATUS_PARTS, EngineStatus


class _Native:
    def __init__(self, on, deployed, counts, fail=None):
        self.answers = {("Graph.KG.TypedStore", "On"): on, ("Graph.KG.TypedStore", "Deployed"): deployed,
                        ("Graph.KG.TypedAdmin", "Counts"): json.dumps(counts)}
        self.fail = fail

    def classMethodValue(self, cls, method, *args):
        if self.fail and (cls, method) == self.fail:
            raise RuntimeError("<CLASS DOES NOT EXIST> Graph.KG.TypedAdmin")
        return self.answers[(cls, method)]


def _probe(native):
    from iris_vector_graph._engine.admin import typed_storage_status

    errors, unknown = [], []
    return typed_storage_status(native, errors, unknown), errors, unknown


def test_an_upgraded_namespace_reports_on_typed_classes_and_counts():
    got, errors, unknown = _probe(_Native(1, 1, {"": 12, "trips": 3}))
    assert got == {"on": True, "classes_typed": True, "markers": {"": 12, "trips": 3}}
    assert errors == [] and unknown == []


def test_a_namespace_under_other_classes_reports_them():
    got, _, _ = _probe(_Native(1, 0, {}))
    assert got == {"on": True, "classes_typed": False, "markers": {}}


def test_a_namespace_never_upgraded_reports_off():
    got, _, _ = _probe(_Native(0, 0, {}))
    assert got == {"on": False, "classes_typed": False, "markers": {}}


def test_a_failed_probe_is_an_error_and_unknown_not_off():
    got, errors, unknown = _probe(_Native(1, 1, {}, fail=("Graph.KG.TypedAdmin", "Counts")))
    assert got is None
    assert unknown == ["typed_storage"] and len(errors) == 1 and "TypedAdmin" in errors[0]


def test_typed_storage_is_a_status_part():
    assert "typed_storage" in STATUS_PARTS


def test_the_report_says_whether_typed_storage_is_on():
    on = EngineStatus(typed_storage={"on": True, "classes_typed": True, "markers": {"": 2, "g": 1}}).report()
    assert "Typed storage:   on · 3 markers" in on
    other = EngineStatus(typed_storage={"on": True, "classes_typed": False, "markers": {}}).report()
    assert "initialize_schema()" in other.split("Typed storage:")[1].splitlines()[0]
    off = EngineStatus(typed_storage={"on": False, "classes_typed": False, "markers": {}}).report()
    assert "Typed storage:   off" in off
    unknown = EngineStatus(typed_storage=None, unknown=["typed_storage"]).report()
    assert "Typed storage:   unknown" in unknown


def test_a_namespace_without_the_typed_classes_reports_off():
    """4.8.0's classes and none of 4.9.0's (a namespace 4.9.0 has not set up): typed storage cannot be on."""
    got, errors, unknown = _probe(_Native(1, 1, {}, fail=("Graph.KG.TypedStore", "On")))
    assert got == {"on": False, "classes_typed": False, "markers": {}}
    assert errors == [] and unknown == []
