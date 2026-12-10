"""Spec 266 (census open item 6): the typed text a Cypher SET from an expression computes, and how it is stored.

A SET value known only when the statement runs is worked out as marked text that says its kind (the encoding
``prop_values.decode_typed_text`` reads: "\\x01N" an integer, "\\x01D" a float, "\\x01S" a string, "\\x01J" JSON for a
boolean, list or map; text with no mark is a node's stored bytes, read as 4.8.0 reads them). These are the Python twins
of the SQL functions that do it (Graph.KG.Cypher.TypedSet): the answers here are openCypher's (Neo4j 5) and the stored
forms are typed_kinds' (node_stored, node_marker, rel_stored, rel_marker), never what IVG answered.
"""

from __future__ import annotations

import json
import math

import pytest

from iris_vector_graph import typed_kinds as tk
from iris_vector_graph import typed_set as ts

INF, NAN = math.inf, math.nan


def same(got, want) -> bool:
    if isinstance(want, float):
        return type(got) is float and (got == want or (math.isnan(got) and math.isnan(want))) and (
            math.copysign(1.0, got) == math.copysign(1.0, want))
    if isinstance(want, list):
        return isinstance(got, list) and len(got) == len(want) and all(same(g, w) for g, w in zip(got, want))
    if isinstance(want, dict):
        return isinstance(got, dict) and got.keys() == want.keys() and all(same(got[k], want[k]) for k in want)
    return type(got) is type(want) and got == want


VALUES = [7, -3, 0, 2**40, 1.0, -0.0, 0.95, 1e20, 1e-07, INF, -INF, NAN, True, False, "", "7", "0.95", "true", "false",
          "[1, 2]", '{"a": 1}', "\x00", "\x01x", "NAN", "inf", "plain", [1, 2], [], ["a", True, 1.5], {"a": 1}, {}]


# --------------------------------------------------------------------------------------------- typed text round trip


@pytest.mark.parametrize("value", VALUES, ids=repr)
def test_typed_text_decodes_to_the_value_and_its_kind(value):
    kind, got = ts.decode(ts.typed_text(value))
    assert kind == tk._kind_of(value) and same(got, value)


def test_null_is_sql_null():
    assert ts.typed_text(None) is None and ts.decode(None) == ("null", None)


def test_a_list_holding_nan_is_refused():
    with pytest.raises(ValueError, match="NaN"):
        ts.typed_text([1.0, NAN])


@pytest.mark.parametrize("stored, kind, value", [
    ("true", "boolean", True), ("false", "boolean", False), ("[1, 2]", "list", [1, 2]), ('{"a": 1}', "map", {"a": 1}),
    ("plain", "string", "plain"), ("\x00", "string", ""), (7, "integer", 7), (0.5, "float", 0.5),
])
def test_text_with_no_mark_is_a_node_value_read_as_4_8_0_reads_it(stored, kind, value):
    """CY_TYPED_ID answers a node's unmarked bytes as they are; their reading is 4.8.0's (FR-017)."""
    assert ts.decode(stored) == (kind, value)


# --------------------------------------------------------------------------------------------- a value of a known kind


@pytest.mark.parametrize("v, kind, want", [
    ("true", "string", "true"), ("7", "string", "7"), (7, "string", "7"), ("", "string", ""),
    (1, "boolean", True), (0, "boolean", False), ("true", "boolean", True), ("false", "boolean", False),
    (7, "integer", 7), ("7", "integer", 7), (2.5, "float", 2.5), ("2.5", "float", 2.5), (3, "float", 3.0),
    (7, "number", 7), (2.5, "number", 2.5), ("8", "number", 8), ("2.0", "number", 2.0),
    ("[1, 2]", "list", [1, 2]), ('{"a": 1}', "map", {"a": 1}),
])
def test_tmark_gives_the_value_the_kind_the_expression_has(v, kind, want):
    assert same(ts.decode(ts.tmark(v, kind))[1], want)


@pytest.mark.parametrize("v, want", [(7, ("integer", 7)), (2.5, ("float", 2.5)), ("true", ("boolean", True)),
                                     ("x", ("string", "x"))])
def test_tmark_with_no_kind_reads_the_bytes_as_a_node_value(v, want):
    assert ts.decode(ts.tmark(v, "")) == want


def test_tmark_of_null_is_null():
    assert ts.tmark(None, "string") is None


# --------------------------------------------------------------------------------------------- openCypher arithmetic


T = ts.typed_text


@pytest.mark.parametrize("a, op, b, want", [
    (7, "+", 1, 8), (7, "+", 1.0, 8.0), (1.0, "+", 1, 2.0), (7, "-", 10, -3), (7, "*", 3, 21), (7, "*", 1.0, 7.0),
    (7, "/", 2, 3), (-7, "/", 2, -3), (7.0, "/", 2, 3.5), (1.0, "/", 0.0, INF), (-1.0, "/", 0, -INF),
    (7, "%", 3, 1), (-7, "%", 3, -1), (7.5, "%", 2, 1.5), (2, "^", 3, 8.0),
    ("7", "+", "x", "7x"), ("7", "+", "", "7"), ("a", "+", 1, "a1"), (1, "+", "a", "1a"), ("a", "+", 1.5, "a1.5"),
    ([1], "+", [2], [1, 2]), ([1], "+", 2, [1, 2]), (0, "+", [1], [0, 1]), ([1], "+", "a", [1, "a"]),
    (None, "+", 1, None), (1, "*", None, None),
])
def test_tarith_is_opencypher_arithmetic(a, op, b, want):
    got = ts.tarith(T(a), op, T(b))
    assert (got is None) if want is None else same(ts.decode(got)[1], want)


@pytest.mark.parametrize("a, want", [(7, -7), (1.5, -1.5), (0.0, -0.0), (None, None)])
def test_unary_minus(a, want):
    got = ts.tarith(T(a), "neg", None)
    assert (got is None) if want is None else same(ts.decode(got)[1], want)


@pytest.mark.parametrize("a, op, b", [(True, "+", 1), ("a", "-", 1), ([1], "*", 2), ({"a": 1}, "+", 1)])
def test_tarith_refuses_what_opencypher_refuses(a, op, b):
    with pytest.raises(TypeError):
        ts.tarith(T(a), op, T(b))


@pytest.mark.parametrize("op", ["/", "%"])
def test_integer_division_by_zero_is_an_error(op):
    with pytest.raises(ZeroDivisionError):
        ts.tarith(T(7), op, T(0))


def test_a_node_value_with_no_mark_takes_part_as_4_8_0_reads_it():
    """`SET n.p = n.q + 1` over a 4.8.0 row whose q holds the IRIS integer 7."""
    assert ts.decode(ts.tarith(7, "+", T(1))) == ("integer", 8)


# --------------------------------------------------------------------------------------------- a list from row values


def test_tlist_builds_a_list_of_each_elements_kind():
    acc = ts.typed_text([])
    for e in (T(1), T("1"), T(True), None, T(1.5)):
        acc = ts.tlist(acc, e)
    assert same(ts.decode(acc)[1], [1, "1", True, None, 1.5])


def test_tlist_refuses_nan():
    with pytest.raises(ValueError, match="NaN"):
        ts.tlist(ts.typed_text([]), T(NAN))


# --------------------------------------------------------------------------------------------- the stored forms


@pytest.mark.parametrize("value", VALUES, ids=repr)
def test_a_node_stores_the_bytes_and_marker_typed_kinds_gives(value):
    if isinstance(value, list) and any(isinstance(x, float) and math.isnan(x) for x in value):
        pytest.skip("refused")
    kind = tk._kind_of(value)
    t = ts.typed_text(value)
    stored, letter = ts.pval(t), ts.pletter(t)
    want = tk.node_stored(kind, value)
    assert same(stored, want) if isinstance(want, float) else stored == want
    assert letter == (tk.node_marker(kind, value) or "")


@pytest.mark.parametrize("stored", ["true", "[1, 2]", "plain", 7, 0.5])
def test_a_node_value_with_no_mark_is_stored_as_it_is_with_no_marker(stored):
    """SET n.p = n.q over a 4.8.0 row copies its bytes: p reads as q read."""
    assert ts.pval(stored) == stored and ts.pletter(stored) == ""


def test_null_stores_nothing():
    assert ts.pval(None) is None and ts.pletter(None) == ""


@pytest.mark.parametrize("value", VALUES, ids=repr)
def test_a_relationship_stores_the_leaf_and_letter_typed_kinds_gives(value):
    kind = tk._kind_of(value)
    t = ts.typed_text(value)
    got = json.loads(ts.qset('{"a":1,"p":"old","z":2}', "p", t))
    assert list(got) == ["a", "p", "z"], "the leaf keeps its place"
    assert json.dumps(got["p"]) == json.dumps(json.loads(tk.rel_stored(kind, value)))
    assert json.loads(ts.qwrites("p", t)) == {"p": tk.rel_marker(kind, value) or ""}


def test_qset_appends_a_new_leaf_and_starts_from_no_qualifiers():
    assert json.loads(ts.qset('{"a":1}', "p", T(2))) == {"a": 1, "p": 2}
    assert json.loads(ts.qset(None, "p", T(2.0))) == {"p": 2.0}
    assert ts.qset("", "p", T("x")) == '{"p":"x"}'


def test_qset_of_null_removes_the_leaf_and_its_letter():
    assert json.loads(ts.qset('{"a":1,"p":2}', "p", None)) == {"a": 1}
    assert json.loads(ts.qwrites("p", None)) == {"p": ""}


def test_a_relationship_float_keeps_its_point():
    assert ts.qset(None, "p", T(2.0)) == '{"p":2.0}'
