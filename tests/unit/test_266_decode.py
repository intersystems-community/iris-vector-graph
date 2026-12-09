"""Spec 266 T020: `prop_values.decode_typed_text` and the read decoders over the typed readers' marked text.

A typed reader (CY_TYPED_ID, CY_TYPED_T, Graph.KG.Cypher.TypedProps.TypedT) marks a value its marker types, with the
letters of prop_values.py clause 1: "S" for a string the marker says is a string (contracts/storage.md: "S" now also
marks such a string, whatever its text spells), "J" for a boolean, list or map (its JSON text), "N" an integer, "D" a
float, and an empty answer for null ("Z"). The expected values are what was written (typed_kinds' cases), never a
reader's output.
"""

from __future__ import annotations

import math

import pytest

from iris_vector_graph import typed_kinds
from iris_vector_graph.prop_values import TYPED_MARK, decode_typed_text, read_node_value, read_prop_value

#: marker letter -> the mark CY_TYPED_ID / TypedT put before the stored text (schema.py, TypedProps.cls)
MARK_OF_KIND = {"S": "S", "B": "J", "L": "J", "M": "J", "I": "N", "F": "D"}

#: strings whose stored text a node reader looks a marker up for (typed_kinds.node_guard); the writers mark those
#: 4.8.0 would read as another kind, and a reader given the mark "S" answers any of them as written
MARKED_STRINGS = ["true", "false", "[1, 2]", '{"a": 1}', "\x00", "\x01x", "[", "{not json", "[1, 2, 3]"]


def _marked(stored: str, letter: str) -> str:
    return TYPED_MARK + MARK_OF_KIND[letter] + stored


@pytest.mark.parametrize("text", MARKED_STRINGS)
def test_a_string_its_marker_says_is_a_string_reads_as_that_string_everywhere(text):
    stored = typed_kinds.node_stored("string", text)
    got = _marked(stored, "S")
    for decode in (decode_typed_text, read_prop_value, read_node_value):
        assert decode(got) == stored and isinstance(decode(got), str), decode.__name__


def test_the_empty_string_and_the_one_character_string_nul_are_told_apart():
    # '' is stored as $Char(0) with no marker; the string "\x00" has the same bytes and the marker "S"
    assert typed_kinds.node_stored("string", "") == "\x00" and typed_kinds.node_marker("string", "") is None
    assert typed_kinds.node_marker("string", "\x00") == "S"
    assert read_node_value(_marked("\x00", "S")) == "\x00"


@pytest.mark.parametrize("kind, value", [("boolean", True), ("boolean", False), ("list", [1, 2]), ("list", []),
                                         ("map", {"a": 1}), ("map", {}), ("list", ["a", [True, None]])])
def test_a_boolean_list_or_map_marked_j_reads_as_itself(kind, value):
    letter = typed_kinds.KIND_LETTERS[kind]
    stored = typed_kinds.node_stored(kind, value)
    for decode in (decode_typed_text, read_prop_value, read_node_value):
        assert decode(_marked(stored, letter)) == value, decode.__name__


@pytest.mark.parametrize("stored, want", [("5", 5), ("-12", -12), ("9223372036854775807", 2**63 - 1)])
def test_an_integer_marked_n_reads_as_an_int(stored, want):
    got = decode_typed_text(_marked(stored, "I"))
    assert got == want and type(got) is int


@pytest.mark.parametrize("stored, want", [("1", 1.0), ("0.95", 0.95), ("1E+20", 1e20), ("-0", -0.0)])
def test_a_float_marked_d_reads_as_a_float(stored, want):
    got = decode_typed_text(_marked(stored, "F"))
    assert got == want and type(got) is float


def test_nan_and_the_infinities_marked_d_read_as_floats():
    assert math.isnan(decode_typed_text(TYPED_MARK + "DNAN"))
    assert decode_typed_text(TYPED_MARK + "DINF") == math.inf
    assert decode_typed_text(TYPED_MARK + "D-INF") == -math.inf


@pytest.mark.parametrize("stored, node_reading", [("true", True), ("false", False), ("[1, 2]", [1, 2]),
                                                  ('{"a": 1}', {"a": 1})])
def test_unmarked_text_reads_as_4_8_0_reads_it(stored, node_reading):
    # no marker: the value was written by 4.8.0 or by a 4.9.0 writer as that kind; get_node's 4.8.0 rule holds
    assert read_node_value(stored) == node_reading
    assert decode_typed_text(stored) == stored


@pytest.mark.parametrize("value", [None, 5, 2.5, True, [1], {"a": 1}, "plain", ""])
def test_a_value_without_a_mark_passes_decode_typed_text_unchanged(value):
    assert decode_typed_text(value) == value


@pytest.mark.parametrize("text", ["\x01N5", "\x01Strue", "\x01J1"])
def test_a_relationship_leaf_that_begins_with_char_1_is_the_users_string(text):
    """CY_REL_PROP answers a leaf's own text: a string that begins with $Char(1) is the user's (the T010 matrix's
    `str_char1`, '\x01N5'), not a mark. A typed read of a leaf (CY_RPROP_T) is a typed-value column instead."""
    from iris_vector_graph.prop_values import parse_rel_prop_text

    assert parse_rel_prop_text(text) == text


class _TypedEngine:
    _typed_storage = True

    def get_table_mapping(self, label):
        return None


@pytest.mark.parametrize(
    "cypher",
    [
        "MATCH (n:L) RETURN n.p AS x",
        "MATCH (n:L) WITH n.p AS x RETURN x",
        "MATCH p = (n:L)-[:R]->() RETURN nodes(p)[0].p AS x",
    ],
)
@pytest.mark.parametrize("stored, want", [("\x01Strue", "true"), ("\x01S1", "1"), ("\x01S[1, 2]", "[1, 2]"),
                                          ('\x01J"false"', "false"), ("\x01S{}", "{}")])
def test_a_value_its_mark_says_is_a_string_stays_that_string_through_the_result_decoding(cypher, stored, want):
    """The later passes of _finish_sql_result (bool text, relationship text, numbers, map text, mixed) read text
    4.8.0's way; a value a mark already typed as a string is not read again."""
    from iris_vector_graph._engine.query import _finish_sql_result
    from iris_vector_graph.cypher import translator
    from iris_vector_graph.cypher.parser import parse_query
    from iris_vector_graph.result import IVGResult

    sq = translator.translate_to_sql(parse_query(cypher), {}, engine=_TypedEngine())
    out = _finish_sql_result(IVGResult(columns=["x"], rows=[[stored], ["true"]]), sq)
    assert out.rows[0] == [want] and type(out.rows[0][0]) is str
    assert out.rows[1] == [True], "an unmarked 'true' still reads as 4.8.0 reads it"
