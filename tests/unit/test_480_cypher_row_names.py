"""4.8.0: a label or a property key whose name comes from a row, `MATCH (n:$(row.label))`, `SET n[row.key] = v`,
`CREATE (n:$(row.label) {...})`, `n[$k]` and `n[row.k]` on a read; translator level (no database).
tests/e2e/test_480_cypher_paths_e2e.py runs the same forms against one.

A read takes the name from the row in SQL. A write after `UNWIND $rows AS row` is written out once per row, so each
row's name is a bound value, never part of the SQL text.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql

HOSTILE = "x`) DETACH DELETE n //"


def _tr(query, params=None):
    return translate_to_sql(parse_query(query), params or {})


def _text(r):
    return "\n".join(r.sql) if isinstance(r.sql, list) else r.sql


def _all_params(r):
    out = []
    for p in r.parameters if isinstance(r.parameters, list) else [r.parameters]:
        out.extend(p if isinstance(p, (list, tuple)) else [p])
    return out


ROWS = {"rows": [{"label": "DYX", "id": "a", "key": "color", "v": "red"}, {"label": "DYY", "id": "b", "key": "size", "v": 3}]}


# --- a label read from a row in a MATCH ---------------------------------------------------------------------------------


def test_a_match_label_read_from_a_row_is_tested_against_the_labels_of_each_node():
    r = _tr("UNWIND [{l: 'DYX'}, {l: 'DYY'}] AS row MATCH (n:$(row.l)) RETURN n.id AS id")
    text = _text(r)
    assert "rdf_labels" in text and "DETACH" not in text


def test_a_match_label_read_from_a_row_of_a_with_is_the_same_test():
    r = _tr("MATCH (m:A) WITH m.kind AS kind MATCH (n:$(kind)) RETURN n.id AS id")
    assert "rdf_labels" in _text(r)


def test_a_label_from_a_row_that_is_not_a_string_is_refused_by_name():
    with pytest.raises(TypeError, match="InvalidArgumentType.*label"):
        _tr("UNWIND $rows AS row CREATE (n:$(row.l) {id: 'q'})", {"rows": [{"l": 5}]})


@pytest.mark.parametrize("bad", ["", None])
def test_a_label_from_a_row_that_is_empty_or_null_is_refused_by_name(bad):
    with pytest.raises(TypeError, match="InvalidArgumentType.*label"):
        _tr("UNWIND $rows AS row CREATE (n:$(row.l) {id: 'q'})", {"rows": [{"l": bad}]})


# --- a write after UNWIND is written out per row ------------------------------------------------------------------------


def test_create_with_a_label_from_each_row_writes_each_rows_label():
    r = _tr("UNWIND $rows AS row CREATE (n:$(row.label) {id: row.id})", ROWS)
    params = _all_params(r)
    assert "DYX" in params and "DYY" in params


def test_set_of_a_key_read_from_each_row_writes_each_rows_key():
    r = _tr("UNWIND $rows AS row MATCH (n {id: row.id}) SET n[row.key] = row.v", ROWS)
    params = _all_params(r)
    assert "color" in params and "size" in params


def test_a_hostile_name_is_a_bound_value_not_sql_text():
    rows = {"rows": [{"label": HOSTILE, "id": "a", "key": HOSTILE, "v": "red"}]}
    for q in (
        "UNWIND $rows AS row CREATE (n:$(row.label) {id: row.id})",
        "UNWIND $rows AS row MATCH (n {id: row.id}) SET n[row.key] = row.v",
        "UNWIND $rows AS row MATCH (n {id: row.id}) REMOVE n[row.key]",
        "UNWIND $rows AS row MATCH (n {id: row.id}) SET n:$(row.label)",
        "UNWIND $rows AS row MATCH (n {id: row.id}) REMOVE n:$(row.label)",
    ):
        r = _tr(q, rows)
        assert "DETACH" not in _text(r), q
        assert HOSTILE in _all_params(r), q


def test_a_key_from_a_row_that_is_not_a_string_is_refused_by_name():
    with pytest.raises(TypeError, match="InvalidArgumentType.*key"):
        _tr("UNWIND $rows AS row MATCH (n {id: row.id}) SET n[row.key] = 1", {"rows": [{"id": "a", "key": 7}]})
    with pytest.raises(TypeError, match="InvalidArgumentType.*key"):
        _tr("UNWIND $rows AS row MATCH (n {id: row.id}) SET n[row.key] = 1", {"rows": [{"id": "a", "key": ""}]})


def test_a_write_whose_name_comes_from_a_row_the_query_computes_is_refused_by_name():
    for q in (
        "MATCH (m:A) WITH m.kind AS kind CREATE (n:$(kind) {id: 'z'})",
        "MATCH (m:A) WITH m.kind AS kind MATCH (n:B) SET n[kind] = 1",
        "MATCH (m:A) MATCH (n:B) SET n[m.kind] = 1",
    ):
        with pytest.raises(SyntaxError, match="UnsupportedFeature.*UNWIND"):
            _tr(q)


# --- n[$k] and n[row.k] on a read ---------------------------------------------------------------------------------------


def test_a_property_key_parameter_that_is_missing_is_refused_by_name():
    """`n[$k]` with no `k` given read the property named k."""
    with pytest.raises(KeyError, match="MissingParameter"):
        _tr("MATCH (n:A) RETURN n[$k] AS v")


@pytest.mark.parametrize("bad", [5, True, ["a"], ""])
def test_a_property_key_parameter_that_is_not_a_non_empty_string_is_refused_by_name(bad):
    with pytest.raises(TypeError, match="InvalidArgumentType.*key"):
        _tr("MATCH (n:A) RETURN n[$k] AS v", {"k": bad})


def test_a_null_property_key_parameter_reads_null():
    assert "NULL" in _text(_tr("MATCH (n:A) RETURN n[$k] AS v", {"k": None}))


def test_a_property_key_parameter_is_bound_not_written_into_the_text():
    r = _tr("MATCH (n:A) RETURN n[$k] AS v", {"k": HOSTILE})
    assert "DETACH" not in _text(r) and HOSTILE in _all_params(r)


@pytest.mark.parametrize(
    "query",
    [
        "UNWIND ['A'] AS l MATCH (m:B) RETURN [(m)-[:R]->(x:$(l)) | x.id] AS v",
        "UNWIND ['A'] AS l MATCH (m:B) WHERE (m)-[:R]->(:$(l)) RETURN m.id",
    ],
)
def test_a_row_label_in_a_pattern_predicate_or_comprehension_is_refused_by_name(query):
    with pytest.raises(SyntaxError, match="UnsupportedFeature.*MATCH pattern"):
        _tr(query)
