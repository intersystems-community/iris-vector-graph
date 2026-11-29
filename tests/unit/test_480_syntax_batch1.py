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


# --- 3. a WHERE inside a node or relationship pattern ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "inline, plain",
    [
        ("MATCH (n:X WHERE n.a > 1) RETURN n", "MATCH (n:X) WHERE n.a > 1 RETURN n"),
        ("MATCH (n:X {b: 2} WHERE n.a > 1) RETURN n", "MATCH (n:X {b: 2}) WHERE n.a > 1 RETURN n"),
        ("MATCH (n WHERE n.a > 1) RETURN n", "MATCH (n) WHERE n.a > 1 RETURN n"),
        ("MATCH (n:X WHERE n.a > 1) WHERE n.b < 5 RETURN n", "MATCH (n:X) WHERE n.a > 1 AND n.b < 5 RETURN n"),
        ("MATCH (n:X WHERE n.a > 1 OR n.a < -4) WHERE n.b < 5 RETURN n",
         "MATCH (n:X) WHERE (n.a > 1 OR n.a < -4) AND n.b < 5 RETURN n"),
        ("MATCH (a:X WHERE a.a = 1)-[:R]->(b:Y WHERE b.b = 2) RETURN a, b",
         "MATCH (a:X)-[:R]->(b:Y) WHERE a.a = 1 AND b.b = 2 RETURN a, b"),
        ("MATCH (a:X)-[r:R WHERE r.w > 1]->(b:Y) RETURN b", "MATCH (a:X)-[r:R]->(b:Y) WHERE r.w > 1 RETURN b"),
        ("MATCH (a:X)<-[r WHERE r.w > 1]-(b) RETURN b", "MATCH (a:X)<-[r]-(b) WHERE r.w > 1 RETURN b"),
        ("MATCH (a:X), (b:Y WHERE b.b = 2) RETURN a, b", "MATCH (a:X), (b:Y) WHERE b.b = 2 RETURN a, b"),
        ("MATCH (a:X) OPTIONAL MATCH (a)-[:R]->(b:Y WHERE b.b = 2) RETURN a, b",
         "MATCH (a:X) OPTIONAL MATCH (a)-[:R]->(b:Y) WHERE b.b = 2 RETURN a, b"),
        ("MATCH (n:X WHERE n.a > $lo) RETURN n", "MATCH (n:X) WHERE n.a > $lo RETURN n"),
        ("MATCH (n:X WHERE n.a IS NOT NULL) RETURN count(n) AS c",
         "MATCH (n:X) WHERE n.a IS NOT NULL RETURN count(n) AS c"),
        ("MATCH (n:X WHERE n.a > 1) WITH n RETURN n", "MATCH (n:X) WHERE n.a > 1 WITH n RETURN n"),
    ],
)
def test_a_where_inside_a_pattern_is_the_where_of_its_match(inline, plain):
    params = {"lo": 1}
    assert _sql(inline, params) == _sql(plain, params)


@pytest.mark.parametrize("q", [
    "CREATE (n:X WHERE n.a > 1)",
    "MERGE (n:X WHERE n.a > 1)",
    "MATCH (a:X) WHERE EXISTS { (a)-[:R]->(b WHERE b.a = 1) } RETURN a",
    "MATCH (a:X) RETURN [(a)-[:R]->(b WHERE b.a = 1) | b.a] AS v",
    "MATCH (a:X) WHERE (a)-[:R]->(:Y WHERE a.a = 1) RETURN a",
])
def test_an_inline_where_outside_a_match_pattern_is_a_named_error(q):
    with pytest.raises(CypherParseError, match="UnsupportedFeature: WHERE inside a pattern"):
        parse_query(q)


def test_an_inline_where_on_a_variable_length_hop_is_a_named_error():
    with pytest.raises(CypherParseError, match="variable-length"):
        parse_query("MATCH (a:X)-[r:R*1..2 WHERE r.w > 1]->(b) RETURN b")


# --- 4. label expressions: & | ! % and parentheses ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "expr, plain",
    [
        ("MATCH (n:A&B) RETURN n.id AS i", "MATCH (n:A:B) RETURN n.id AS i"),
        ("MATCH (n:A&B&C) RETURN n.id AS i", "MATCH (n:A:B:C) RETURN n.id AS i"),
        ("MATCH (n:(A|B)) RETURN n.id AS i", "MATCH (n:A|B) RETURN n.id AS i"),
        ("MATCH (n:!A) RETURN n.id AS i", "MATCH (n) WHERE NOT n:A RETURN n.id AS i"),
        ("MATCH (n:%) RETURN n.id AS i", "MATCH (n) WHERE size(labels(n)) > 0 RETURN n.id AS i"),
        ("MATCH (n:!%) RETURN n.id AS i", "MATCH (n) WHERE NOT size(labels(n)) > 0 RETURN n.id AS i"),
        ("MATCH (n:A&!B) RETURN n.id AS i", "MATCH (n:A) WHERE NOT n:B RETURN n.id AS i"),
        ("MATCH (n:!B&A) RETURN n.id AS i", "MATCH (n:A) WHERE NOT n:B RETURN n.id AS i"),
        ("MATCH (n:(A|B)&C) RETURN n.id AS i", "MATCH (n:C) WHERE n:A OR n:B RETURN n.id AS i"),
        ("MATCH (n:A|B&C) RETURN n.id AS i", "MATCH (n) WHERE n:A OR (n:B AND n:C) RETURN n.id AS i"),
        ("MATCH (n:!(A|B)) RETURN n.id AS i", "MATCH (n) WHERE NOT (n:A OR n:B) RETURN n.id AS i"),
        ("MATCH (n:A&%) RETURN n.id AS i", "MATCH (n:A) WHERE size(labels(n)) > 0 RETURN n.id AS i"),
        ("MATCH (n:A&B WHERE n.v = 1) RETURN n.id AS i", "MATCH (n:A:B) WHERE n.v = 1 RETURN n.id AS i"),
        ("MATCH (n:!A WHERE n.v = 1) RETURN n.id AS i", "MATCH (n) WHERE NOT n:A AND n.v = 1 RETURN n.id AS i"),
        ("MATCH (n:!A {v: 1}) RETURN n.id AS i", "MATCH (n {v: 1}) WHERE NOT n:A RETURN n.id AS i"),
        ("MATCH (n:!A)-[:R]->(m:!B) RETURN n.id AS i",
         "MATCH (n)-[:R]->(m) WHERE NOT n:A AND NOT m:B RETURN n.id AS i"),
        ("MATCH (n:X) WHERE n:A&B RETURN n.id AS i", "MATCH (n:X) WHERE n:A:B RETURN n.id AS i"),
        ("MATCH (n:X) WHERE n:!A RETURN n.id AS i", "MATCH (n:X) WHERE NOT n:A RETURN n.id AS i"),
        ("MATCH (n:X) WHERE n:% RETURN n.id AS i", "MATCH (n:X) WHERE size(labels(n)) > 0 RETURN n.id AS i"),
        ("MATCH (n:X) WHERE n:(A|B) RETURN n.id AS i", "MATCH (n:X) WHERE n:A OR n:B RETURN n.id AS i"),
        ("MATCH (n:X) WHERE n:A&!(B|C) RETURN n.id AS i",
         "MATCH (n:X) WHERE n:A AND NOT (n:B OR n:C) RETURN n.id AS i"),
        ("MATCH (a:X)-[r:%]->(b) RETURN b.id AS i", "MATCH (a:X)-[r]->(b) RETURN b.id AS i"),
        ("MATCH (a:X)-[r:(A|B)]->(b) RETURN b.id AS i", "MATCH (a:X)-[r:A|B]->(b) RETURN b.id AS i"),
        ("MATCH (a:X)-[r:!A]->(b) RETURN b.id AS i", "MATCH (a:X)-[r]->(b) WHERE NOT type(r) = 'A' RETURN b.id AS i"),
        ("MATCH (a:X)-[r:!(A|B)]->(b) RETURN b.id AS i",
         "MATCH (a:X)-[r]->(b) WHERE NOT (type(r) = 'A' OR type(r) = 'B') RETURN b.id AS i"),
        ("MATCH (a:X)<-[r:A&B]-(b) RETURN b.id AS i",
         "MATCH (a:X)<-[r]-(b) WHERE type(r) = 'A' AND type(r) = 'B' RETURN b.id AS i"),
        ("MATCH (a:X)-[r:A WHERE r.w > 1]->(b) RETURN b.id AS i",
         "MATCH (a:X)-[r:A]->(b) WHERE r.w > 1 RETURN b.id AS i"),
    ],
)
def test_a_label_expression_is_the_condition_it_spells(expr, plain):
    assert _sql(expr) == _sql(plain)


def test_a_label_expression_on_an_unnamed_element_filters_it():
    sql = _sql("MATCH (:!A)-[:R]->(m) RETURN m.id AS i")
    assert "NOT (EXISTS" in sql and "_lp.label = ?" in sql
    sql = _sql("MATCH (a:X)-[:!R]->(m) RETURN m.id AS i")
    assert "NOT (" in sql and ".p = 'R'" in sql


def test_return_star_does_not_list_the_names_a_label_expression_needed():
    r = _translate("MATCH (:!A)-[:!R]->(m) RETURN *")
    assert "__ivg_le" not in str(r.sql) and "__ivg_le" not in str(r.select_aliases)
    assert "m_id" in r.sql


def test_a_label_expression_with_a_comprehension_pipe_still_parses():
    assert _sql("MATCH (a:X) RETURN [n IN [a] WHERE n:X | n.id] AS v")


@pytest.mark.parametrize("q", [
    "CREATE (n:!A)",
    "MERGE (n:A|B&C)",
    "MERGE (n:%)",
    "MATCH (a:X) WHERE EXISTS { (a)-[:R]->(b:!A) } RETURN a",
    "MATCH (a:X) RETURN [(a)-[:R]->(b:!A) | b.id] AS v",
    "MATCH (a:X) WHERE (a)-[:R]->(:!A) RETURN a",
    "MATCH (a:X) WHERE (a)-[:!R]->() RETURN a",
    "CREATE (a)-[:!R]->(b)",
])
def test_a_label_expression_that_is_not_a_plain_list_of_names_is_refused_outside_a_match(q):
    with pytest.raises(CypherParseError, match="UnsupportedFeature: label expression"):
        parse_query(q)


def test_a_label_expression_on_a_variable_length_hop_is_a_named_error():
    with pytest.raises(CypherParseError, match="UnsupportedFeature: label expression .* variable-length"):
        parse_query("MATCH (a:X)-[:!R*1..2]->(b) RETURN b")


@pytest.mark.parametrize("q", ["MATCH (n:A&) RETURN n", "MATCH (n:&A) RETURN n", "MATCH (n:!) RETURN n",
                               "MATCH (n:(A|B) RETURN n", "MATCH (n:A||B) RETURN n", "MATCH (n:()) RETURN n"])
def test_a_malformed_label_expression_is_a_parse_error(q):
    with pytest.raises(CypherParseError):
        parse_query(q)
