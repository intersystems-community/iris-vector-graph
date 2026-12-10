"""Spec 266 US3: a node list or map holding NaN or an infinity carries the marker L or M.

Its JSON text (`[1.0, NaN]`) is no JSON, so 4.8.0's readers (`decode_json_list_map`, `CY_JSON_LISTMAP`) read its
bytes as the string spelling it, the bytes the string '[1.0, NaN]' is stored with (data-model.md's rule: a value is
marked when 4.8.0 reads its bytes as another kind). With L, CY_TYPED reads `\\x01J[1.0, NaN]`, which
`decode_typed_text` answers as the list holding a float NaN. The live answers are SC-001's list_nan row and SC-002's
list_nan cells.
"""

from __future__ import annotations

import math

import pytest

from iris_vector_graph import prop_values, typed_kinds
from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.typed_writes import node_mark

NAN, INF = math.nan, math.inf

NON_JSON = [
    ("list", [1.0, NAN], "L"),
    ("list", [INF], "L"),
    ("list", [1, [2, -INF]], "L"),
    ("map", {"a": NAN}, "M"),
    ("map", {"a": [1, INF]}, "M"),
]
JSON = [("list", [1.0, 2.5]), ("list", []), ("list", [1, [2, "a"], {"b": None}]), ("map", {"a": 1}), ("map", {})]


@pytest.mark.parametrize("kind, value, mark", NON_JSON, ids=repr)
def test_a_list_or_map_holding_nan_or_an_infinity_is_marked(kind, value, mark):
    stored = typed_kinds.node_stored(kind, value)
    assert stored == prop_values.prop_value(value) and prop_values.read_prop_value(stored) == stored  # 4.8.0: text
    assert typed_kinds.node_marker(kind, value) == mark
    assert node_mark(value) == mark


@pytest.mark.parametrize("kind, value", JSON, ids=repr)
def test_a_list_or_map_whose_text_is_json_carries_no_marker(kind, value):
    assert typed_kinds.node_marker(kind, value) is None
    assert node_mark(value) == ""


def test_the_string_spelling_a_nan_list_keeps_marker_s():
    """Python's json reads the text as a list, so the string is marked S; with the list's L the two differ."""
    assert typed_kinds.node_marker("string", "[1.0, NaN]") == "S"
    assert node_mark("[1.0, NaN]") == "S"


def test_the_marked_read_is_the_list_holding_a_float_nan():
    """TypedT turns marker L into `\\x01J` before the stored text."""
    got = prop_values.read_prop_value("\x01J" + typed_kinds.node_stored("list", [1.0, NAN]))
    assert isinstance(got, list) and got[0] == 1.0 and isinstance(got[1], float) and math.isnan(got[1])


class _Engine:
    _typed_storage = True

    def get_table_mapping(self, label):
        return None

    def get_rel_mapping(self, *_args):
        return None


def _marks(cypher, params):
    r = translator.translate_to_sql(parse_query(cypher), params, engine=_Engine())
    sql = r.sql if isinstance(r.sql, list) else [r.sql]
    return [(s, p) for s, p in zip(sql, r.parameters) if isinstance(s, str) and "CY_STAGE_PROP_T" in s]


@pytest.mark.parametrize("cypher", ["CREATE (:T {id: $id, p: $v})", "MATCH (n:T {id: $id}) SET n.p = $v",
                                    "MATCH (n:T {id: $id}) FOREACH (x IN [1] | SET n.p = $v)"])
def test_a_cypher_write_of_a_nan_list_stages_marker_l_for_the_bytes_it_wrote(cypher):
    v = [1.0, NAN]
    marks = _marks(cypher, {"id": "a", "v": v})
    assert len(marks) == 1
    sql, params = marks[0]
    assert "'L'" in sql
    assert params[-2:] == ["p", prop_values.prop_value(v)]


def test_a_cypher_write_of_a_json_list_stages_no_marker():
    assert _marks("MATCH (n:T {id: $id}) SET n.p = $v", {"id": "a", "v": [1.0, 2.0]}) == []


@pytest.mark.parametrize("value", [[1.0, 2.5], {"a": [1, "x"]}, list(range(1000))], ids=["list", "map", "long"])
def test_budget_a_list_without_nan_or_an_infinity_is_never_parsed(value, monkeypatch):
    """Write cost: a list or map value costs one text search of its JSON, no parse, unless the text holds NaN or
    Infinity."""
    monkeypatch.setattr(typed_kinds.json, "loads", _no_parse)
    assert node_mark(value) == ""


def test_budget_a_string_holding_the_word_nan_is_parsed_once(monkeypatch):
    calls = []
    real = typed_kinds.json.loads
    monkeypatch.setattr(typed_kinds.json, "loads", lambda *a, **k: calls.append(1) or real(*a, **k))
    assert node_mark(["NaN", "Infinity"]) == ""
    assert len(calls) == 1


def _no_parse(*_a, **_k):
    raise AssertionError("a list without NaN or an infinity was parsed")
