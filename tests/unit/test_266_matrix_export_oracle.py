"""Spec 266 SC-001: the export_ndjson cells' oracle.

``export_graph_ndjson`` writes a value whose stored form carries a type marker as ``{"$ivg_type": kind, "value":
json}`` and every other value as 4.8.0's bytes (contracts/python-api.md, "Exports and snapshots"). Which values carry
a marker is data-model.md's marker table, restated here case by case, so the oracle is the rule and never
``typed_export``'s output.
"""

from __future__ import annotations

import math

import pytest

from tests.e2e import typed266_matrix as mx
from tests.fixtures.typed_values import CASE_BY_ID, ORACLE, TypeMismatch

#: data-model.md's marker table, per store: the T002 cases whose stored form carries a marker.
NODE_MARKED = {"str_true", "str_false", "str_list", "str_map", "str_nul", "str_char1", "str_40_list",
               "float_nan", "float_inf", "float_ninf", "list_nan"}
EDGE_MARKED = {"str_true", "str_false", "str_list", "str_map", "str_nul", "str_char1", "str_40_list",
               "str_0_95", "str_1", "float_nan", "float_inf", "float_ninf"}
WIRE = {"float_nan": "NaN", "float_inf": "Infinity", "float_ninf": "-Infinity"}


def _reader(store):
    return next(r for r in mx.READERS[store] if r.id == "export_ndjson")


def _judge(store, case, answer):
    mx.judge(answer, ORACLE[case], _reader(store), f"{store} {case}")


@pytest.mark.parametrize("store,marked", [("node", NODE_MARKED), ("edge", EDGE_MARKED)])
def test_the_marked_cases_are_data_models_table(store, marked):
    assert {c for c in CASE_BY_ID if mx.export_marked(store, CASE_BY_ID[c].value)} == marked


@pytest.mark.parametrize("store,case", [(s, c) for s, m in (("node", NODE_MARKED), ("edge", EDGE_MARKED))
                                        for c in sorted(m)])
def test_a_marked_value_exports_as_the_wrapper_of_its_kind(store, case):
    o = ORACLE[case]
    _judge(store, case, {"$ivg_type": o.kind, "value": WIRE.get(case, o.value)})
    with pytest.raises(TypeMismatch):
        _judge(store, case, o.value)  # 4.8.0's bytes lose the kind


@pytest.mark.parametrize("store,case", [("node", "str_1"), ("node", "str_0_95"), ("node", "int_1"),
                                        ("node", "float_1_0"), ("edge", "str_dot95"), ("edge", "list_12"),
                                        ("edge", "bool_true"), ("edge", "str_40")])
def test_an_unmarked_value_exports_as_4_8_0s_bytes(store, case):
    o = ORACLE[case]
    _judge(store, case, o.value)
    with pytest.raises(TypeMismatch):
        _judge(store, case, {"$ivg_type": o.kind, "value": o.value})


def test_a_wrapper_of_another_kind_or_value_fails():
    with pytest.raises(TypeMismatch):
        _judge("node", "str_true", {"$ivg_type": "boolean", "value": True})
    with pytest.raises(TypeMismatch):
        _judge("edge", "str_1", {"$ivg_type": "string", "value": "2"})
    with pytest.raises(TypeMismatch):
        _judge("node", "float_inf", {"$ivg_type": "float", "value": "-Infinity"})


def test_a_node_list_holding_nan_exports_its_list_in_the_wrapper():
    _judge("node", "list_nan", {"$ivg_type": "list", "value": [1.0, math.nan]})
    with pytest.raises(TypeMismatch):
        _judge("node", "list_nan", {"$ivg_type": "list", "value": [1.0, 2.0]})


def test_an_unmarked_map_answered_as_a_wrapper_fails():
    with pytest.raises(TypeMismatch):
        _judge("node", "map_a1", {"$ivg_type": "map", "value": {"a": 1}})
