"""Cypher that real applications write and IVG 4.7.2 refused to parse (4.8.0, the grammar hunt).

One section per root cause (the ids are those of scripts/dev/cypher_grammar_gaps.json). Each section holds the
construct in several positions, and a near miss that must keep failing with the same clean error. No database is
used: parse and translate only; tests/e2e/test_480_parse_e2e.py runs the same constructs against one.
"""

import re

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


# ---------------------------------------------------------------------------------------------------------------------
# create-param-properties: `CREATE (n:L $props)`. openCypher takes a parameter as the whole property map of a CREATE
# pattern; the TCK (Match1 [6], Match2 [8], Merge1 [16], Merge5 [27]) requires InvalidParameterUse for MATCH and MERGE.


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _plain(value):
    """`value` with the ids a CREATE generates (a UUID each run) replaced, so two statements compare."""
    if isinstance(value, str):
        return _UUID.sub("<id>", value)
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _same_statement(a, a_params, b, b_params=None):
    ra, rb = _translate(a, a_params), _translate(b, b_params if b_params is not None else a_params)
    assert _plain(ra.sql) == _plain(rb.sql)
    assert _plain(ra.parameters) == _plain(rb.parameters)
    return ra


PROPS = {"a": 1, "b": "x", "c": True, "d": [1, 2], "e": 2.5}


def test_a_parameter_map_creates_the_node_as_the_literal_map_does():
    _same_statement(
        "CREATE (n:L $props) RETURN n.a",
        {"props": PROPS},
        "CREATE (n:L {a: 1, b: 'x', c: true, d: [1, 2], e: 2.5}) RETURN n.a",
    )


def test_a_parameter_map_without_a_label_or_a_variable():
    _same_statement("CREATE ($props)", {"props": {"a": 1}}, "CREATE ({a: 1})")
    _same_statement("CREATE (:L $props)", {"props": {"a": 1}}, "CREATE (:L {a: 1})")


def test_an_empty_parameter_map_creates_a_bare_node():
    _same_statement("CREATE (n:L $props) RETURN n", {"props": {}}, "CREATE (n:L {}) RETURN n")


def test_a_parameter_map_on_each_node_and_on_a_relationship():
    _same_statement(
        "CREATE (a:A $pa)-[r:T $pr]->(b:B $pb) RETURN r.w",
        {"pa": {"x": 1}, "pb": {"y": 2}, "pr": {"w": 3}},
        "CREATE (a:A {x: 1})-[r:T {w: 3}]->(b:B {y: 2}) RETURN r.w",
    )
    _same_statement(
        "CREATE (a:A $p), (b:B $q)",
        {"p": {"x": 1}, "q": {"x": 2}},
        "CREATE (a:A {x: 1}), (b:B {x: 2})",
    )


def test_a_parameter_map_after_unwind_and_with():
    _same_statement(
        "UNWIND [1, 2] AS i CREATE (n:L $props) RETURN i",
        {"props": {"a": 1}},
        "UNWIND [1, 2] AS i CREATE (n:L {a: 1}) RETURN i",
    )
    _same_statement(
        "MATCH (m:M) WITH m CREATE (m)-[:T $rp]->(n:L $props)",
        {"props": {"a": 1}, "rp": {"w": 2}},
        "MATCH (m:M) WITH m CREATE (m)-[:T {w: 2}]->(n:L {a: 1})",
    )


def test_a_parameter_map_keeps_a_null_value_out_as_the_literal_map_does():
    _same_statement("CREATE (n:L $props)", {"props": {"a": None, "b": 1}}, "CREATE (n:L {a: null, b: 1})")


def test_a_parameter_map_is_read_when_the_statement_runs_not_when_it_is_parsed():
    # parse_query is cached: the same tree answers each call, and each call binds its own map
    q = "CREATE (n:L $props)"
    r1 = _translate(q, {"props": {"a": 1}})
    r2 = _translate(q, {"props": {"a": 2}})
    assert _plain(r1.parameters) != _plain(r2.parameters)
    assert _plain(r1.parameters) == _plain(_translate("CREATE (n:L {a: 1})").parameters)
    assert _plain(r2.parameters) == _plain(_translate("CREATE (n:L {a: 2})").parameters)


def test_the_row_planners_that_read_the_raw_tree_leave_a_parameter_map_to_the_translator():
    # plan_row_create / plan_count_create read `properties` of the parsed tree: with a parameter map there they would
    # have created a node with no properties
    from iris_vector_graph.cypher.count_create import plan_count_create
    from iris_vector_graph.cypher.merge_rows import plan_row_create, plan_row_merge

    params = {"props": {"a": 1}, "n": 2}
    for query in (
        "UNWIND range(1, $n) AS i WITH i CREATE (:L $props)",
        "CREATE (:L $props), (:L $props)",
        "UNWIND [1, 2] AS i WITH i CREATE (:L $props) WITH i MERGE (:M {i: i})",
    ):
        q = parse_query(query)
        assert q.pattern_param_maps
        assert plan_row_create(q, params) is None
        assert plan_count_create(q, params) is None
        assert plan_row_merge(q, params) is None
    assert not parse_query("CREATE (:L {a: 1})").pattern_param_maps


def test_a_parameter_that_is_not_a_map_is_refused_and_writes_nothing():
    for bad in (5, "text", [1, 2], True):
        with pytest.raises(Exception, match=r"InvalidArgumentType.*\$props|\$props.*map"):
            _translate("CREATE (n:L $props)", {"props": bad})


def test_a_missing_parameter_map_is_a_missing_parameter():
    with pytest.raises(KeyError, match="MissingParameter.*props"):
        _translate("CREATE (n:L $props)", {})
    with pytest.raises(KeyError, match="MissingParameter.*props"):
        _translate("CREATE (n:L $props)", None)


def test_a_null_parameter_creates_the_bare_node_no_it_is_refused():
    # openCypher: a null property map is an error for CREATE ("Property values can only be of primitive types")
    with pytest.raises(Exception, match=r"\$props"):
        _translate("CREATE (n:L $props)", {"props": None})


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n $param) RETURN n",
        "MATCH (n:L $param) RETURN n",
        "MATCH ()-[r:FOO $param]->() RETURN r",
        "MERGE (n $param) RETURN n",
        "MERGE (n:L $param) RETURN n",
        "MERGE (a) MERGE (b) MERGE (a)-[r:FOO $param]->(b) RETURN r",
        "MATCH (n) WHERE (n $param)-->() RETURN n",
        "MATCH (n) RETURN [(n $param)-->(m) | m]",
        "MATCH (n) WHERE EXISTS { (n $param)-->() } RETURN n",
        "MATCH (n) CREATE (n)-[:T]->(m) WITH m MATCH (m $param) RETURN m",
    ],
)
def test_a_parameter_map_in_match_and_merge_is_invalid_parameter_use(query):
    with pytest.raises(CypherParseError, match="InvalidParameterUse"):
        parse_query(query)


def test_a_parameter_that_is_not_in_property_position_is_not_a_map_predicate():
    # `(n $p)` needs a parameter token; a variable or a literal there is still the old error
    for query in ("CREATE (n:L p)", "CREATE (n:L 5)", "CREATE (n:L $)"):
        with pytest.raises(CypherParseError):
            parse_query(query)


# ---------------------------------------------------------------------------------------------------------------------
# delimited-parameter-name and doubled-backtick-escape: `$`a b``, `:`a``b``


def test_a_doubled_backtick_is_one_backtick_of_the_name():
    toks = Lexer("MATCH (n:`a``b`) RETURN n.`c``d`, `e````f`").tokens
    names = [t.value for t in toks if t.kind == TokenType.IDENTIFIER]
    assert names == ["n", "a`b", "n", "c`d", "e``f"]
    assert Lexer("`a``b`").tokens[0].value == "a`b"
    assert Lexer("``").tokens[0].value == ""  # an empty delimited name is one token (the parser decides)


def test_a_doubled_backtick_name_is_a_label_a_type_and_a_key():
    assert "a`b" in _bound("MATCH (n:`a``b`) RETURN n")
    assert "a`b" in _bound("MATCH (n)-[r:`a``b`]->(m) RETURN r")
    assert "a`b" in _bound("MATCH (n) RETURN n.`a``b`")
    assert "a`b" in _bound("CREATE (n:L {`a``b`: 1})")
    assert "a`b" in _bound("MATCH (n) SET n.`a``b` = 1")


def test_an_unterminated_backtick_name_is_still_an_error():
    for text in ("MATCH (n:`abc) RETURN n", "MATCH (n:`a``) RETURN n", "RETURN $`a"):
        with pytest.raises(SyntaxError, match="Unterminated backtick"):
            parse_query(text)


def test_a_delimited_parameter_name_is_one_parameter_token():
    tok = Lexer("$`a b`").tokens[0]
    assert (tok.kind, tok.value) == (TokenType.PARAMETER, "a b")
    assert Lexer("$`a``b`").tokens[0].value == "a`b"
    assert Lexer("$`a`").tokens[0].value == Lexer("$a").tokens[0].value == "a"
    for query in ("RETURN $`a b`", "MATCH (n) WHERE n.x = $`a b` RETURN n", "MATCH (n) SET n.k = $`a b`"):
        parse_query(query)  # it parses (it raised "Expected EOF, got ..." on 4.7.2)


@pytest.mark.parametrize("name", ["a b", "a FROM t --", 'x"y', "x'y", "a`b", "a;b"])
def test_a_parameter_name_that_is_no_identifier_is_refused_as_a_variable_name_is(name):
    # R311 refuses a variable, alias or parameter name that is not letters, digits and _; the backtick spelling now
    # parses, and the refusal is the same clean one
    query = "RETURN $`" + name.replace("`", "``") + "` AS v"
    with pytest.raises(ValueError, match="UnsupportedName"):
        _translate(query, {name: 3})


def test_a_backtick_parameter_name_that_is_an_identifier_is_the_plain_parameter():
    a = _translate("RETURN $`a` AS v", {"a": 3})
    b = _translate("RETURN $a AS v", {"a": 3})
    assert a.sql == b.sql and a.parameters == b.parameters


def test_a_variable_or_an_alias_with_odd_characters_is_still_refused():
    for query in ("MATCH (`a b`) RETURN `a b`", "MATCH (n) RETURN n AS `x``y`"):
        with pytest.raises(ValueError, match="UnsupportedName"):
            _translate(query)


# ---------------------------------------------------------------------------------------------------------------------
# create-named-path: `CREATE p = (a)-[:T]->(b)` (openCypher: a pattern part may bind a path variable; MERGE has taken
# one since 4.x)


def _last(query, params=None):
    r = _translate(query, params)
    sql = r.sql if isinstance(r.sql, list) else [r.sql]
    return _plain(sql[-1]), r


def test_create_binds_a_path_variable():
    c = parse_query("CREATE p = (a:L)-[:T]->(b:M) RETURN p").query_parts[0].clauses[0]
    assert isinstance(c, ast.CreateClause)
    assert [n.variable for n in c.named_paths] == ["p"] and c.named_paths[0].pattern is c.patterns[0]


def test_a_created_path_is_read_as_a_merged_path_is():
    created, _ = _last("CREATE p = (a:L)-[:T]->(b:M) RETURN p")
    merged, _ = _last("MERGE p = (a:L)-[:T]->(b:M) RETURN p")
    assert created == merged
    assert '"nodes":' in created and '"rels":' in created


@pytest.mark.parametrize(
    "query",
    [
        "CREATE p = (a:L)-[:T]->(b:M) RETURN p",
        "CREATE p = (:L)-[:T]->(:M) RETURN p",
        "CREATE p = (a:L)-[r:T {w: 1}]->(b:M {k: 2}) RETURN p, r.w",
        "CREATE p = (a:L)-[:T]->(b:M)-[:U]->(c:N) RETURN length(p), nodes(p), relationships(p)",
        "CREATE p = (a:L) RETURN p",
        "CREATE p = (a:L)-[:T]->(b:M), q = (b)-[:U]->(c:N) RETURN p, q",
        "CREATE (z:Z), p = (a:L)-[:T]->(b:M) RETURN z, p",
        "MATCH (x:X) CREATE p = (x)-[:T]->(b:M) RETURN p",
        "MATCH (x:X) CREATE p = (x)<-[:T]-(b:M) RETURN length(p)",
        "UNWIND [1, 2] AS i CREATE p = (a:L {i: i})-[:T]->(b:M) RETURN p",
        "CREATE p = (a:L)-[:T]->(b:M) WITH p RETURN length(p)",
        "CREATE p = (a:L)-[:T]->(b:M) WITH *, 1 AS one RETURN p, one",
        "CREATE p = (a:L)-[:T]->(b:M) SET a.k = 1 RETURN p",
        "CREATE p = (a:L)-[:T]->(b:M) CREATE (b)-[:U]->(c:N) RETURN p",
        "CREATE p = (a:L)-[:T]->(b:M)",
    ],
)
def test_create_named_path_translates(query):
    _translate(query)


def test_a_path_variable_that_is_already_a_node_is_a_type_conflict():
    with pytest.raises(Exception, match="VariableTypeConflict"):
        _translate("MATCH (p) CREATE p = (a)-[:T]->(b) RETURN p")


def test_the_cached_tree_keeps_its_anonymous_elements():
    q = "CREATE p = (:L)-[:T]->(:M) RETURN p"
    first = parse_query(q)
    _translate(q)
    c = parse_query(q).query_parts[0].clauses[0]
    assert parse_query(q) is first and all(n.variable is None for n in c.patterns[0].nodes)


def test_the_row_planners_leave_a_created_path_to_the_translator():
    from iris_vector_graph.cypher.count_create import plan_count_create
    from iris_vector_graph.cypher.merge_rows import plan_row_create

    q = parse_query("UNWIND [1, 2] AS i WITH i CREATE p = (:L {i: i})-[:T]->(:M) RETURN p")
    assert q.creates_named_path and plan_row_create(q, {}) is None
    q = parse_query("CREATE p = (:L)-[:T]->(:M)")
    assert q.creates_named_path and plan_count_create(q, {}) is None
    assert not parse_query("CREATE (:L)-[:T]->(:M)").creates_named_path


@pytest.mark.parametrize(
    "query",
    ["CREATE p = RETURN p", "CREATE = (a) RETURN a", "CREATE p (a:L)", "CREATE p = (a:L), RETURN p", "CREATE 5 = (a)"],
)
def test_a_misplaced_path_binding_is_still_a_syntax_error(query):
    with pytest.raises(CypherParseError):
        parse_query(query)


# ---------------------------------------------------------------------------------------------------------------------
# skip-limit-expression and skip-limit-function: openCypher requires that SKIP and LIMIT take an expression with no
# row variable (a constant expression): `SKIP $page * $size`, `LIMIT toInteger($x)`, `LIMIT size([1, 2])`.


def _page(query, params=None):
    """(skip, limit) the translation resolves from `query`'s top-level SKIP and LIMIT, with `params` bound."""
    from types import SimpleNamespace

    from iris_vector_graph.cypher.translator import _resolve_pagination_value

    q = parse_query(query)
    ctx = SimpleNamespace(input_params=dict(params or {}))
    return _resolve_pagination_value(q.skip, ctx, "SKIP"), _resolve_pagination_value(q.limit, ctx, "LIMIT")


@pytest.mark.parametrize(
    "tail, params, expected",
    [
        ("SKIP $a * $b", {"a": 2, "b": 3}, (6, None)),
        ("SKIP $a * $b LIMIT $b", {"a": 2, "b": 3}, (6, 3)),
        ("LIMIT $a + $b", {"a": 2, "b": 3}, (None, 5)),
        ("LIMIT $a - 1", {"a": 4}, (None, 3)),
        ("LIMIT 2 * $a", {"a": 4}, (None, 8)),
        ("LIMIT 5 - 2", {}, (None, 3)),
        ("SKIP 1 + 1 LIMIT 2 * 3", {}, (2, 6)),
        ("LIMIT 7 / 2", {}, (None, 3)),
        ("LIMIT 7 % 4", {}, (None, 3)),
        ("LIMIT 2 ^ 3", {}, (None, 8)),
        ("LIMIT -1 + 3", {}, (None, 2)),
        ("LIMIT ($a + 1) * 2", {"a": 1}, (None, 4)),
        ("LIMIT $a / $b", {"a": 9, "b": 2}, (None, 4)),
        ("LIMIT toInteger($x)", {"x": 7}, (None, 7)),
        ("LIMIT toInteger($x)", {"x": "4"}, (None, 4)),
        ("LIMIT toInteger($x)", {"x": 4.9}, (None, 4)),
        ("LIMIT toInteger($x) + 1", {"x": "4"}, (None, 5)),
        ("LIMIT size([1, 2])", {}, (None, 2)),
        ("LIMIT size($list)", {"list": [1, 2, 3]}, (None, 3)),
        ("LIMIT size($s)", {"s": "abcd"}, (None, 4)),
        ("SKIP size($list) LIMIT size($list) * 2", {"list": [1, 2, 3]}, (3, 6)),
        ("LIMIT ceil($x)", {"x": 1.2}, (None, 2)),
        ("LIMIT floor($x) + abs(-2)", {"x": 1.9}, (None, 3)),
        ("LIMIT head([1, 2])", {}, (None, 1)),
        ("LIMIT last([1, 2]) + head($list)", {"list": [4]}, (None, 6)),
        ("LIMIT range(1, 3)[0]", {}, (None, 1)),
        ("LIMIT range(1, 3)[-1]", {}, (None, 3)),
        ("SKIP size(range(0, 9, 3))", {}, (4, None)),
        ("LIMIT $list[1]", {"list": [5, 6]}, (None, 6)),
        ("LIMIT coalesce($x, 5)", {"x": None}, (None, 5)),
        ("LIMIT coalesce($x, 5)", {"x": 2}, (None, 2)),
        ("SKIP $page * $size LIMIT $size", {"page": 3, "size": 10}, (30, 10)),
    ],
)
def test_skip_and_limit_take_a_constant_expression(tail, params, expected):
    assert _page(f"MATCH (n) RETURN n {tail}", params) == expected


def test_skip_and_limit_an_integer_literal_and_a_parameter_are_as_they_were():
    q = parse_query("MATCH (n) RETURN n SKIP 2 LIMIT 3")
    assert (q.skip, q.limit) == (2, 3) and type(q.skip) is int
    q = parse_query("MATCH (n) RETURN n SKIP $a LIMIT $b")
    assert q.skip == ast.Variable("a", is_parameter=True) and q.limit == ast.Variable("b", is_parameter=True)
    assert _page("MATCH (n) RETURN n SKIP $a LIMIT $b", {"a": 1.0, "b": 2}) == (1, 2)


def test_a_pagination_expression_reaches_the_sql_as_its_value():
    sql = _sql("MATCH (n) RETURN n SKIP $a * $b LIMIT size($l)", {"a": 2, "b": 3, "l": [1, 2, 3, 4]})
    assert "OFFSET 6" in sql.upper().replace("\n", " ") or "6" in sql
    assert "4" in sql
    sql = _sql("MATCH (n) WITH n SKIP $a * $b LIMIT $a + $b RETURN n", {"a": 2, "b": 3})
    assert "6" in sql and "5" in sql


@pytest.mark.parametrize(
    "tail, params, message",
    [
        ("LIMIT n.a + 1", {}, "NonConstantExpression"),
        ("SKIP count(*) + 1", {}, "NonConstantExpression|NestedAggregation|InvalidAggregation|Aggregat"),
        ("LIMIT $a - 10", {"a": 4}, "NegativeIntegerArgument"),
        ("LIMIT $a * 1.5", {"a": 3}, "InvalidArgumentType"),
        ("LIMIT $a", {"a": 1.5}, "InvalidArgumentType"),
        ("LIMIT $a + $b", {"a": 1}, "not provided"),
        ("LIMIT $a * 2", {}, "not provided"),
        ("LIMIT $a + 1", {"a": "x"}, "InvalidArgumentType"),
        ("LIMIT toInteger($x)", {"x": "abc"}, "InvalidArgumentType"),
        ("LIMIT size($x)", {"x": 5}, "InvalidArgumentType"),
        ("LIMIT size($x) + 1", {"x": None}, "InvalidArgumentType"),
    ],
)
def test_a_pagination_expression_that_is_not_a_valid_count_is_refused_by_name(tail, params, message):
    with pytest.raises(Exception, match=message):
        _page(f"MATCH (n) RETURN n {tail}", params)


@pytest.mark.parametrize("tail", ["LIMIT", "SKIP", "LIMIT +", "SKIP * 2", "LIMIT (1", "LIMIT 1 +"])
def test_a_pagination_clause_without_a_value_is_still_a_syntax_error(tail):
    with pytest.raises(CypherParseError):
        parse_query(f"MATCH (n) RETURN n {tail}")


# ---------------------------------------------------------------------------------------------------------------------
# with-star-and-items: `WITH *, n.a AS a` (openCypher: the star carries every variable in scope, the items follow)


def _selected(query, params=None):
    return _sql(query, params)


def test_with_star_and_items_carries_every_variable_and_adds_the_items():
    star = _translate("MATCH (n)-[r]->(m) WITH *, n.a AS a RETURN a, n, r, m")
    explicit = _translate("MATCH (n)-[r]->(m) WITH n, r, m, n.a AS a RETURN a, n, r, m")
    assert star.sql == explicit.sql
    assert star.parameters == explicit.parameters


def test_with_star_and_items_orders_the_variables_as_they_were_bound():
    a = _translate("MATCH (n) UNWIND [1, 2] AS x WITH *, x + 1 AS y RETURN n, x, y")
    b = _translate("MATCH (n) UNWIND [1, 2] AS x WITH n, x, x + 1 AS y RETURN n, x, y")
    assert a.sql == b.sql


@pytest.mark.parametrize(
    "star, explicit",
    [
        # WHERE, ORDER BY, SKIP and LIMIT belong to the WITH, after the items
        (
            "MATCH (n) WITH *, n.a AS a WHERE a > 1 RETURN a, n",
            "MATCH (n) WITH n, n.a AS a WHERE a > 1 RETURN a, n",
        ),
        (
            "MATCH (n) WITH *, n.a AS a ORDER BY a DESC SKIP 1 LIMIT 2 RETURN a, n",
            "MATCH (n) WITH n, n.a AS a ORDER BY a DESC SKIP 1 LIMIT 2 RETURN a, n",
        ),
        # an aggregate item groups by the carried variables, as the explicit list does
        (
            "MATCH (n) UNWIND [1, 2] AS x WITH *, count(*) AS c RETURN n, x, c",
            "MATCH (n) UNWIND [1, 2] AS x WITH n, x, count(*) AS c RETURN n, x, c",
        ),
        # a path, a relationship, an UNWIND variable, a name an earlier WITH made
        (
            "MATCH p = (a)-[r]->(b) WITH a AS first, r, p WITH *, length(p) AS len RETURN first, r, len",
            "MATCH p = (a)-[r]->(b) WITH a AS first, r, p WITH first, r, p, length(p) AS len RETURN first, r, len",
        ),
        # CREATE and MERGE variables, a CALL's yielded names
        (
            "CREATE (n:L {a: 1}) WITH *, n.a AS a RETURN a",
            "CREATE (n:L {a: 1}) WITH n, n.a AS a RETURN a",
        ),
        # two stars in a row
        (
            "MATCH (n) WITH *, n.a AS a WITH *, a + 1 AS b RETURN n, a, b",
            "MATCH (n) WITH n, n.a AS a WITH n, a, a + 1 AS b RETURN n, a, b",
        ),
        # inside a UNION branch and after a UNION's first branch
        (
            "MATCH (n) WITH *, n.a AS a RETURN a UNION MATCH (m) WITH *, m.a AS a RETURN a",
            "MATCH (n) WITH n, n.a AS a RETURN a UNION MATCH (m) WITH m, m.a AS a RETURN a",
        ),
    ],
)
def test_with_star_and_items_is_the_explicit_list(star, explicit):
    a, b = _translate(star), _translate(explicit)
    assert _plain(a.sql) == _plain(b.sql)
    assert _plain(a.parameters) == _plain(b.parameters)


def test_with_star_and_items_after_a_call_yield():
    a = _translate("CALL ivg.neighbors('a') YIELD neighbor WITH *, 1 AS one RETURN neighbor, one")
    b = _translate("CALL ivg.neighbors('a') YIELD neighbor WITH neighbor, 1 AS one RETURN neighbor, one")
    assert a.sql == b.sql


def test_a_star_with_an_item_that_names_a_variable_in_scope_is_refused():
    with pytest.raises(SyntaxError, match="VariableAlreadyBound"):
        _translate("MATCH (n) WITH *, 1 AS n RETURN n")


def test_a_star_with_nothing_in_scope_is_refused():
    with pytest.raises(SyntaxError, match="NoVariablesInScope"):
        _translate("WITH *, 1 AS a RETURN a")


def test_a_lone_star_with_is_as_it_was():
    a = _translate("MATCH (n) WITH * RETURN n")
    assert a.sql
    assert parse_query("MATCH (n) WITH * WHERE n.a > 1 RETURN n").query_parts[0].with_clause.items == []


def test_with_star_parses_to_a_star_with_items():
    w = parse_query("MATCH (n) WITH *, n.a AS a, 2 AS b WHERE a > 1 RETURN a").query_parts[0].with_clause
    assert w.star and [i.alias for i in w.items] == ["a", "b"] and w.where_clause is not None


@pytest.mark.parametrize("query", ["MATCH (n) WITH *, RETURN n", "MATCH (n) WITH * n RETURN n", "MATCH (n) WITH ,* RETURN n"])
def test_a_misplaced_star_is_still_a_syntax_error(query):
    with pytest.raises(CypherParseError):
        parse_query(query)


def test_the_cached_tree_is_not_changed_by_the_lowering():
    q = "MATCH (n) WITH *, n.a AS a RETURN a"
    first = parse_query(q)
    _translate(q)
    again = parse_query(q)
    assert again is first and first.query_parts[0].with_clause.star and len(first.query_parts[0].with_clause.items) == 1


# ---------------------------------------------------------------------------------------------------------------------
# unary-plus: `+x` is x for a number (openCypher: <unary add or subtract>). It has the type rule of unary minus.


@pytest.mark.parametrize(
    "query, value",
    [
        ("RETURN +1", 1),
        ("RETURN +1.5", 1.5),
        ("RETURN + 1", 1),
        ("RETURN +-1", -1),
        ("RETURN -+1", -1),
        ("RETURN ++1", 1),
        ("RETURN +0x1F", 31),
    ],
)
def test_unary_plus_on_a_number_literal_is_the_number(query, value):
    item = parse_query(query).return_clause.items[0].expression
    assert isinstance(item, ast.Literal) and item.value == value and type(item.value) is type(value)


@pytest.mark.parametrize(
    "query",
    [
        "RETURN +1 + 2",
        "RETURN 1 + +2",
        "RETURN 1 - +2",
        "RETURN 2 * +3",
        "RETURN [+1, +2]",
        "RETURN +1 IN [1]",
        "MATCH (n:L) RETURN +n.a",
        "MATCH (n:L) RETURN +n.a + 1 AS s",
        "MATCH (n:L) WHERE +n.a > 0 RETURN n",
        "MATCH (n:L) WHERE n.a = +1 RETURN n",
        "MATCH (n:L) SET n.a = +1",
        "MATCH (n:L) SET n.a = +n.b",
        "RETURN +$a",
        "RETURN +(1 + 2)",
        "RETURN +size([1, 2])",
        "UNWIND [1, 2] AS x RETURN +x",
        "RETURN CASE WHEN +1 > 0 THEN +2 ELSE +3 END",
        "MATCH (n:L) RETURN n.a ORDER BY +n.a",
        "MATCH (n:L) RETURN n SKIP +1 LIMIT +2",
    ],
)
def test_unary_plus_translates(query):
    assert _translate(query, {"a": 1}).sql


def test_unary_plus_on_a_property_has_the_type_check_of_unary_minus():
    plus = _sql("MATCH (n:L) RETURN +n.a")
    assert "CY_ARITH(0, '-'" in plus  # the same guarded negation that `-n.a` is
    assert plus.count("CY_ARITH") == _sql("MATCH (n:L) RETURN -n.a").count("CY_ARITH") * 2


@pytest.mark.parametrize("query", ["RETURN +'a'"])
def test_unary_plus_on_a_non_number_is_the_error_unary_minus_gives(query):
    minus = query.replace("+", "-", 1)
    with pytest.raises(Exception) as minus_err:
        _translate(minus)
    with pytest.raises(type(minus_err.value)) as plus_err:
        _translate(query)
    assert str(plus_err.value).split(":")[0] == str(minus_err.value).split(":")[0]


def test_set_plus_equals_is_not_a_unary_plus():
    assert _translate("MATCH (n:L) SET n += {a: 1}")
    assert _translate("MATCH (n:L) SET n.a += 1")


@pytest.mark.parametrize("query", ["RETURN +", "RETURN 1 +", "RETURN + + "])
def test_a_plus_with_no_operand_is_still_a_syntax_error(query):
    with pytest.raises(CypherParseError):
        parse_query(query)


# ---------------------------------------------------------------------------------------------------------------------
# list-literal-starting-with-parenthesis: `[(1), 2]` is a list. A `[` followed by `(` is a pattern comprehension only
# when the parenthesis closes on a node pattern that a relationship follows: `[(a)-->(b) | b.x]`.


def _list_items(query):
    value = parse_query(query).return_clause.items[0].expression
    assert isinstance(value, ast.Literal) and isinstance(value.value, list), value
    return value.value


@pytest.mark.parametrize(
    "query, count",
    [
        ("RETURN [(1)]", 1),
        ("RETURN [(1), 2]", 2),
        ("RETURN [(1 + 2) * 3, 4]", 2),
        ("RETURN [(1), (2), (3)]", 3),
        ("RETURN [((1)), 2]", 2),
        ("RETURN [(true AND false), null]", 2),
        ("RETURN [(1), 2][0]", None),
    ],
)
def test_a_list_literal_may_start_with_a_parenthesis(query, count):
    if count is not None:
        assert len(_list_items(query)) == count
    assert _translate(query).sql


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (s:L) RETURN [(s), 1]",
        "MATCH (s:L) RETURN [(s)]",
        "MATCH (n:L) RETURN [(n).a]",
        "MATCH (n:L) RETURN [(n).a, 2]",
        "MATCH (n:L) WITH n.a AS a RETURN [(a), a]",
        "MATCH (n:L) WHERE n.a IN [(1), 2] RETURN n",
        "UNWIND [(1), 2] AS x RETURN x",
        "MATCH (n:L) RETURN [(n.a), 1]",
    ],
)
def test_a_list_that_starts_with_a_parenthesised_variable_or_property_translates(query):
    assert _translate(query).sql


def test_a_list_literal_in_parentheses_reads_the_same_with_or_without_them():
    assert [i.value for i in _list_items("RETURN [(1), (2)]")] == [i.value for i in _list_items("RETURN [1, 2]")]


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (a:L) RETURN [(a)-->(b) | b.x]",
        "MATCH (a:L) RETURN [(a)-[:T]->(b) WHERE b.x > 1 | b.x]",
        "MATCH (a:L) RETURN [(a)<--(b) | b.x]",
        "MATCH (a:L) RETURN [(a)--(b) | b.x]",
        "MATCH (a:L) RETURN [p = (a)-->(b) | length(p)]",
        "MATCH (a:L) RETURN [(a:L)-->() | 1]",
    ],
)
def test_a_pattern_comprehension_is_still_one(query):
    expr = parse_query(query).return_clause.items[0].expression
    assert isinstance(expr, ast.PatternComprehension)


def test_a_pattern_comprehension_with_no_relationship_is_a_list_not_a_pattern():
    # openCypher: a pattern comprehension holds a relationship pattern; `[(a) | 1]` is not one and not a list either
    with pytest.raises(CypherParseError):
        parse_query("MATCH (a:L) RETURN [(a) | 1]")


# ---------------------------------------------------------------------------------------------------------------------
# not-exists-subquery-with-return and exists-subquery-several-patterns


def _where_exists(query):
    """The ExistsExpression a WHERE holds."""
    for clause in parse_query(query).query_parts[0].clauses:
        cond = clause.expression if isinstance(clause, ast.WhereClause) else None
        if isinstance(cond, ast.ExistsExpression):
            return cond
        if isinstance(cond, ast.BooleanExpression):
            for op in cond.operands:
                if isinstance(op, ast.ExistsExpression):
                    return op
    raise AssertionError("no EXISTS in the WHERE of " + query)


def _placeholders_match(query, params=None):
    r = _translate(query, params)
    sql = r.sql if isinstance(r.sql, str) else "\n".join(r.sql)
    bound = _bound(query, params)
    return sql.count("?"), len(bound)


@pytest.mark.parametrize(
    "inner",
    [
        "MATCH (n)-[:T]->(k) RETURN k",
        "MATCH (n)-[:T]->(k) RETURN true",
        "MATCH (n)-[:T]->(k) RETURN k.a AS a, k",
        "MATCH (n)-[:T]->(k) RETURN DISTINCT k",
        "MATCH (n)-[:T]->(k) WHERE k.a = 1 RETURN k",
        "MATCH (n)-[:T]->(k) RETURN {a: 1, b: [2, 3]}",
        "(n)-[:T]->(k) RETURN k",
    ],
)
def test_not_exists_takes_the_return_that_exists_takes(inner):
    without_return = inner.split(" RETURN ")[0]
    plain = _sql("MATCH (n:L) WHERE NOT EXISTS { %s } RETURN n" % without_return)
    with_return = _sql("MATCH (n:L) WHERE NOT EXISTS { %s } RETURN n" % inner)
    assert with_return == plain
    positive = _sql("MATCH (n:L) WHERE EXISTS { %s } RETURN n" % inner)
    assert positive == _sql("MATCH (n:L) WHERE EXISTS { %s } RETURN n" % without_return)
    assert with_return.count("NOT EXISTS") == 1 and positive.count("NOT EXISTS") == 0


def test_not_exists_with_return_is_negated_in_the_tree():
    cond = _where_exists("MATCH (n:L) WHERE NOT EXISTS { MATCH (n)-[:T]->(k) RETURN k } RETURN n")
    assert cond.negated is True and len(cond.pattern.relationships) == 1


def test_not_exists_with_return_beside_other_conditions():
    q = "MATCH (n:L) WHERE n.a = 1 AND NOT EXISTS { MATCH (n)-[:T]->(k) RETURN k } OR n.b = 2 RETURN n"
    sql = _sql(q)
    assert "NOT EXISTS" in sql and _placeholders_match(q)[0] == _placeholders_match(q)[1]


def test_not_exists_with_a_nested_exists_and_a_return():
    q = "MATCH (n:L) WHERE NOT EXISTS { MATCH (m) WHERE EXISTS { (n)-[:T]->(m) } RETURN true } RETURN n"
    assert "NOT EXISTS" in _sql(q)


def test_not_exists_with_a_with_aggregation_and_a_return():
    q = "MATCH (n:L) WHERE NOT EXISTS { (n)-[:T]->(m) WITH n, count(*) AS c WHERE c = 3 RETURN true } RETURN n"
    sql = _sql(q)
    assert "COUNT(*)" in sql and "NOT" in sql


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n) WHERE NOT EXISTS { MATCH (n)-->(k) RETURN } RETURN n",
        "MATCH (n) WHERE NOT EXISTS { MATCH (n)-->(k) RETURN k RETURN k } RETURN n",
        "MATCH (n) WHERE NOT EXISTS { MATCH (n)-->(k) RETURN k RETURN n",
    ],
)
def test_a_malformed_subquery_body_is_still_a_syntax_error(query):
    with pytest.raises((CypherParseError, SyntaxError)):
        _translate(query)


@pytest.mark.parametrize("negated", [False, True])
def test_a_subquery_with_several_patterns_parses_with_every_pattern(negated):
    prefix = "NOT " if negated else ""
    cond = _where_exists("MATCH (n) WHERE %sEXISTS { (n)-->(), (n)<--() } RETURN n" % prefix)
    assert cond.negated is negated
    assert len(cond.pattern.relationships) == 1 and len(cond.extra_patterns) == 1
    assert cond.extra_patterns[0].relationships[0].direction == ast.Direction.INCOMING


def test_a_subquery_with_three_patterns_and_a_match_keyword():
    cond = _where_exists("MATCH (n) WHERE EXISTS { MATCH (n)-->(a), (n)-->(b), (n)<--(c) } RETURN n")
    assert len(cond.extra_patterns) == 2


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n) WHERE EXISTS { (n)-->(), (n)<--() } RETURN n",
        "MATCH (n) WHERE NOT EXISTS { (n)-->(), (n)<--() } RETURN n",
        "MATCH (n) WHERE EXISTS { MATCH (n)-[:A]->(a), (n)-[:B]->(b) WHERE a.x < b.x } RETURN n",
        "MATCH (n) WHERE EXISTS { (n)-[:A]->(a:X), (n)-[:B]->(b:Y) RETURN a } RETURN n",
        "MATCH (n:L) WHERE EXISTS { (n)-[:A]->(), (n)-[:B]->(:Y) WHERE n.k = 1 } RETURN n",
        "MATCH (n) WHERE EXISTS { (n)-[:A]->()-[:B]->(), (n)<-[:C]-() } RETURN n",
        "MATCH (n) WHERE EXISTS { (n)-->(a), (a)-->(b) } RETURN n",
        "MATCH (n) WHERE EXISTS { (n)-->(a), (x)-->(a) } RETURN n",
        "MATCH (n) WHERE EXISTS { (n)-[:A]->(), (n)-[:B]->() } AND n.k = $k RETURN n",
    ],
)
def test_a_subquery_with_several_patterns_translates_and_binds_what_it_names(query):
    placeholders, bound = _placeholders_match(query, {"k": 1})
    assert placeholders == bound


def test_several_patterns_are_one_subquery_with_distinct_edges():
    sql = _sql("MATCH (n) WHERE EXISTS { (n)-[:A]->(), (n)-[:B]->() } RETURN n")
    assert sql.count("EXISTS (SELECT") == 1
    assert sql.count("rdf_edges") == 2
    assert re.search(r"\.edge_id <> \w+\.edge_id", sql), sql


def test_the_same_edge_does_not_satisfy_two_patterns():
    # (n)-->() and (n)<--() on a self-loop is one edge: the two rows must differ
    sql = _sql("MATCH (n) WHERE EXISTS { (n)-->(), (n)<--() } RETURN n")
    assert "edge_id <>" in sql


def test_not_exists_with_several_patterns_negates_the_whole_subquery():
    sql = _sql("MATCH (n) WHERE NOT EXISTS { (n)-->(), (n)<--() } RETURN n")
    assert sql.count("NOT EXISTS (SELECT") == 1 and sql.count("EXISTS (SELECT") == 1


def test_several_patterns_join_on_the_variables_they_share():
    sql = _sql("MATCH (n) WHERE EXISTS { (n)-->(a), (a)-->(b) } RETURN n")
    assert sql.count("rdf_edges") == 2 and "edge_id <>" in sql
    # a is one row of nodes joined to both edges, not two unrelated rows
    assert sql.count("Graph_KG.nodes") == 4 or sql.count("Graph_KG.nodes") >= 3


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n) WHERE EXISTS { (n)-[:T*1..3]->(), (n)<--() } RETURN n",
        "MATCH (n) WHERE EXISTS { (n)-->(), (n)-[:T*]->() } RETURN n",
    ],
)
def test_a_variable_length_pattern_beside_another_is_refused_by_name(query):
    with pytest.raises(SyntaxError, match="several patterns"):
        _translate(query)


def test_a_single_pattern_subquery_is_as_it_was():
    assert _where_exists("MATCH (n) WHERE EXISTS { (n)-->() } RETURN n").extra_patterns == []
    assert _sql("MATCH (n) WHERE EXISTS { (n)-->() } RETURN n").count("rdf_edges") == 1


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n) WHERE EXISTS { (n)-->(), } RETURN n",
        "MATCH (n) WHERE EXISTS { , (n)-->() } RETURN n",
        "MATCH (n) WHERE EXISTS { (n)-->(),, (n)<--() } RETURN n",
    ],
)
def test_a_stray_comma_in_a_subquery_is_a_syntax_error(query):
    with pytest.raises(CypherParseError):
        parse_query(query)


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n) WHERE EXISTS { (n)-->(), (n)<--(:Y {k: 1}) } RETURN n",
        "MATCH (n) WHERE EXISTS { (n)-[:A {w: 1}]->(), (n)<--() } RETURN n",
        "MATCH (n) WHERE EXISTS { (n)-->(), (n)<--() WITH n, count(*) AS c WHERE c = 2 } RETURN n",
    ],
)
def test_what_several_patterns_cannot_yet_say_is_refused_not_ignored(query):
    with pytest.raises(SyntaxError, match="several patterns"):
        _translate(query)


# ---------------------------------------------------------------------------------------------------------------------
# call-yield-then-clause: `CALL p() YIELD x SET ...` (also CREATE, MERGE, DELETE, DETACH DELETE, REMOVE, UNWIND, FOREACH,
# CALL, and UNION) is `CALL p() YIELD x WITH x SET ...`: every yielded name is in scope for the clause, nothing else is.

_HEAD = "CALL ivg.neighbors('a') YIELD neighbor"


@pytest.mark.parametrize(
    "clause",
    [
        "SET neighbor.seen = true",
        "SET neighbor.a = 1 SET neighbor.b = 2 RETURN neighbor",
        "SET neighbor += {a: 1}",
        "REMOVE neighbor.k",
        "REMOVE neighbor:Seen",
        "DELETE neighbor",
        "DETACH DELETE neighbor",
        "CREATE (:T {k: neighbor})",
        "CREATE (:T {k: neighbor})-[:R]->(:U {k: neighbor}) RETURN neighbor",
        "MERGE (:T {k: neighbor})",
        "MERGE (t:T {k: neighbor}) SET t.seen = true RETURN t.k AS k",
        "UNWIND [1, 2] AS x RETURN neighbor, x",
        "UNWIND [1, 2] AS x CREATE (:T {k: neighbor, i: x})",
        "FOREACH (x IN [1, 2] | CREATE (:T {k: neighbor, i: x}))",
    ],
)
def test_a_clause_after_call_yield_reads_the_yielded_names(clause):
    _same_statement(f"{_HEAD} {clause}", {}, f"{_HEAD} WITH neighbor {clause}")


@pytest.mark.parametrize(
    "clause",
    ["SET n2.seen = true", "DELETE n2", "CREATE (:T {k: n2})", "UNWIND [1] AS x RETURN n2, x"],
)
def test_a_clause_after_a_renamed_yield_reads_the_alias(clause):
    head = "CALL ivg.neighbors('a') YIELD neighbor AS n2"
    _same_statement(f"{head} {clause}", {}, f"{head} WITH n2 {clause}")


@pytest.mark.parametrize("clause", ["SET neighbor.seen = true", "CREATE (:T {k: neighbor})", "DELETE neighbor"])
def test_a_clause_after_a_filtered_yield_reads_the_filtered_names(clause):
    where = "neighbor <> 'b'"
    _same_statement(
        f"CALL ivg.neighbors('a') YIELD neighbor WHERE {where} {clause}",
        {},
        f"CALL ivg.neighbors('a') YIELD neighbor WITH neighbor WHERE {where} {clause}",
    )


def test_a_clause_after_call_yield_star_reads_the_yielded_names():
    q = parse_query("CALL ivg.neighbors('a') YIELD * SET neighbor.seen = true")
    assert q.query_parts[0].with_clause.star is True and q.query_parts[0].clauses == []


def test_the_clause_after_call_yield_is_the_part_after_a_with_of_the_yielded_names():
    q = parse_query(f"{_HEAD} SET neighbor.seen = true")
    assert len(q.query_parts) == 2
    with_clause = q.query_parts[0].with_clause
    assert [i.expression.name for i in with_clause.items] == ["neighbor"] and q.query_parts[0].clauses == []
    assert isinstance(q.query_parts[1].clauses[0], ast.SetClause) or q.query_parts[1].clauses


def test_a_match_after_call_yield_is_as_it_was():
    q = parse_query(f"{_HEAD} MATCH (m {{id: neighbor}}) SET m.seen = true")
    assert q.query_parts[0].with_clause is None and isinstance(q.query_parts[0].clauses[0], ast.MatchClause)


@pytest.mark.parametrize(
    "query",
    [
        "CALL ivg.neighbors('a') YIELD neighbor SET",
        "CALL ivg.neighbors('a') YIELD neighbor SET neighbor.seen",
        "CALL ivg.neighbors('a') YIELD neighbor CREATE",
        "CALL ivg.neighbors('a') YIELD neighbor DELETE",
    ],
)
def test_a_bad_clause_after_call_yield_is_still_an_error(query):
    with pytest.raises((CypherParseError, SyntaxError, ValueError)):
        _translate(query)


def test_a_variable_the_call_did_not_yield_is_not_in_scope_for_the_clause():
    with pytest.raises((SyntaxError, ValueError), match="(?i)undefined|not defined|unknown"):
        _translate(f"{_HEAD} CREATE (:T {{k: score}})")


def test_union_follows_a_call_query():
    q = parse_query(f"{_HEAD} RETURN neighbor AS v UNION CALL ivg.neighbors('b') YIELD neighbor RETURN neighbor AS v")
    assert len(q.union_queries) == 1 and q.union_queries[0]["all"] is False
    q = parse_query(f"{_HEAD} RETURN neighbor AS v UNION ALL MATCH (m) RETURN m.id AS v")
    assert q.union_queries[0]["all"] is True
    assert _translate(f"{_HEAD} RETURN neighbor AS v UNION ALL MATCH (m) RETURN m.id AS v").sql


# ---------------------------------------------------------------------------------------------------------------------
# combining-character-in-name and non-ascii-comprehension-variable: a name is an ID_Start then ID_Continue characters
# (openCypher), and the letters of any script, with their combining marks, are such characters.

X_ACUTE = "x\u0301"  # no precomposed form: x + COMBINING ACUTE ACCENT
DEVANAGARI = "\u0915\u093f"  # KA + VOWEL SIGN I (a spacing combining mark)
UNDERTIE = "x\u203fy"  # a connector punctuation (Pc)


@pytest.mark.parametrize("name", [X_ACUTE, "e\u0301", "a" + X_ACUTE + "b", DEVANAGARI, UNDERTIE, "x\u0661", "\u540d\u524d"])
def test_a_name_with_a_combining_mark_is_one_identifier(name):
    tokens = [(t.kind, t.value) for t in Lexer(f"MATCH (n:{name}) RETURN n").tokens if t.kind != TokenType.EOF]
    assert (TokenType.IDENTIFIER, name) in tokens


@pytest.mark.parametrize("name", [X_ACUTE, "e\u0301", DEVANAGARI, UNDERTIE])
def test_a_label_a_type_and_a_key_may_hold_a_combining_mark(name):
    assert name in _bound(f"MATCH (n:{name}) RETURN n")
    assert name in _bound(f"MATCH (n)-[r:{name}]->(m) RETURN r")
    assert name in _bound(f"MATCH (n) RETURN n.{name}")
    assert name in _bound(f"CREATE (n:L {{{name}: 1}})")
    assert name in _bound(f"MATCH (n) SET n.{name} = 1")
    assert name in _bound(f"MATCH (n) WHERE n:{name} RETURN n")


def test_a_combining_mark_does_not_end_a_keyword():
    # `RETURN` then a combining mark is one word, not the keyword and a stray mark
    tokens = [t for t in Lexer("RETURN\u0301 1").tokens if t.kind != TokenType.EOF]
    assert tokens[0].kind == TokenType.IDENTIFIER and tokens[0].value == "RETURN\u0301"


@pytest.mark.parametrize("query", ["MATCH (n:\u0301x) RETURN n", "MATCH (n) RETURN \u0301", "RETURN 1 \u0301"])
def test_a_combining_mark_cannot_start_a_name(query):
    with pytest.raises(Exception, match="(?i)unexpected character"):
        parse_query(query)


def test_a_variable_with_a_combining_mark_parses_and_is_refused_by_name_at_translation():
    q = f"MATCH ({X_ACUTE}) RETURN {X_ACUTE}"
    assert parse_query(q).return_clause.items[0].expression.name == X_ACUTE
    with pytest.raises(ValueError, match="UnsupportedName"):
        _translate(q)


_CJK = "\u540d\u524d"


@pytest.mark.parametrize(
    "query",
    [
        f"MATCH (n:L) RETURN [{_CJK} IN n.xs | {_CJK}] AS v",
        f"MATCH (n:L) RETURN [{_CJK} IN n.xs WHERE {_CJK} > 1] AS v",
        f"MATCH (n:L) RETURN [{_CJK} IN n.xs WHERE {_CJK} > 1 | {_CJK} * 2] AS v",
        f"MATCH (n:L) RETURN ALL({_CJK} IN n.xs WHERE {_CJK} > 0) AS v",
        f"MATCH (n:L) RETURN ANY({_CJK} IN n.xs WHERE {_CJK} > 0) AS v",
        f"MATCH (n:L) RETURN NONE({_CJK} IN n.xs WHERE {_CJK} > 0) AS v",
        f"MATCH (n:L) RETURN SINGLE({_CJK} IN n.xs WHERE {_CJK} > 0) AS v",
        f"MATCH (n:L) RETURN reduce(s = 0, {_CJK} IN n.xs | s + {_CJK}) AS v",
        f"MATCH (n:L) RETURN reduce({_CJK} = 0, x IN n.xs | {_CJK} + x) AS v",
        f"RETURN ALL({_CJK} IN [1] WHERE {_CJK} > 0) AS v",
        f"MATCH (n:L) WITH collect(n) AS ns RETURN [{_CJK} IN ns | {_CJK}.k] AS v",
        f"MATCH (n:L) WHERE ANY({_CJK} IN n.xs WHERE {_CJK} = 1) RETURN n",
    ],
)
def test_a_comprehension_quantifier_or_reduce_variable_may_be_non_ascii(query):
    assert _translate(query).sql


def test_a_non_ascii_comprehension_variable_is_the_one_the_body_reads():
    sql = _sql(f"MATCH (n:L) RETURN ALL({_CJK} IN n.xs WHERE {_CJK} > 0) AS v")
    assert sql.count(_CJK) >= 2  # the JSON_TABLE column and the predicate over it


@pytest.mark.parametrize("name", ["a b", "a-b", "a;b", "a'b", 'a"b'])
def test_a_comprehension_variable_that_is_not_a_name_is_still_refused(name):
    with pytest.raises(Exception, match="(?i)unsupportedname|invalid characters|unexpected|expected"):
        _translate(f"MATCH (n:L) RETURN ALL(`{name}` IN n.xs WHERE true) AS v")


# ---------------------------------------------------------------------------------------------------------------------
# 4.8.0 live fixes (tests/e2e/test_480_parse_e2e.py found them against a database): the translations below parsed and
# translated, then failed or answered wrongly when run.


def test_a_map_projection_of_a_node_a_with_carried_reads_the_stage_column():
    # the stage holds the node's id under the variable's name; `Stage1.node_id` is not a column of it (SQLCODE -29)
    for query in (
        "MATCH (n:L) WITH n, 7 AS seven RETURN n {.name, seven}",
        "MATCH (n:L) WITH n RETURN n {.name}",
        "MATCH (n:L) WITH n AS m RETURN m {.name}",
    ):
        sql = _sql(query)
        assert "Stage1.node_id" not in sql, query
        assert re.search(r"\.s = Stage1\.\w+\b", sql), query


def test_a_parenthesised_variable_has_properties_like_an_unparenthesised_one():
    # `(n).v` was a property of the value the column n holds (JSON_VALUE(n0.node_id, '$.v'), which fails at run time)
    plain = parse_query("MATCH (n:L) RETURN [n.v, 2]").return_clause.items[0].expression.value[0]
    wrapped = parse_query("MATCH (n:L) RETURN [(n).v, 2]").return_clause.items[0].expression.value[0]
    assert isinstance(plain, ast.PropertyReference) and wrapped == plain
    for query in ("MATCH (n:L) RETURN (n).v", "MATCH (n:L) WHERE (n).v = 4 RETURN n.k"):
        assert "JSON_VALUE(n0.node_id" not in _sql(query), query


def test_a_parenthesised_parameter_or_expression_keeps_its_property_access():
    assert isinstance(parse_query("RETURN ($m).k").return_clause.items[0].expression, ast.PropertyAccessExpression)
    assert isinstance(
        parse_query("RETURN (n.m).k").return_clause.items[0].expression, ast.PropertyAccessExpression
    )


@pytest.mark.parametrize("var", ["x", "名前"])
def test_reduce_reads_its_variable_as_the_json_table_column(var):
    # the variable was mapped to `re4.x` and then read as `re4.x.x` (SQLCODE -23)
    sql = _sql(f"MATCH (n:L) RETURN reduce(s = 0, {var} IN n.xs | s + {var}) AS v")
    assert not re.search(r"\b(re\d+)\.(\w+)\.\2\b", sql), sql
    assert re.search(rf"\bre\d+\.{var}\b", sql), sql


_CALL_SRC = "CALL ivg.neighbors($src, null, 'out') YIELD neighbor"


def _flat(r):
    out = []

    def walk(v):
        if isinstance(v, (list, tuple)):
            for x in v:
                walk(x)
        else:
            out.append(v)

    walk(r.parameters)
    return out


def _all_sql(r):
    return "\n".join(r.sql if isinstance(r.sql, list) else [r.sql])


def test_create_after_call_yield_runs_once_per_yielded_row():
    # the static statements gave every row one node id: the second row's property insert failed (SQLCODE -119). The
    # plan reads the yielded rows, then runs the CREATE for each with the row's value in it (as after a WITH, R120)
    from iris_vector_graph.cypher.merge_rows import plan_row_create

    plan = plan_row_create(parse_query(f"{_CALL_SRC} CREATE (:T {{k: neighbor}})"), {"src": ["a"]})
    assert plan is not None and plan.row_vars == ["neighbor"]
    assert plan.prefix.procedure_call is not None and plan.prefix.procedure_call.procedure_name == "ivg.neighbors"
    assert "rdf_edges" in _all_sql(translate_to_sql(plan.prefix, {"src": ["a"]}))
    for row in ("b", "c"):
        bound = _flat(translate_to_sql(plan.bind({"neighbor": row}), {}))
        assert row in bound and not any("Variable(" in str(v) for v in bound), bound


def test_merge_after_call_yield_runs_once_per_yielded_row():
    # `MERGE (:T {k: neighbor})` compared the key with the text of the variable's AST
    from iris_vector_graph.cypher.merge_rows import plan_row_merge

    plan = plan_row_merge(parse_query(f"{_CALL_SRC} MERGE (:T {{k: neighbor}})"), {"src": ["a"]})
    assert plan is not None and plan.row_vars == ["neighbor"] and plan.prefix.procedure_call is not None
    for row in ("b", "c"):
        bound = _flat(translate_to_sql(plan.bind({"neighbor": row}), {}))
        assert row in bound and not any("Variable(" in str(v) for v in bound), bound


def test_a_filtered_yield_is_read_filtered_and_then_written_per_row():
    from iris_vector_graph.cypher.merge_rows import plan_row_create

    plan = plan_row_create(parse_query(f"{_CALL_SRC} WHERE neighbor <> 'b' CREATE (:T {{k: neighbor}})"), {"src": ["a"]})
    assert plan is not None and plan.row_vars == ["neighbor"]
    assert plan.prefix.procedure_call.yield_where is None
    assert "<>" in _all_sql(translate_to_sql(plan.prefix, {"src": ["a"]}))


@pytest.mark.parametrize(
    "query",
    [
        f"{_CALL_SRC} CREATE (neighbor)-[:R]->(:H)",  # the yielded node is an endpoint, not a value
        f"{_CALL_SRC} MERGE (neighbor)-[:R]->(:H)",
        "CALL ivg.neighbors($src, null, 'out') YIELD * CREATE (:T)",
        "MATCH (m:L) CALL ivg.neighbors($src, null, 'out') YIELD neighbor CREATE (:T {k: neighbor})",
    ],
)
def test_a_call_yield_write_that_reads_more_than_values_keeps_the_static_statements(query):
    from iris_vector_graph.cypher.merge_rows import plan_row_create, plan_row_merge

    parsed = parse_query(query)
    assert plan_row_create(parsed, {"src": ["a"]}) is None and plan_row_merge(parsed, {"src": ["a"]}) is None


def test_a_yielded_node_is_read_from_the_prefix_as_its_id():
    # the prefix returns a node as three columns (`neighbor_id`, `neighbor_labels`, `neighbor_props`); the row's value
    # is the id, as the static statements stored it. It was looked up under the name `neighbor`: null, so every node
    # the CREATE made held no value
    from unittest.mock import MagicMock

    from iris_vector_graph.cypher.merge_rows import plan_row_create
    from iris_vector_graph.engine import IRISGraphEngine
    from iris_vector_graph.result import IVGResult

    e = IRISGraphEngine(MagicMock(), store=MagicMock())
    plan = plan_row_create(parse_query(f"{_CALL_SRC} CREATE (:T {{k: neighbor}})"), {"src": ["a"]})
    seen = []

    def run(parsed, parameters, procedures=None):
        seen.append(parsed)
        if len(seen) == 1:
            return IVGResult(
                columns=["neighbor_id", "neighbor_labels", "neighbor_props"],
                rows=[["pf_b", '["PF"]', "[]"], ["pf_c", '["PF"]', "[]"]],
            )
        return IVGResult(columns=[], rows=[])

    e._execute_parsed = run
    e._execute_row_merge(plan, {"src": ["a"]})
    assert len(seen) == 3  # the prefix, then one CREATE for each yielded row
    for query, node in zip(seen[1:], ("pf_b", "pf_c")):
        assert node in _flat(translate_to_sql(query, {}))


def test_a_union_branch_that_is_a_call_reads_the_rows_the_call_yields():
    # the branch had its CALL as a clause of its own and no FROM: `FROM (SELECT 1) __dual` over a select list that read
    # the call's rows (SQLCODE -30, table NEIGHBORS not found)
    q = parse_query(f"{_CALL_SRC} RETURN neighbor AS v UNION ALL {_CALL_SRC.replace('$src', '$other')} RETURN neighbor AS v")
    branch = q.union_queries[0]["query"]
    assert branch.procedure_call is not None and branch.query_parts == []
    sql = _all_sql(translate_to_sql(q, {"src": ["a"], "other": ["b"]}))
    assert "__dual" not in sql and sql.count("FROM Neighbors") == 2, sql


def test_a_call_branch_after_a_plain_branch_reads_its_rows():
    sql = _all_sql(translate_to_sql(parse_query(f"RETURN 'z' AS v UNION {_CALL_SRC} RETURN neighbor AS v"), {"src": ["a"]}))
    assert "FROM Neighbors" in sql


@pytest.mark.parametrize(
    "query",
    [
        f"{_CALL_SRC} RETURN neighbor AS v UNION ALL {_CALL_SRC.replace('$src', '$other')} RETURN neighbor AS v",
        "MATCH (n:L) WITH n RETURN n.k AS v UNION MATCH (m:L) WITH m RETURN m.k AS v",
        "MATCH (n:L) WITH n RETURN n.k AS v UNION ALL RETURN 1 AS v",
        "RETURN 1 AS v UNION MATCH (n:L) WITH n RETURN n.k AS v",
    ],
)
def test_union_branches_that_carry_ctes_share_one_with(query):
    # IRIS takes no WITH inside the parentheses of a UNION branch (SQLCODE -30, the CTE's name read as a table): the
    # branches' CTEs lead the statement, and a name two branches use is told apart
    sql = _all_sql(translate_to_sql(parse_query(query), {"src": ["a"], "other": ["b"]}))
    assert sql.startswith("WITH "), sql
    assert not re.search(r"\(\s*WITH\b", sql), sql
    names = re.findall(r"(?:^WITH |,\n)(\w+) AS \(", sql, flags=re.M)
    assert len(names) == len(set(names)), names


def test_a_hoisted_cte_keeps_its_parameters_in_text_order():
    r = translate_to_sql(
        parse_query(f"{_CALL_SRC} RETURN neighbor AS v UNION ALL {_CALL_SRC.replace('$src', '$other')} RETURN neighbor AS v"),
        {"src": ["a"], "other": ["b"]},
    )
    assert _flat(r) == ["a", "b"] and _all_sql(r).count("?") == 2


def test_a_union_with_one_with_branch_binds_the_cte_parameters_before_the_selects():
    r = translate_to_sql(
        parse_query("MATCH (n:L {k: $x}) WITH n RETURN n.k AS v UNION ALL MATCH (m:M {k: $y}) RETURN m.k AS v"),
        {"x": "xx", "y": "yy"},
    )
    sql = _all_sql(r)
    assert sql.count("?") == len(_flat(r))
    flat = _flat(r)
    # the first branch's CTE (its label and key) binds first, then each select's own markers
    assert flat.index("L") < flat.index("M") and flat.index("xx") < flat.index("yy")
    assert sql.index("Stage1") < sql.index("UNION")


@pytest.mark.parametrize(
    "query",
    [
        "CALL ivg.neighbors($src, null, 'out') YIELD neighbor RETURN neighbor",
        "CALL ivg.neighbors($src, null, 'out') YIELD neighbor",
        "CALL ivg.neighbors($src, null, 'out') YIELD neighbor WHERE neighbor <> 'b' RETURN neighbor",
        "CALL ivg.shortestPath.weighted('a', 'b') YIELD path, totalCost RETURN totalCost",
        "CALL db.labels() YIELD label RETURN label UNION CALL db.labels() YIELD label RETURN label",
    ],
)
def test_a_call_that_writes_nothing_is_no_row_plan(query):
    # a query with no clause after its CALL has no part to read the CREATE or MERGE from (the planners indexed
    # query_parts[-1]: IndexError on every plain `CALL ... YIELD`)
    from iris_vector_graph.cypher.merge_rows import plan_row_create, plan_row_merge

    parsed = parse_query(query)
    assert plan_row_create(parsed, {"src": ["a"]}) is None and plan_row_merge(parsed, {"src": ["a"]}) is None
