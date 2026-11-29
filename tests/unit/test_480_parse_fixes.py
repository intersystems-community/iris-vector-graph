"""Cypher that real applications write and IVG 4.7.2 refused to parse (4.8.0, the grammar hunt).

One section per root cause (the ids are those of scripts/dev/cypher_grammar_gaps.json). Each section holds the
construct in several positions, and a near miss that must keep failing with the same clean error. No database is
used: parse and translate only; tests/e2e/test_480_parse_e2e.py runs the same constructs against one.
"""

import pytest

from iris_vector_graph.cypher import ast
from iris_vector_graph.cypher.lexer import Lexer, TokenType
from iris_vector_graph.cypher.parser import CypherParseError, parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _translate(query, params=None):
    return translate_to_sql(parse_query(query), dict(params or {}))


def _sql(query, params=None):
    r = _translate(query, params)
    return r.sql if isinstance(r.sql, str) else "\n".join(r.sql)


def _bound(query, params=None):
    """Every value the statement binds, flattened (the property key names a query reads or writes are among them)."""
    r = _translate(query, params)
    out = []

    def walk(v):
        if isinstance(v, (list, tuple)):
            for x in v:
                walk(x)
        else:
            out.append(v)

    walk(r.parameters)
    return out


# ---------------------------------------------------------------------------------------------------------------------
# keyword-after-dot: openCypher takes any word as a property key after a dot (<property name> is an <identifier>, and
# an <identifier> holds the reserved words; the TCK reads `n.end`-like keys in Match, Return and Set scenarios).

#: words that are keyword tokens in IVG's lexer
KEYWORDS = [
    "match", "with", "where", "return", "order", "by", "limit", "skip", "asc", "desc", "distinct", "as", "and", "or",
    "xor", "not", "true", "false", "null", "in", "is", "starts", "contains", "ends", "unwind", "case", "when", "then",
    "else", "end", "union", "all", "create", "merge", "delete", "set", "remove", "on", "detach", "call", "yield",
    "transactions", "rows", "foreach",
]


@pytest.mark.parametrize("word", KEYWORDS)
def test_keyword_is_a_property_key_after_a_dot(word):
    assert word.upper() in TokenType.__members__, "the list holds keyword tokens only"
    assert word in _bound(f"MATCH (n:L) RETURN n.{word}")
    assert word in _bound(f"MATCH (n:L) WHERE n.{word} = 1 RETURN n.name")


@pytest.mark.parametrize("word", ["end", "order", "limit", "match", "in", "null", "STARTS", "Ends", "Where"])
def test_keyword_property_in_every_position(word):
    for query in (
        f"MATCH (n:L) SET n.{word} = 1 RETURN n.{word}",
        f"MATCH (n:L) SET n.{word} = n.{word} + 1",
        f"MATCH (n:L) SET n.{word} += 1",
        f"MATCH (n:L) REMOVE n.{word}",
        f"MATCH (n:L) RETURN n.{word} AS v ORDER BY n.{word}",
        f"MATCH (n:L) RETURN count(n.{word}), collect(n.{word})",
        f"MATCH (n:L) WITH n.{word} AS v RETURN v",
        f"MATCH (n:L) RETURN n {{.{word}}} AS m",
        f"MATCH (n:L) RETURN n.{word}.sub",
        f"MATCH (n:L {{{word}: 1}}) RETURN n.{word}",
        f"MATCH (n:L)-[r:T]->(m) RETURN r.{word}, m.{word}",
        f"MATCH (n:L)-[r:T]->(m) SET r.{word} = 2",
        f"RETURN {{a: 1}}.{word}",
        f"RETURN properties({{a: 1}}).{word}",
        f"MATCH (n:L) RETURN size(n.{word})",
        f"UNWIND [{{{word}: 1}}] AS row RETURN row.{word}",
    ):
        _translate(query)  # raises on a refusal


def test_keyword_property_is_stored_and_read_under_its_own_spelling():
    assert "end" in _bound("MATCH (n:L) SET n.end = 1 RETURN n.end")
    assert _bound("MATCH (n:L) SET n.Order = 1 RETURN n.Order").count("Order") >= 1


def test_keyword_property_keeps_its_ast_shape():
    ret = parse_query("MATCH (n) RETURN n.end").return_clause
    item = ret.items[0].expression
    assert isinstance(item, ast.PropertyReference)
    assert (item.variable, item.property_name) == ("n", "end")
    ret = parse_query("MATCH (n) RETURN n.a.end").return_clause
    item = ret.items[0].expression
    assert isinstance(item, ast.PropertyAccessExpression) and item.property_name == "end"
    assert item.expression.property_name == "a"


def test_keyword_property_before_a_with_clause():
    # `.ends` is a property; the WITH after it is a clause, not the second half of ENDS WITH
    ast_ = parse_query("MATCH (n) WHERE n.ends WITH n RETURN n")
    assert ast_ is not None
    ast_ = parse_query("MATCH (n) WHERE n.starts WITH n RETURN n")
    assert ast_ is not None


def test_ends_with_and_starts_with_still_work_beside_a_keyword_property():
    sql = _sql("MATCH (n) WHERE n.end ENDS WITH 'x' AND n.start STARTS WITH 'y' RETURN n.starts")
    assert "LIKE" in sql.upper() or "%" in sql


@pytest.mark.parametrize("word", ["eof", "parameter", "string_literal", "integer_literal", "float_literal", "with_kw"])
def test_names_that_are_token_kinds_are_plain_identifiers(word):
    # the lexer looked every name up in TokenType, so `eof` ended the query and `parameter` became a parameter
    toks = Lexer(f"n.{word}").tokens
    assert [t.kind for t in toks] == [TokenType.IDENTIFIER, TokenType.DOT, TokenType.IDENTIFIER, TokenType.EOF]
    assert _bound(f"MATCH (n) RETURN n.{word}") == [word]
    _translate(f"MATCH ({word}) RETURN {word}")


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n) RETURN n.",
        "MATCH (n) RETURN n.'x'",
        "MATCH (n) RETURN n.$p",
        "MATCH (n) RETURN n..a",
        "MATCH (n) RETURN n.(a)",
        "MATCH (n) SET n. = 1",
        "MATCH (n) RETURN n {.} AS m",
    ],
)
def test_a_dot_without_a_word_is_still_a_syntax_error(query):
    with pytest.raises(CypherParseError, match="Expected IDENTIFIER|Expected EOF"):
        parse_query(query)


@pytest.mark.parametrize("word", ["order", "end", "match", "where"])
def test_a_reserved_word_is_still_not_a_variable_name(word):
    with pytest.raises(CypherParseError, match=r"Expected \)"):
        parse_query(f"MATCH ({word}) RETURN {word}")


def test_slice_ranges_are_not_property_lookups():
    for query in ("RETURN [1, 2, 3][1..2]", "RETURN [1, 2, 3][..2]", "RETURN [1, 2, 3][1..]", "RETURN [1, 2, 3][..]"):
        parse_query(query)


# ---------------------------------------------------------------------------------------------------------------------
# map-projection: `n {.*}`, `n {.a, b: 1}`, `n {x}` (openCypher: <map projection element> is a literal map field, a
# field selector, a variable selector or the all-fields selector)


def _projection(query):
    ret = parse_query(query).return_clause
    proj = ret.items[0].expression
    assert isinstance(proj, ast.MapProjection), proj
    return proj


def test_map_projection_elements_parse_to_their_kinds():
    proj = _projection("MATCH (n) WITH 1 AS x RETURN n {.a, .*, b: 1 + 1, x, .end, end: 'k'}")
    assert proj.variable == "n"
    kinds = [(k, type(v).__name__) for k, v in proj.keys]
    assert kinds == [
        (".a", "NoneType"),
        (".*", "NoneType"),
        ("b", "FunctionCall"),
        ("x", "Variable"),
        (".end", "NoneType"),
        ("end", "Literal"),
    ]


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n) RETURN n {.*}",
        "MATCH (n) RETURN n {.a, b: 1}",
        "MATCH (n) RETURN n {.a, b: n.a + 1, c: [1, 2], d: {e: 1}} AS m",
        "MATCH (n) RETURN n {}",
        "MATCH (n) RETURN n {.*, b: 1} AS m, count(*) AS c",
        "MATCH (n) WITH n {.*} AS m RETURN m.a",
        "MATCH (n) WITH n {.a, extra: 1} AS m RETURN m.extra",
        "MATCH (n) RETURN [x IN [1, 2] | n {.a, k: x}]",
        "MATCH (n)-[r]->(m) RETURN r {.*}, m {.*, rel: 1}",
        "MATCH (n)-[r]->(m) RETURN r {.w, k: 2}",
        "MATCH (n) RETURN n {.a, k: $p} AS m",
        "MATCH (n) WITH n, 1 AS x RETURN n {.a, x}",
        "MATCH (n) RETURN n {.a,} AS m",
    ],
)
def test_map_projection_translates(query):
    _translate(query, {"p": 3})


def test_star_reads_every_property_and_later_entries_follow_it():
    sql = _sql("MATCH (n:L) RETURN n {.*, b: 1} AS m")
    assert "CY_PROPS_MAP(n0.node_id" in sql
    assert sql.index("CY_PROPS_MAP") < sql.index("'b'")
    assert "TRIM(TRAILING ','" in sql


def test_a_key_value_entry_is_spelled_as_a_map_literal_spells_it():
    sql = _sql("MATCH (n:L) RETURN n {.a, b: 'text', c: 7} AS m")
    assert "'\"'||'b'||'\":\"'||'text'||'\"'" in sql
    assert "'\"'||'c'||'\":'||CAST(7 AS" in sql
    assert _bound("MATCH (n:L) RETURN n {.a, b: 'text', c: 7} AS m") == ["L", "a"]


def test_a_variable_selector_is_the_variable_not_a_property():
    sql = _sql("MATCH (n:L) WITH n, 5 AS x RETURN n {x} AS m")
    assert "'x'" in sql and "Stage1.x" in sql
    # the property `x` is not read from the graph: no property key is bound
    assert "x" not in _bound("MATCH (n:L) WITH n, 5 AS x RETURN n {x} AS m")


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n) RETURN n {1}",
        "MATCH (n) RETURN n {'a'}",
        "MATCH (n) RETURN n {.a b}",
        "MATCH (n) RETURN n {a:}",
        "MATCH (n) RETURN n {.}",
        "MATCH (n) RETURN n {.a",
    ],
)
def test_a_malformed_projection_is_still_a_syntax_error(query):
    with pytest.raises(CypherParseError):
        parse_query(query)
