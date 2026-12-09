"""Spec 266 T061/T066, unit: the arguments ``retype_legacy_booleans`` and ``prune_type_markers`` refuse, and the reply
``prune_type_markers`` builds from ``Graph.KG.TypedAdmin.Check`` (contracts/python-api.md). What they change in IRIS is
the e2e files' (test_266_us5_retype_e2e, test_266_us5_status_verify_e2e).
"""

from __future__ import annotations

import json

import pytest

from iris_vector_graph._engine.typed_admin import TypedAdminMixin


class _Native:
    def __init__(self):
        self.calls = []

    def classMethodValue(self, cls, method, *args):
        self.calls.append((cls, method, args))
        return json.dumps({"marker_contradicts_value": 3, "marker_without_row": 1})


class _Engine(TypedAdminMixin):
    def __init__(self):
        self.native = _Native()
        self.conn = object()

    def _iris_obj(self):
        return self.native


@pytest.mark.parametrize("properties", [[], "flag", [""], [1]])
def test_retype_refuses_properties_that_are_no_key_list(properties):
    with pytest.raises(ValueError, match="properties"):
        _Engine().retype_legacy_booleans(properties)


def test_retype_refuses_a_graph_name_ivg_cannot_hold():
    with pytest.raises(ValueError):
        _Engine().retype_legacy_booleans(["flag"], graph="a\x01b")


def test_prune_dry_run_asks_check_without_repair():
    e = _Engine()
    assert e.prune_type_markers("g") == {
        "would_prune": {"marker_contradicts_value": 3, "marker_without_row": 1}, "graph": "g"}
    assert e.native.calls == [("Graph.KG.TypedAdmin", "Check", ("g", 0))]


def test_prune_write_asks_check_with_repair_for_the_default_graph():
    e = _Engine()
    assert e.prune_type_markers(dry_run=False) == {
        "pruned": {"marker_contradicts_value": 3, "marker_without_row": 1}, "graph": None}
    assert e.native.calls == [("Graph.KG.TypedAdmin", "Check", ("", 1))]


def test_both_docstrings_say_the_call_writes():
    for fn in (TypedAdminMixin.retype_legacy_booleans, TypedAdminMixin.prune_type_markers):
        assert "dry_run=False" in fn.__doc__ and "writes" in fn.__doc__
