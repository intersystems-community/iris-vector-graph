"""4.8.0 syntax batch 1: openCypher/GQL forms an application writes and IVG refused.

Translate-level only (no database); tests/e2e/test_480_syntax_e2e.py runs each supported form against a graph. A form
IVG cannot answer is refused by a named error, and the refusal is pinned here.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher import ast
from iris_vector_graph.cypher.parser import CypherParseError, parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _translate(query, params=None):
    return translate_to_sql(parse_query(query), params or {})


def _sql(query, params=None):
    r = _translate(query, params)
    return "\n".join(r.sql) if isinstance(r.sql, list) else r.sql


# --- 1. `||` concatenation ---------------------------------------------------------------------------------------------


def test_concat_of_two_strings_is_their_text():
    assert "'ab'" in _sql("RETURN 'a' || 'b' AS s")


def test_concat_of_two_lists_is_their_elements():
    assert "[1, 2]" in _sql("RETURN [1] || [2] AS s")


def test_concat_chains_left_to_right():
    assert "'abc'" in _sql("RETURN 'a' || 'b' || 'c' AS s")


def test_concat_binds_as_tightly_as_plus_and_tighter_than_comparison():
    assert "'abc'" in _sql("RETURN 'a' || 'b' + 'c' AS s")
    assert "|| CAST" in _sql("MATCH (n:X) WHERE n.a || 'z' = 'xz' RETURN n")


def test_concat_reads_a_stored_value():
    sql = _sql("MATCH (n:X) RETURN n.a || '!' AS s")
    assert "CAST('!' AS VARCHAR(256))" in sql


@pytest.mark.parametrize("q", ["RETURN 1 || 2 AS s", "RETURN 'a' || 1 AS s", "RETURN true || 'a' AS s",
                               "RETURN 1.5 || [1] AS s", "RETURN -1 || 'a' AS s", "RETURN {a: 1} || 'a' AS s"])
def test_concat_of_a_number_boolean_or_map_is_a_named_error(q):
    with pytest.raises(CypherParseError, match="InvalidArgumentType: `\\|\\|` joins strings or lists"):
        _translate(q)


def test_a_pipe_still_closes_a_list_comprehension_and_a_pattern_comprehension():
    assert _sql("RETURN [x IN [1, 2] | x * 2] AS s")
    assert _sql("MATCH (a:X) RETURN [(a)-[:R]->(b) | b.id] AS s")


@pytest.mark.parametrize("q", ["RETURN 'a' ||", "RETURN || 'a'", "RETURN 'a' | | 'b'"])
def test_a_dangling_or_split_concat_is_a_parse_error(q):
    with pytest.raises(CypherParseError):
        parse_query(q)


# --- 2. a trailing semicolon ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("q", ["MATCH (n:X) RETURN n;", "MATCH (n:X) RETURN n ;  ", "MATCH (n:X) RETURN n; // done",
                               "RETURN 1 AS x;", "MATCH (n:X) SET n.a = 1;",
                               "RETURN 1 AS x UNION RETURN 2 AS x;",
                               "MATCH (n:X) WITH n RETURN n.a AS a ORDER BY a LIMIT 2;"])
def test_a_trailing_semicolon_ends_the_statement(q):
    assert _sql(q) == _sql(q.split(";")[0])


def test_a_semicolon_in_a_string_is_text():
    assert "'a;b'" in _sql("RETURN 'a;b' AS s;")


@pytest.mark.parametrize("q", ["RETURN 1; RETURN 2", "MATCH (n) RETURN n;;", "RETURN 1;;", "; RETURN 1"])
def test_more_than_one_statement_is_a_named_error(q):
    with pytest.raises(SyntaxError, match="MultipleStatements"):
        parse_query(q)
