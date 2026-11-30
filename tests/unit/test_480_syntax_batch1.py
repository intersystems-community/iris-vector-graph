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


# --- 5. the type predicate: IS [NOT] :: <type> ----------------------------------------------------------------------------


def _truth(query, params=None):
    """The 0 or 1 a query of the shape `RETURN <predicate> AS t` folds to, or None when it is not folded."""
    sql = _sql(query, params)
    for text, value in (("SELECT 1 AS t", True), ("SELECT 0 AS t", False)):
        if sql.strip().startswith(text):
            return value
    return None


@pytest.mark.parametrize(
    "expr, expected",
    [
        ("1 IS :: INTEGER", True),
        ("1 IS :: INT", True),
        ("1 IS :: SIGNED INTEGER", True),
        ("1 IS :: FLOAT", False),
        ("1.5 IS :: FLOAT", True),
        ("1.5 IS :: INTEGER", False),
        ("'a' IS :: STRING", True),
        ("'a' IS :: INTEGER", False),
        ("true IS :: BOOLEAN", True),
        ("true IS :: INTEGER", False),
        ("1 IS :: BOOLEAN", False),
        ("[1, 2] IS :: LIST", True),
        ("[1, 2] IS :: LIST<INTEGER>", True),
        ("[1, 'a'] IS :: LIST<INTEGER>", False),
        ("[1, 'a'] IS :: LIST<INTEGER | STRING>", True),
        ("[1, 'a'] IS :: LIST<ANY>", True),
        ("[] IS :: LIST<STRING>", True),
        ("[[1], [2]] IS :: LIST<LIST<INTEGER>>", True),
        ("1 IS :: LIST", False),
        ("{a: 1} IS :: MAP", True),
        ("1 IS :: MAP", False),
        ("null IS :: INTEGER", True),
        ("null IS :: INTEGER NOT NULL", False),
        ("null IS :: NULL", True),
        ("1 IS :: NULL", False),
        ("1 IS :: ANY", True),
        ("null IS :: ANY", True),
        ("1 IS :: ANY VALUE", True),
        ("1 IS :: INTEGER | STRING", True),
        ("true IS :: INTEGER | STRING", False),
        ("1 IS :: INTEGER NOT NULL", True),
        ("1 IS NOT :: STRING", True),
        ("1 IS NOT :: INTEGER", False),
        ("1 IS TYPED INTEGER", True),
        ("1 IS NOT TYPED INTEGER", False),
        ("1 IS :: integer", True),
        ("1 IS :: NODE", False),
        ("1 IS :: RELATIONSHIP", False),
        ("1 IS :: PATH", False),
        ("1 + 1 IS :: INTEGER", True),
        ("1 IS :: INTEGER AND 'a' IS :: STRING", None),
    ],
)
def test_the_type_predicate_of_a_value_the_query_holds_is_decided_when_it_is_translated(expr, expected):
    assert _truth(f"RETURN {expr} AS t") is expected or expected is None
    assert _sql(f"RETURN {expr} AS t")


def test_the_type_predicate_reads_a_parameter_it_is_given():
    assert _truth("RETURN $p IS :: STRING AS t", {"p": "x"}) is True
    assert _truth("RETURN $p IS :: STRING AS t", {"p": 1}) is False
    assert _truth("RETURN $p IS :: LIST<INTEGER> AS t", {"p": [1, 2]}) is True
    assert _truth("RETURN $p IS :: MAP AS t", {"p": {"a": 1}}) is True


def test_the_type_predicate_names_graph_elements():
    assert "1 AS t" in _sql("MATCH (n:X) RETURN n IS :: NODE AS t")
    assert "0 AS t" in _sql("MATCH (n:X) RETURN n IS :: RELATIONSHIP AS t")
    assert "1 AS t" in _sql("MATCH (a)-[r:R]->(b) RETURN r IS :: RELATIONSHIP AS t")
    assert "0 AS t" in _sql("MATCH (a)-[r:R]->(b) RETURN r IS :: NODE AS t")
    assert "1 AS t" in _sql("MATCH p = (a)-[:R]->(b) RETURN p IS :: PATH AS t")
    assert "0 AS t" in _sql("MATCH p = (a)-[:R]->(b) RETURN p IS :: NODE AS t")


def test_the_type_predicate_of_a_stored_property_reads_the_stored_type():
    sql = _sql("MATCH (n:X) WHERE n.v IS :: INTEGER RETURN n.id AS i")
    assert "$LISTBUILD(%EXACT(" in sql and "IS NULL" in sql
    sql = _sql("MATCH (n:X) WHERE n.v IS NOT :: STRING RETURN n.id AS i")
    assert "$LISTBUILD(%EXACT(" in sql
    assert _sql("MATCH (n:X) RETURN n.v IS :: FLOAT | INTEGER AS t")
    assert _sql("MATCH (n:X) RETURN n.v IS :: LIST AS t")
    assert _sql("MATCH (n:X) RETURN n.v IS :: BOOLEAN AS t")


@pytest.mark.parametrize("type_name", ["DATE", "TIME", "DATETIME", "LOCAL DATETIME", "ZONED DATETIME", "DURATION",
                                       "POINT", "VECTOR", "DECIMAL", "BYTES", "PROPERTY VALUE"])
def test_a_type_ivg_stores_no_marker_for_is_a_named_error(type_name):
    with pytest.raises(CypherParseError, match="UnsupportedFeature: IS :: " + type_name.split()[0]):
        parse_query(f"RETURN 1 IS :: {type_name} AS t")


def test_a_list_with_an_element_type_on_a_stored_property_is_a_named_error():
    with pytest.raises(SyntaxError, match="UnsupportedFeature: IS :: LIST<T> of a stored property"):
        _translate("MATCH (n:X) RETURN n.v IS :: LIST<INTEGER> AS t")


def test_an_operand_the_type_predicate_cannot_decide_is_a_named_error():
    with pytest.raises(SyntaxError, match="UnsupportedFeature: IS :: of "):
        _translate("MATCH (n:X) RETURN n.v + n.w IS :: INTEGER AS t")


@pytest.mark.parametrize("q", ["RETURN 1 IS :: AS t", "RETURN 1 IS : INTEGER AS t", "RETURN 1 IS :: LIST< AS t",
                               "RETURN 1 IS :: NOSUCH AS t", "RETURN 1 IS :: INTEGER NOT AS t"])
def test_a_malformed_type_predicate_is_a_parse_error(q):
    with pytest.raises(CypherParseError):
        parse_query(q)


# --- 6. dynamic labels and dynamic property keys ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "dynamic, params, plain",
    [
        ("MATCH (n:$($label)) RETURN n.id AS i", {"label": "X"}, "MATCH (n:X) RETURN n.id AS i"),
        ("MATCH (n:$($a + $b)) RETURN n.id AS i", {"a": "X", "b": "Y"}, "MATCH (n:XY) RETURN n.id AS i"),
        ("MATCH (n:$('X')) RETURN n.id AS i", {}, "MATCH (n:X) RETURN n.id AS i"),
        ("MATCH (n:$($labels)) RETURN n.id AS i", {"labels": ["X", "Y"]}, "MATCH (n:X:Y) RETURN n.id AS i"),
        ("MATCH (n:$all($labels)) RETURN n.id AS i", {"labels": ["X", "Y"]}, "MATCH (n:X:Y) RETURN n.id AS i"),
        ("MATCH (n:$any($labels)) RETURN n.id AS i", {"labels": ["X", "Y"]}, "MATCH (n:X|Y) RETURN n.id AS i"),
        ("MATCH (n:Z:$($label)) RETURN n.id AS i", {"label": "X"}, "MATCH (n:Z:X) RETURN n.id AS i"),
        ("MATCH (n:$($label) {k: 1}) RETURN n.id AS i", {"label": "X"}, "MATCH (n:X {k: 1}) RETURN n.id AS i"),
        ("MATCH (a:X)-[r:$($t)]->(b) RETURN b.id AS i", {"t": "R"}, "MATCH (a:X)-[r:R]->(b) RETURN b.id AS i"),
        ("CREATE (n:$($label) {k: 1})", {"label": "X"}, "CREATE (n:X {k: 1})"),
        ("CREATE (n:$($labels))", {"labels": ["X", "Y"]}, "CREATE (n:X:Y)"),
        ("MERGE (n:$($label) {k: 1})", {"label": "X"}, "MERGE (n:X {k: 1})"),
        ("MATCH (n:X) SET n:$($label)", {"label": "Y"}, "MATCH (n:X) SET n:Y"),
        ("MATCH (n:X) SET n:$($labels)", {"labels": ["Y", "Z"]}, "MATCH (n:X) SET n:Y:Z"),
        ("MATCH (n:X) REMOVE n:$($label)", {"label": "Y"}, "MATCH (n:X) REMOVE n:Y"),
        ("MATCH (n:X) SET n[$k] = $v", {"k": "a", "v": 1}, "MATCH (n:X) SET n.a = $v"),
        ("MATCH (n:X) SET n['a'] = 1", {}, "MATCH (n:X) SET n.a = 1"),
        ("MATCH (n:X) SET n[$p + 'z'] = $v, n.b = 2", {"p": "a", "v": 1}, "MATCH (n:X) SET n.az = $v, n.b = 2"),
        ("MATCH (n:X) REMOVE n[$k]", {"k": "a"}, "MATCH (n:X) REMOVE n.a"),
    ],
)
def test_a_dynamic_name_is_the_name_its_parameter_holds(dynamic, params, plain):
    assert _sql(dynamic, params) == _sql(plain, params)


def test_a_dynamic_name_of_a_second_run_follows_the_second_runs_parameter():
    """The parsed tree is cached by its text; a name bound for one run must not stay in it."""
    q = "MATCH (n:$($label)) RETURN n.id AS i"
    assert _sql(q, {"label": "X"}) == _sql("MATCH (n:X) RETURN n.id AS i")
    assert _sql(q, {"label": "Y"}) == _sql("MATCH (n:Y) RETURN n.id AS i")
    assert _sql(q, {"label": "X"}) == _sql("MATCH (n:X) RETURN n.id AS i")


@pytest.mark.parametrize("q, params, message", [
    ("MATCH (n:$($label)) RETURN n", {}, "MissingParameter"),
    ("MATCH (n:$($label)) RETURN n", {"label": None}, "InvalidArgumentType: a dynamic label"),
    ("MATCH (n:$($label)) RETURN n", {"label": 7}, "InvalidArgumentType: a dynamic label"),
    ("MATCH (n:$($label)) RETURN n", {"label": ""}, "InvalidArgumentType: a dynamic label"),
    ("MATCH (n:$($label)) RETURN n", {"label": ["X", 1]}, "InvalidArgumentType: a dynamic label"),
    ("MATCH (n:X) SET n[$k] = 1", {"k": None}, "InvalidArgumentType: a dynamic property key"),
    ("MATCH (n:X) SET n[$k] = 1", {"k": 3}, "InvalidArgumentType: a dynamic property key"),
    ("MATCH (n:X) SET n[$k] = 1", {}, "MissingParameter"),
    ("MATCH (n:X) SET n:$($label)", {"label": ["A", ""]}, "InvalidArgumentType: a dynamic label"),
    # a name read from a row the query computes: a write is refused (4.8.0: one read from an UNWIND of a list or a
    # parameter is bound per row, and a MATCH label read from a row is a test in SQL; tests/unit/test_480_cypher_row_names.py)
    ("MATCH (n:X) WITH n.k AS key SET n[key] = 1", {}, "UnsupportedFeature: a label or property key a write takes"),
    ("MATCH (n:X) SET n[n.k] = 1", {}, "UnsupportedFeature: a label or property key a write takes"),
])
def test_a_dynamic_name_that_is_not_a_string_known_at_translation_is_a_named_error(q, params, message):
    with pytest.raises((SyntaxError, TypeError, KeyError, ValueError), match=message):
        _translate(q, params)


@pytest.mark.parametrize("q", ["MATCH (n:$) RETURN n", "MATCH (n:$()) RETURN n", "MATCH (n:$($a) RETURN n",
                               "MATCH (n:X) SET n[] = 1", "MATCH (n:X) SET n[1..2] = 1", "MATCH (n:X) SET n[$k]:L"])
def test_a_malformed_dynamic_name_is_a_parse_error(q):
    with pytest.raises(CypherParseError):
        parse_query(q)


def test_a_dynamic_property_key_is_read_as_the_key_its_parameter_holds():
    assert _sql("MATCH (n:X) RETURN n[$k] AS v", {"k": "a"})
    assert _sql("MATCH (n:X) WHERE n[$k] = 1 RETURN n.id AS i", {"k": "a"})


# --- 7. COUNT { ... } and COLLECT { ... } subqueries ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "subquery, plain",
    [
        ("MATCH (n:X) WHERE COUNT { (n)-[:R]->() } > 1 RETURN n.id AS i",
         "MATCH (n:X) WHERE size([(n)-[:R]->() | 1]) > 1 RETURN n.id AS i"),
        ("MATCH (n:X) WHERE COUNT { MATCH (n)-[:R]->(m) } > 1 RETURN n.id AS i",
         "MATCH (n:X) WHERE size([(n)-[:R]->(m) | 1]) > 1 RETURN n.id AS i"),
        ("MATCH (n:X) RETURN COUNT { (n)-[:R]->(m:Y) WHERE m.a > 1 } AS c",
         "MATCH (n:X) RETURN size([(n)-[:R]->(m:Y) WHERE m.a > 1 | 1]) AS c"),
        ("MATCH (n:X) RETURN COUNT { MATCH (n)-[:R]->(m) RETURN m } AS c",
         "MATCH (n:X) RETURN size([(n)-[:R]->(m) | 1]) AS c"),
        ("MATCH (n:X) RETURN count { (n)<-[:R]-() } AS c", "MATCH (n:X) RETURN size([(n)<-[:R]-() | 1]) AS c"),
        ("MATCH (n:X) RETURN COUNT { (n)-[:R]->()-[:S]->() } AS c",
         "MATCH (n:X) RETURN size([(n)-[:R]->()-[:S]->() | 1]) AS c"),
        ("MATCH (n:X) RETURN COLLECT { MATCH (n)-[:R]->(m) RETURN m.name } AS c",
         "MATCH (n:X) RETURN [(n)-[:R]->(m) | m.name] AS c"),
        ("MATCH (n:X) RETURN COLLECT { MATCH (n)-[:R]->(m) WHERE m.a > 1 RETURN m.name } AS c",
         "MATCH (n:X) RETURN [(n)-[:R]->(m) WHERE m.a > 1 | m.name] AS c"),
        ("MATCH (n:X) RETURN COLLECT { (n)-[:R]->(m) RETURN m.name AS nm } AS c",
         "MATCH (n:X) RETURN [(n)-[:R]->(m) | m.name] AS c"),
    ],
)
def test_a_count_or_collect_subquery_is_the_comprehension_over_its_pattern(subquery, plain):
    assert _sql(subquery) == _sql(plain)


def test_a_count_subquery_still_reads_as_count_and_a_function_named_count_is_untouched():
    assert "COUNT(" in _sql("MATCH (n:X) RETURN count(n) AS c")
    assert "COUNT(" in _sql("MATCH (n:X) RETURN count(*) AS c")


@pytest.mark.parametrize("q, message", [
    ("MATCH (n:X) RETURN COUNT { (n) } AS c", "UnsupportedFeature: COUNT { } of a pattern without a relationship"),
    ("MATCH (n:X) RETURN COUNT { (n)-[:R]->(m), (n)-[:S]->(o) } AS c", "UnsupportedFeature: COUNT { } of several"),
    ("MATCH (n:X) RETURN COUNT { MATCH (n)-[:R]->(m) RETURN DISTINCT m } AS c", "UnsupportedFeature: COUNT { } .* DISTINCT"),
    ("MATCH (n:X) RETURN COUNT { MATCH (n)-[:R]->(m) WITH m RETURN m } AS c", "UnsupportedFeature: COUNT { } .* WITH"),
    ("MATCH (n:X) RETURN COUNT { MATCH (n)-[:R]->(m) RETURN count(*) } AS c", "UnsupportedFeature: COUNT { } .* aggregat"),
    ("MATCH (n:X) RETURN COLLECT { MATCH (n)-[:R]->(m) } AS c", "UnsupportedFeature: COLLECT { } needs a RETURN"),
    ("MATCH (n:X) RETURN COLLECT { MATCH (n)-[:R]->(m) RETURN m.a, m.b } AS c", "UnsupportedFeature: COLLECT { } .* one"),
    ("MATCH (n:X) RETURN COLLECT { MATCH (n)-[:R]->(m) RETURN DISTINCT m.a } AS c", "UnsupportedFeature: COLLECT { } .* DISTINCT"),
    ("MATCH (n:X) RETURN COLLECT { MATCH (n)-[:R]->(m) RETURN m.a ORDER BY m.a } AS c",
     "UnsupportedFeature: COLLECT { } .* ORDER BY"),
    ("MATCH (n:X) RETURN COLLECT { MATCH (n)-[:R]->(m) RETURN m.a LIMIT 1 } AS c", "UnsupportedFeature: COLLECT { } .* LIMIT"),
    ("MATCH (n:X) RETURN COLLECT { MATCH (n)-[:R]->(m) RETURN m.a SKIP 1 } AS c", "UnsupportedFeature: COLLECT { } .* SKIP"),
    ("MATCH (n:X) RETURN COUNT { MATCH (n)-[:R]->(m) RETURN m ORDER BY m.a } AS c", "UnsupportedFeature: COUNT { } .* ORDER BY"),
])
def test_a_count_or_collect_subquery_ivg_cannot_answer_is_a_named_error(q, message):
    with pytest.raises(CypherParseError, match=message):
        parse_query(q)


@pytest.mark.parametrize("q", ["MATCH (n:X) RETURN COUNT { } AS c", "MATCH (n:X) RETURN COUNT { (n)-[:R]->() AS c",
                               "MATCH (n:X) RETURN COLLECT { } AS c"])
def test_a_malformed_count_or_collect_subquery_is_a_parse_error(q):
    with pytest.raises(CypherParseError):
        parse_query(q)


# --- 8. CALL (vars) { ... } and CALL (*) { ... } -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "scoped, old",
    [
        ("MATCH (n:X) CALL (n) { MATCH (n)-[:R]->(m) RETURN m } RETURN n.id AS i, m.id AS j",
         "MATCH (n:X) CALL { WITH n MATCH (n)-[:R]->(m) RETURN m } RETURN n.id AS i, m.id AS j"),
        ("MATCH (n:X) CALL (n) { MATCH (n)-[:R]->(m) RETURN count(m) AS c } RETURN n.id AS i, c",
         "MATCH (n:X) CALL { WITH n MATCH (n)-[:R]->(m) RETURN count(m) AS c } RETURN n.id AS i, c"),
        ("MATCH (a:X), (b:Y) CALL (a, b) { MATCH (a)-[:R]->(m) WHERE m.k = b.k RETURN m } RETURN a.id AS i, m.id AS j",
         "MATCH (a:X), (b:Y) CALL { WITH a, b MATCH (a)-[:R]->(m) WHERE m.k = b.k RETURN m } RETURN a.id AS i, m.id AS j"),
        ("MATCH (n:X) CALL () { MATCH (m:Y) RETURN count(m) AS c } RETURN n.id AS i, c",
         "MATCH (n:X) CALL { MATCH (m:Y) RETURN count(m) AS c } RETURN n.id AS i, c"),
        ("MATCH (n:X) CALL (*) { MATCH (n)-[:R]->(m) RETURN m } RETURN n.id AS i, m.id AS j",
         "MATCH (n:X) CALL { WITH n MATCH (n)-[:R]->(m) RETURN m } RETURN n.id AS i, m.id AS j"),
        ("MATCH (a:X)-[r:R]->(b) CALL (*) { MATCH (b)-[:S]->(m) RETURN m } RETURN a.id AS i, m.id AS j",
         "MATCH (a:X)-[r:R]->(b) CALL { WITH a, r, b MATCH (b)-[:S]->(m) RETURN m } RETURN a.id AS i, m.id AS j"),
        ("MATCH (n:X) WITH n, 1 AS k CALL (*) { MATCH (n)-[:R]->(m) RETURN m } RETURN n.id AS i, m.id AS j, k",
         "MATCH (n:X) WITH n, 1 AS k CALL { WITH n, k MATCH (n)-[:R]->(m) RETURN m } RETURN n.id AS i, m.id AS j, k"),
        ("UNWIND [1, 2] AS x CALL (x) { RETURN x * 2 AS y } RETURN x, y",
         "UNWIND [1, 2] AS x CALL { WITH x RETURN x * 2 AS y } RETURN x, y"),
        ("MATCH (n:X) CALL (n) { SET n.seen = true }", "MATCH (n:X) CALL { WITH n SET n.seen = true }"),
        ("MATCH (n:X) CALL (n) { SET n.seen = true, n.k = 2 } RETURN n.id AS i",
         "MATCH (n:X) CALL { WITH n SET n.seen = true, n.k = 2 } RETURN n.id AS i"),
        ("MATCH (n:X) CALL (n) { WITH n MATCH (n)-[:R]->(m) RETURN m } RETURN n.id AS i, m.id AS j",
         "MATCH (n:X) CALL { WITH n MATCH (n)-[:R]->(m) RETURN m } RETURN n.id AS i, m.id AS j"),
    ],
)
def test_a_scoped_call_imports_the_variables_it_names(scoped, old):
    assert _sql(scoped) == _sql(old)


def test_the_parenthesis_of_a_scoped_call_is_not_a_procedure_call():
    assert _sql("CALL db.labels()") == _sql("CALL db.labels()")
    assert _sql("MATCH (n:X) CALL { MATCH (m:Y) RETURN count(m) AS c } RETURN c")


@pytest.mark.parametrize("q, message", [
    ("MATCH (n:X), (m:Y) CALL (n) { MATCH (n)-[:R]->(k) WHERE k.a = m.a RETURN k } RETURN k",
     "UndefinedVariable: Variable `m` is not imported by the CALL"),
    ("MATCH (n:X), (m:Y) CALL (n) { RETURN m.a AS v } RETURN v", "UndefinedVariable: Variable `m` is not imported by the CALL"),
    ("MATCH (n:X) CALL (zz) { RETURN 1 AS v } RETURN v", "UndefinedVariable: Variable `zz` is not defined before the CALL"),
    ("CALL (*) { RETURN 1 AS v } RETURN v", None),
])
def test_a_scoped_call_reads_only_what_it_imports(q, message):
    if message is None:
        assert _sql(q)
        return
    with pytest.raises(SyntaxError, match=message):
        _translate(q)


@pytest.mark.parametrize("q", ["MATCH (n:X) CALL (n { RETURN 1 AS v } RETURN v",
                               "MATCH (n:X) CALL (n,) { RETURN 1 AS v } RETURN v",
                               "MATCH (n:X) CALL (1) { RETURN 1 AS v } RETURN v",
                               "MATCH (n:X) CALL (*, n) { RETURN 1 AS v } RETURN v",
                               "MATCH (n:X) CALL (n.a) { RETURN 1 AS v } RETURN v",
                               "MATCH (n:X) CALL (n) RETURN n"])
def test_a_malformed_scoped_call_is_a_parse_error(q):
    with pytest.raises(CypherParseError):
        parse_query(q)


# --- 9. quantified relationships: ->+  ->*  ->?  ->{m,n} ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "quantified, hops",
    [
        ("MATCH (a:X)-[:R]->+(b) RETURN b.id AS i", "MATCH (a:X)-[:R*1..]->(b) RETURN b.id AS i"),
        ("MATCH (a:X)-[:R]->*(b) RETURN b.id AS i", "MATCH (a:X)-[:R*0..]->(b) RETURN b.id AS i"),
        ("MATCH (a:X)-[:R]->?(b) RETURN b.id AS i", "MATCH (a:X)-[:R*0..1]->(b) RETURN b.id AS i"),
        ("MATCH (a:X)-[:R]->{2}(b) RETURN b.id AS i", "MATCH (a:X)-[:R*2]->(b) RETURN b.id AS i"),
        ("MATCH (a:X)-[:R]->{2,4}(b) RETURN b.id AS i", "MATCH (a:X)-[:R*2..4]->(b) RETURN b.id AS i"),
        ("MATCH (a:X)-[:R]->{2,}(b) RETURN b.id AS i", "MATCH (a:X)-[:R*2..]->(b) RETURN b.id AS i"),
        ("MATCH (a:X)-[:R]->{,3}(b) RETURN b.id AS i", "MATCH (a:X)-[:R*0..3]->(b) RETURN b.id AS i"),
        ("MATCH (a:X)-[:R]->{1,3}(b) RETURN b.id AS i", "MATCH (a:X)-[:R*1..3]->(b) RETURN b.id AS i"),
        ("MATCH (a:X)<-[:R]-{1,3}(b) RETURN b.id AS i", "MATCH (a:X)<-[:R*1..3]-(b) RETURN b.id AS i"),
        ("MATCH (a:X)-[:R]-+(b) RETURN b.id AS i", "MATCH (a:X)-[:R*1..]-(b) RETURN b.id AS i"),
        ("MATCH (a:X)-[:R]-{1,2}(b) RETURN b.id AS i", "MATCH (a:X)-[:R*1..2]-(b) RETURN b.id AS i"),
        ("MATCH (a:X)-[r:R]->+(b) RETURN b.id AS i, size(r) AS n", "MATCH (a:X)-[r:R*1..]->(b) RETURN b.id AS i, size(r) AS n"),
        ("MATCH (a:X)-[:R|S]->{2,3}(b) RETURN b.id AS i", "MATCH (a:X)-[:R|S*2..3]->(b) RETURN b.id AS i"),
        ("MATCH (a:X)-[]->{1,2}(b) RETURN b.id AS i", "MATCH (a:X)-[*1..2]->(b) RETURN b.id AS i"),
        ("MATCH (a:X {id: 'a'})-[:R]->{1,2}(b:Y WHERE b.v > 1) RETURN b.id AS i",
         "MATCH (a:X {id: 'a'})-[:R*1..2]->(b:Y) WHERE b.v > 1 RETURN b.id AS i"),
    ],
)
def test_a_quantified_relationship_is_the_variable_length_hop_it_spells(quantified, hops):
    assert _sql(quantified) == _sql(hops)


def test_a_quantifier_that_makes_an_empty_interval_matches_nothing_as_a_star_range_does():
    assert _sql("MATCH (a:X)-[:R]->{3,1}(b) RETURN b.id AS i") == _sql("MATCH (a:X)-[:R*3..1]->(b) RETURN b.id AS i")


@pytest.mark.parametrize("q, message", [
    ("MATCH (a)-[:R*1..2]->+(b) RETURN b", "A relationship takes a quantifier or a `\\*` range, not both"),
    # a parenthesised path pattern is answered in 4.8.0 (tests/unit/test_480_cypher_path_groups.py); a form that is
    # not one of its shapes is still refused by name
    ("MATCH (s) ((a)-[:R]->(m)-[:S]->(b))+ (t) RETURN t", "UnsupportedFeature: parenthesised path pattern"),
    ("MATCH (a)-[:R]->{1,2}{3}(b) RETURN b", "Expected"),
])
def test_a_quantifier_ivg_cannot_answer_is_a_named_error(q, message):
    with pytest.raises(CypherParseError, match=message):
        parse_query(q)


@pytest.mark.parametrize("q", ["MATCH (a)-[:R]->{}(b) RETURN b", "MATCH (a)-[:R]->{a}(b) RETURN b",
                               "MATCH (a)-[:R]->{1,2(b) RETURN b", "MATCH (a)-[:R]->{1,2,3}(b) RETURN b",
                               "MATCH (a)-[:R]->+ RETURN a"])
def test_a_malformed_quantifier_is_a_parse_error(q):
    with pytest.raises(CypherParseError):
        parse_query(q)


def test_a_plus_after_a_relationship_is_still_not_an_operator_on_the_pattern():
    assert _sql("MATCH (a:X)-[:R]->(b) RETURN a.id + 1 AS i, b.id AS j")
    assert _sql("MATCH (a:X)-[:R*]->(b) RETURN a.id AS i")


# --- 10. a function named with three or more parts ----------------------------------------------------------------------


def test_a_function_name_of_three_parts_parses_and_is_refused_by_name():
    # IRIS answers SQLCODE -359 for a three-part SQL function name, so IVG says so before it asks
    with pytest.raises(SyntaxError, match=r"UnsupportedFunction: a\.b\.c\(\).*three or more parts"):
        _translate("RETURN a.b.c(1) AS v")


def test_a_function_name_of_two_parts_still_goes_to_sql_as_schema_dot_name():
    assert "FOO.BAR(" in _sql("RETURN foo.bar(1) AS v").upper()


# --- 10. exists(pattern), FOREACH variable in a SET value, OPTIONAL CALL of a procedure ------------------------------------


@pytest.mark.parametrize("neg", ["", "NOT "])
def test_exists_of_a_pattern_is_the_pattern_predicate(neg):
    assert _sql(f"MATCH (p:P) WHERE {neg}exists((p)-[:R]->()) RETURN p.id AS i") == _sql(
        f"MATCH (p:P) WHERE {neg}(p)-[:R]->() RETURN p.id AS i"
    )


def test_exists_of_a_property_is_still_the_property_test():
    assert "EXISTS((SELECT val FROM" in _sql("MATCH (p:P) WHERE exists(p.x) RETURN p.id AS i")


def test_exists_of_a_pattern_is_still_refused_where_a_pattern_expression_is():
    with pytest.raises(SyntaxError, match="Pattern expression is not allowed"):
        _translate("MATCH (p:P) RETURN exists((p)-[:R]->()) AS e")


@pytest.mark.parametrize("body", ["SET n.v = x", "SET n.v = x + 1", "SET n.v = 1 + x"])
def test_a_foreach_variable_is_the_element_in_a_set_value(body):
    r = _translate(f"MATCH (n:X) FOREACH (x IN [1, 2] | {body})")
    assert r.sql


def test_a_foreach_variable_is_still_undefined_outside_its_body():
    with pytest.raises(SyntaxError, match="UndefinedVariable: Variable `x` not defined"):
        _translate("MATCH (n:X) FOREACH (x IN [1, 2] | SET n.v = 1) SET n.w = x")


@pytest.mark.parametrize("q", [
    "OPTIONAL CALL db.labels() YIELD label RETURN label",
    "MATCH (a) OPTIONAL CALL db.labels() YIELD label RETURN label",
])
def test_optional_call_of_an_engine_procedure_is_a_named_refusal(q):
    # an IVG procedure's OPTIONAL CALL is taken (tests/unit/test_480_cypher_paths.py); the engine's db.* is not joined
    with pytest.raises(SyntaxError, match="UnsupportedFeature: OPTIONAL CALL db.labels"):
        _translate(q)


def test_optional_before_a_call_subquery_is_still_taken():
    assert parse_query("MATCH (a) OPTIONAL CALL { MATCH (b) RETURN b } RETURN a")
