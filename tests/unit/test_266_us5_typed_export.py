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
