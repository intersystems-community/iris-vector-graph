"""Spec 266 T062/T067: the NDJSON value wrapper ``{"$ivg_type": kind, "value": ...}`` (contracts/python-api.md,
"Exports and snapshots"), as ``iris_vector_graph.typed_export`` writes and reads it.

Expected answers come from the contract and data-model.md, written here by hand:

* a value with a marker (its kind differs from what 4.8.0 reads from its bytes) is wrapped with the marker's kind;
* a value with no marker is written as it is, so an export of 4.8.0-era data is 4.8.0's bytes;
* a map whose keys are exactly ``$ivg_type`` and ``value`` is always wrapped, as a map;
* NaN and the infinities in a wrapper are the strings ``"NaN"``, ``"Infinity"``, ``"-Infinity"`` (JSON has none);
* on import a wrapper gives its kind's value; a plain node value is itself; a plain relationship string is read as
  4.8.0 reads an unmarked leaf (``typed_kinds.rel_reading_480``: ``"1"`` is the integer 1), so a 4.8.0 file reads as it
  did; a map that only looks like a wrapper (an unknown kind, or other keys) is a map.
"""

from __future__ import annotations

import json
import math

import pytest

from iris_vector_graph import typed_export as tx


@pytest.mark.parametrize("value, letter, want", [
    ("true", "S", {"$ivg_type": "string", "value": "true"}),
    ("[1, 2]", "S", {"$ivg_type": "string", "value": "[1, 2]"}),
    (0.5, "F", {"$ivg_type": "float", "value": 0.5}),
    (float("nan"), "F", {"$ivg_type": "float", "value": "NaN"}),
    (float("inf"), "F", {"$ivg_type": "float", "value": "Infinity"}),
    (float("-inf"), "F", {"$ivg_type": "float", "value": "-Infinity"}),
    ("x", None, "x"),
    (1, None, 1),
    ([1, 2], None, [1, 2]),
    ({"a": 1}, None, {"a": 1}),
    ({"$ivg_type": "integer", "value": "7"}, None,
     {"$ivg_type": "map", "value": {"$ivg_type": "integer", "value": "7"}}),
])
def test_export_wraps_a_marked_value_and_a_lookalike_map(value, letter, want):
    got = tx.export_value(value, letter)
    assert json.dumps(got, sort_keys=True) == json.dumps(want, sort_keys=True)


def test_an_unmarked_value_is_the_same_object():
    v = {"a": [1, 2]}
    assert tx.export_value(v, None) is v


@pytest.mark.parametrize("wire, want", [
    ({"$ivg_type": "string", "value": "true"}, "true"),
    ({"$ivg_type": "float", "value": 0.5}, 0.5),
    ({"$ivg_type": "float", "value": 1}, 1.0),
    ({"$ivg_type": "integer", "value": 2}, 2),
    ({"$ivg_type": "boolean", "value": True}, True),
    ({"$ivg_type": "list", "value": [1]}, [1]),
    ({"$ivg_type": "map", "value": {"$ivg_type": "integer", "value": "7"}}, {"$ivg_type": "integer", "value": "7"}),
    ("true", "true"),
    ("1", "1"),
    (1.0, 1.0),
    ({"$ivg_type": "nope", "value": 1}, {"$ivg_type": "nope", "value": 1}),
    ({"$ivg_type": "string", "value": "x", "other": 1}, {"$ivg_type": "string", "value": "x", "other": 1}),
])
def test_import_of_a_node_value(wire, want):
    got = tx.import_node_value(wire)
    assert (type(got), got) == (type(want), want)


@pytest.mark.parametrize("text, want", [("NaN", math.nan), ("Infinity", math.inf), ("-Infinity", -math.inf)])
def test_import_of_a_wrapped_nonfinite_float(text, want):
    got = tx.import_node_value({"$ivg_type": "float", "value": text})
    assert isinstance(got, float)
    assert (math.isnan(got) and math.isnan(want)) or got == want


@pytest.mark.parametrize("wire, want", [
    ("1", 1),
    ("0.95", 0.95),
    ("true", True),
    ("[1, 2]", [1, 2]),
    ("abc", "abc"),
    ("NAN", "NAN"),
    (1, 1),
    (0.5, 0.5),
    ({"$ivg_type": "string", "value": "1"}, "1"),
    ({"$ivg_type": "float", "value": "NaN"}, math.nan),
])
def test_import_of_a_relationship_leaf_reads_a_plain_string_as_4_8_0_did(wire, want):
    got = tx.import_rel_value(wire)
    if isinstance(want, float) and math.isnan(want):
        assert isinstance(got, float) and math.isnan(got)
    else:
        assert (type(got), got) == (type(want), want)


def test_a_round_trip_keeps_every_kind():
    for value, letter in (("true", "S"), ("0.95", "S"), (float("inf"), "F"), (2, None), ([1], None), ({}, None),
                          ({"$ivg_type": "map", "value": 1}, None)):
        wire = json.loads(json.dumps(tx.export_value(value, letter)))
        got = tx.import_node_value(wire)
        assert (type(got), got) == (type(value), value), value


# --------------------------------------------------------------------------- census item 19: a list or map holding
# NaN or an infinity. data-model.md: JSON has no NaN, so such a list or map is wrapped with its kind and its value is
# its JSON text as a string, as Python's json writes it ("[1.0, NaN]"); import reads that text back.


def _strict(line: str):
    def refuse(c):
        raise ValueError(f"not JSON: {c}")

    return json.loads(line, parse_constant=refuse)


def _same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return (math.isnan(a) and math.isnan(b)) or (a == b and math.copysign(1, a) == math.copysign(1, b))
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


NONFINITE_COLLECTIONS = [
    ([1.0, math.nan], "L", {"$ivg_type": "list", "value": "[1.0, NaN]"}),
    ([math.inf, -math.inf], "L", {"$ivg_type": "list", "value": "[Infinity, -Infinity]"}),
    ({"a": math.nan}, "M", {"$ivg_type": "map", "value": '{"a": NaN}'}),
    ([[1, math.inf]], "L", {"$ivg_type": "list", "value": "[[1, Infinity]]"}),
    ({"a": [math.nan]}, "M", {"$ivg_type": "map", "value": '{"a": [NaN]}'}),
    ([1.0, math.nan], None, {"$ivg_type": "list", "value": "[1.0, NaN]"}),  # wrapped whatever the marker says
]


@pytest.mark.parametrize("value, letter, want", NONFINITE_COLLECTIONS)
def test_a_list_or_map_holding_a_nonfinite_number_exports_its_json_text(value, letter, want):
    assert tx.export_value(value, letter) == want


@pytest.mark.parametrize("value, letter", [
    (math.nan, "F"), (math.inf, "F"), (-math.inf, "F"), (math.nan, None), (0.5, None), ("true", "S"), (1, None),
    ([1, 2], None), ({"a": 1}, None), ([1.0, math.nan], "L"), ({"a": [math.inf]}, "M"), ([[-math.inf]], None),
])
def test_every_exported_value_is_strict_json(value, letter):
    _strict(json.dumps({"p": tx.export_value(value, letter)}))


@pytest.mark.parametrize("value, letter, _", NONFINITE_COLLECTIONS)
@pytest.mark.parametrize("read", [tx.import_node_value, tx.import_rel_value], ids=["node", "rel"])
def test_import_of_the_export_is_the_value(value, letter, _, read):
    got = read(_strict(json.dumps(tx.export_value(value, letter))))
    assert _same(got, value), (got, value)


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_an_unmarked_nonfinite_float_is_wrapped_as_a_float(value):
    got = tx.import_rel_value(_strict(json.dumps(tx.export_value(value, None))))
    assert _same(got, value)


@pytest.mark.parametrize("wire", [
    {"$ivg_type": "list", "value": "[1.0, NaN"},
    {"$ivg_type": "list", "value": '{"a": 1}'},
    {"$ivg_type": "map", "value": "[1]"},
])
def test_a_wrapped_text_that_is_not_its_kind_is_refused(wire):
    with pytest.raises(ValueError):
        tx.import_node_value(wire)
