"""Spec 266 T005: the marker rule and the read guard (data-model.md "Markers", "The read guard").

A value gets a marker only when 4.8.0's reading of its stored bytes answers another kind or value than was written.
The read guard is the cheap SQL test the translator puts in front of the marker lookup; it is generated from the same
table (`iris_vector_graph.typed_kinds`), so it is true for every stored text that can carry a marker. The tests here
hold the Python twin of each guard to that, case by case; tests/integration/test_266_typed_udfs.py holds the SQL text
of each guard to its Python twin on IRIS.
"""

from __future__ import annotations

import json
import math

import pytest

from iris_vector_graph import typed_kinds as tk

# (name, value, kind): every kind of the spec's Edge Cases (tasks.md T002). Ids follow tests/fixtures/typed_values.py
# (266-p2-tests, aecc3014); once both branches are merged this list can be `[(c.id, c.value, ORACLE[c.id].kind) for c
# in CASES]` plus the extra cases here (str_INF, str_NAN, str_1e20, str_bracket_text, ...). The relationship-only floats (NaN and the
# infinities) are not node values: a node keeps no NaN (prop_values.prop_value stores its text).
VALUES = [
    ("str_true", "true", "string"),
    ("str_false", "false", "string"),
    ("str_list", "[1, 2]", "string"),
    ("str_map", '{"a": 1}', "string"),
    ("str_nul", "\x00", "string"),
    ("str_empty", "", "string"),
    ("str_0_95", "0.95", "string"),
    ("str_dot95", ".95", "string"),
    ("str_inf", "inf", "string"),
    ("str_1e20", "1e20", "string"),
    ("str_INF", "INF", "string"),
    ("str_NAN", "NAN", "string"),
    ("str_p1d", "P1D", "string"),
    ("str_1", "1", "string"),
    ("str_0", "0", "string"),
    ("str_True", "True", "string"),
    ("str_False", "False", "string"),
    ("str_char1", "\x01x", "string"),
    ("str_40", "x" * 40, "string"),
    ("str_plain", "Alice", "string"),
    ("str_t_word", "tree", "string"),
    ("str_bracket_text", "[abc]", "string"),
    ("float_1_0", 1.0, "float"),
    ("float_1e20", 1e20, "float"),
    ("float_neg0", -0.0, "float"),
    ("float_1e_07", 1e-07, "float"),
    ("float_0_95", 0.95, "float"),
    ("float_nan", math.nan, "float"),
    ("float_inf", math.inf, "float"),
    ("float_ninf", -math.inf, "float"),
    ("int_1", 1, "integer"),
    ("int_0", 0, "integer"),
    ("int_neg", -7, "integer"),
    ("list_empty", [], "list"),
    ("map_empty", {}, "map"),
    ("list_nested", [1, [2, "a"], {"b": None}], "list"),
    ("map_nested", {"a": [1, 2], "b": {"c": True}}, "map"),
    ("bool_true", True, "boolean"),
    ("bool_false", False, "boolean"),
    ("null", None, "null"),
]

NODE_VALUES = [v for v in VALUES if not (v[2] == "float" and not math.isfinite(v[1]))]

# data-model.md, "Strings that get the marker S": the expected answers, written out rather than derived.
NODE_MARKED = {"str_true", "str_false", "str_list", "str_map", "str_nul", "str_char1"}
REL_MARKED = NODE_MARKED | {"str_0_95", "str_1", "str_0"}
#: Relationship floats 4.8.0 reads as strings (stored "NAN", "INF", "-INF"): marker F.
REL_FLOAT_MARKED = {"float_nan", "float_inf", "float_ninf"}


def _same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        if math.isnan(a) and math.isnan(b):
            return True
        return a == b and math.copysign(1, a) == math.copysign(1, b)
    return type(a) is type(b) and a == b


@pytest.mark.parametrize("name,value,kind", NODE_VALUES, ids=[v[0] for v in NODE_VALUES])
def test_node_marker_rule(name, value, kind):
    marker = tk.node_marker(kind, value)
    assert marker == ("S" if name in NODE_MARKED else None)
    if marker is None:
        # unmarked: 4.8.0's reading of the stored bytes is the value written, kind and value
        stored = tk.node_stored(kind, value)
        got_kind, got_value = tk.node_reading_480(stored)
        assert got_kind == kind and _same(got_value, value)


@pytest.mark.parametrize("name,value,kind", VALUES, ids=[v[0] for v in VALUES])
def test_rel_marker_rule(name, value, kind):
    marker = tk.rel_marker(kind, value)
    assert marker == ("S" if name in REL_MARKED else "F" if name in REL_FLOAT_MARKED else None)
    if marker is None:
        leaf = tk.rel_stored(kind, value)
        got_kind, got_value = tk.rel_reading_480(leaf)
        assert got_kind == kind and _same(got_value, value)


@pytest.mark.parametrize("name,value,kind", NODE_VALUES, ids=[v[0] for v in NODE_VALUES])
def test_node_guard(name, value, kind):
    """True for every marked value; for the rest, true only when the bytes are those of a value that could be marked."""
    stored = tk.node_stored(kind, value)
    guard = tk.node_guard(stored)
    if name in NODE_MARKED:
        assert guard
    elif kind in ("integer", "float", "null"):
        assert not guard  # an IRIS number or no row: never a marker
    elif kind == "string":
        # the unmarked strings the guard lets through: '' (stored $Char(0), the bytes of the marked "\x00"), text
        # starting [ or { that is no JSON list or map, and text a ledger-applied float could be (marker F)
        assert guard == (name in ("str_empty", "str_bracket_text", "str_0_95", "str_inf", "str_1e20"))
    else:
        # a boolean, list or map has the bytes of the string spelling it: the guard must let it through, and the
        # lookup finds no marker
        assert guard


@pytest.mark.parametrize("name,value,kind", VALUES, ids=[v[0] for v in VALUES])
@pytest.mark.parametrize("spaced", [False, True], ids=["compact", "spaced"])
def test_rel_guard(name, value, kind, spaced):
    leaf = tk.rel_stored(kind, value)
    sep = (", ", ": ") if spaced else (",", ":")
    qualifiers = "{" + f'"other"{sep[1]}1{sep[0]}"k"{sep[1]}' + leaf + "}"
    guard = tk.rel_guard(qualifiers, "k")
    if name in REL_MARKED or name in REL_FLOAT_MARKED:
        assert guard
    if not leaf.startswith('"'):
        assert not guard  # a JSON number, boolean, list, map or null leaf says its kind: no marker
    else:
        assert guard  # every string leaf passes (the guard does not read inside the string)


def test_rel_guard_reads_the_named_leaf_only():
    assert not tk.rel_guard('{"k":1,"other":"true"}', "k")
    assert tk.rel_guard('{"k":"true","other":1}', "k")


def test_rel_guard_sql_none_for_a_key_it_cannot_spell():
    """A key JSON would escape has no cheap guard: the translator calls the typed function for every row."""
    assert tk.rel_guard_sql("e2.qualifiers", "a b") is None
    assert tk.rel_guard_sql("e2.qualifiers", 'q"') is None
    assert tk.rel_guard_sql("e2.qualifiers", "w_1") is not None


def _os_literal(text):
    return {"\x00": "$Char(0)", "\x01": "$Char(1)"}.get(text, f'"{text}"')


@pytest.mark.parametrize("name", ["CY_TYPED_ID", "CY_SORT_ID"])
def test_the_row_readers_guard_is_the_tables(name):
    """CY_TYPED_ID and CY_SORT_ID look the marker up only behind node_guard's test, spelled in their ObjectScript."""
    from iris_vector_graph.schema import GraphSchema

    ddl = [d for d in GraphSchema.get_procedures_sql_list("Graph_KG") if f"FUNCTION Graph_KG.{name}(" in d]
    assert len(ddl) == 1
    body = ddl[0][ddl[0].index("{"):]
    guard = body[body.index("If (v = "):body.index("^IVG.PropType(")]
    for text in tk.NODE_MARKED_TEXTS:
        assert f"(v = {_os_literal(text)})" in guard, text
    for prefix in tk.NODE_MARKED_PREFIXES:
        assert f"($Extract(v) = {_os_literal(prefix)})" in guard, prefix
    float_guard = tk.node_float_guard_os("v")
    assert float_guard in guard
    rest = guard.replace(float_guard, "")
    assert rest.count(" || ") == len(tk.NODE_MARKED_TEXTS) + len(tk.NODE_MARKED_PREFIXES)  # the last one joins F's
    assert body.count("^IVG.PropType(") == 1


def test_rel_guard_sql_names_the_leaf():
    sql = tk.rel_guard_sql("e2.qualifiers", "w")
    assert '\'"w":"\'' in sql and '\'"w": "\'' in sql


def test_kind_letters_one_each():
    assert sorted(tk.KIND_LETTERS) == sorted(["null", "boolean", "integer", "float", "string", "list", "map"])
    assert len(set(tk.KIND_LETTERS.values())) == 7
    assert tk.KIND_LETTERS["string"] == "S"


def test_rel_stored_float_keeps_its_point():
    assert tk.rel_stored("float", 1.0) == "1.0"
    assert tk.rel_stored("float", 1e20) == "1e+20"
    assert tk.rel_stored("float", math.nan) == '"NAN"'
    assert tk.rel_stored("float", -math.inf) == '"-INF"'
    assert json.loads(tk.rel_stored("string", "\x00")) == "\x00"


# data-model.md: a node float the ledger applies is its FloatText (Python's repr) with marker F.
LEDGER_FLOAT_TEXTS = ["0.5", "0.95", "-0.0", "1e+300", "1.5e-07", "100.0", "-2.5", "nan", "inf", "-inf"]


@pytest.mark.parametrize("text", LEDGER_FLOAT_TEXTS)
def test_node_guard_lets_the_text_of_a_ledger_applied_float_through(text):
    assert tk.node_guard(text)


@pytest.mark.parametrize("stored", [0.5, -0.5, 1.5, 1e300, 7, ".5", "-.5", "NAN", "Infinity", "abc", "1", "-7"])
def test_node_guard_keeps_numbers_and_other_text_out(stored):
    """An IRIS number says its kind, and text no FloatText spells cannot carry F: no lookup for either."""
    assert not tk.node_guard(stored)


#: The node readers that make the guard inside their ObjectScript, with the name of the value in each body.
_NODE_READERS = {"CY_TYPED_ID": "v", "CY_SORT_ID": "v", "CY_PROPS_MAP_T": "v"}


def _udf_body(name):
    import re

    from iris_vector_graph.schema import GraphSchema

    for ddl in GraphSchema.get_procedures_sql_list("Graph_KG"):
        if re.search(rf"CREATE OR REPLACE FUNCTION Graph_KG\.{name}\(", ddl):
            return ddl[ddl.index("{"):]
    raise AssertionError(name)


@pytest.mark.parametrize("name", sorted(_NODE_READERS))
def test_each_node_reader_makes_the_float_text_guard(name):
    assert tk.node_float_guard_os(_NODE_READERS[name]) in _udf_body(name)


def test_get_t_makes_the_float_text_guard():
    from pathlib import Path

    src = (Path(__file__).resolve().parents[2] / "iris_src/src/Graph/KG/Cypher/TypedProps.cls").read_text()
    body = src[src.index("ClassMethod GetT("):src.index("ClassMethod RowLayout(")]
    assert tk.node_float_guard_os("tVal") in body


def test_properties_answer_an_f_marked_value_as_a_json_number():
    body = _udf_body("CY_PROPS_MAP_T")
    assert 'ElseIf m = "F" { Set j = $Case(v, "nan": "NaN", "inf": "Infinity", "-inf": "-Infinity", : v) }' in body
