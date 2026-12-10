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
               "str_0_95", "str_1", "str_259_digits", "float_nan", "float_inf", "float_ninf"}
WIRE = {"float_nan": "NaN", "float_inf": "Infinity", "float_ninf": "-Infinity", "list_nan": "[1.0, NaN]"}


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


def test_a_node_list_holding_nan_exports_its_json_text_in_the_wrapper():
    # data-model.md: JSON has no NaN, so the wrapper's value is the list's JSON text as Python's json writes it
    _judge("node", "list_nan", {"$ivg_type": "list", "value": "[1.0, NaN]"})
    for wrong in ([1.0, math.nan], "[1.0, 2.0]", "[1.0, NaN"):
        with pytest.raises(TypeMismatch):
            _judge("node", "list_nan", {"$ivg_type": "list", "value": wrong})


def test_an_unmarked_map_answered_as_a_wrapper_fails():
    with pytest.raises(TypeMismatch):
        _judge("node", "map_a1", {"$ivg_type": "map", "value": {"a": 1}})


# --------------------------------------------------------------------------- E23n: a plain string in a "kind"-line file

#: research.md R4, live check 4 (measured on v4.8.0): how 4.8.0 reads a relationship leaf that is a JSON string. A
#: "kind"-line file (export_graph_ndjson's format, which has no header) reads a plain qualifier string the same way;
#: only the $ivg_type wrapper a 4.9.0 export writes keeps a string a string.
R4_STRINGS = {
    "str_0_95": ("float", 0.95), "str_1": ("integer", 1), "str_true": ("boolean", True),
    "str_false": ("boolean", False), "str_list": ("list", [1, 2]), "str_map": ("map", {"a": 1}),
    "str_nul": ("string", ""), "str_empty": ("string", ""),
    # an edge's text that spells a number is marked, and R4 reads it as that number (tests/fixtures/typed_values)
    "str_259_digits": ("integer", int("1" * 259)),
}


@pytest.mark.parametrize("case", sorted(c for c in CASE_BY_ID if c.startswith("str_")))
def test_a_kind_line_import_expects_4_8_0s_reading_of_a_plain_string(case):
    got = mx.oracle_for(mx.WRITER_BY_ID["E23n"], case)
    if case == "str_40_list":
        assert (got.kind, got.value) == ("list", __import__("json").loads(CASE_BY_ID[case].value))
    elif case in R4_STRINGS:
        assert (got.kind, got.value) == R4_STRINGS[case]
    else:  # ".95", "inf", "P1D", "True", 40 characters, $Char(1): R4 reads them as strings
        assert (got.kind, got.value) == ("string", CASE_BY_ID[case].value)
    assert got.present


@pytest.mark.parametrize("case", ["int_1", "float_1_0", "bool_true", "list_12", "map_a1", "null", "float_nan"])
def test_a_kind_line_import_of_a_json_value_expects_openCypher(case):
    assert mx.oracle_for(mx.WRITER_BY_ID["E23n"], case) == ORACLE[case]


@pytest.mark.parametrize("writer", ["E1", "E23x", "N10"])
def test_other_writers_expect_openCypher(writer):
    assert all(mx.oracle_for(mx.WRITER_BY_ID[writer], c) == ORACLE[c] for c in CASE_BY_ID)


def test_a_kind_line_import_reads_1_as_the_integer_and_exports_it_bare():
    o = mx.oracle_for(mx.WRITER_BY_ID["E23n"], "str_1")
    mx.judge(1, o, _reader("edge"), "E23n str_1")
    with pytest.raises(TypeMismatch):
        mx.judge("1", o, _reader("edge"), "E23n str_1")
