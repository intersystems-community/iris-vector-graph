"""4.8.0 hunt: functions, operators and clauses the Cypher manuals list, translated with no database.

A sweep of the openCypher grammar (vendor/opencypher/grammar/openCypher.bnf) and the public Cypher manual's function,
operator and clause reference against the translator at 4.7.2. Each test is one bug, with the smallest query that shows
it, and asserts what the translation should be: a statement that means the query, or a Cypher error that names the
fault (never a Python exception, a bare SQL call to a function IVG does not define, or a wrong answer in the SQL).
Each is `xfail(strict=True)` today, so the fix flips it to XPASS and the marker comes off.

Translate-level only: the statements were not run, so a test asserts what the SQL text decides. The engine answers
EXPLAIN, SHOW, DDL and the system procedures before the translator, and those are not covered here.
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql

# the error names openCypher gives its compile- and run-time errors; IVG prefixes its messages with them
_CLEAN = re.compile(
    r"InvalidArgumentType|InvalidArgumentValue|NumberOutOfRange|InvalidNumberOfArguments|UnknownFunction|"
    r"InvalidParameterUse|UnsupportedFunction"
)


def _sql(query, params=None):
    """All the statements the translation emits, one string (parse and translate errors propagate)."""
    r = translate_to_sql(parse_query(query), params or {})
    return "\n".join(r.sql) if isinstance(r.sql, list) else r.sql


def _statements(query, params=None):
    r = translate_to_sql(parse_query(query), params or {})
    return [s for s in (r.sql if isinstance(r.sql, list) else [r.sql]) if s and s.strip()]


def _clean_error(query, params=None):
    """The query is refused with an error that names the fault: a Python exception from deep in the translator fails."""
    try:
        _sql(query, params)
    except Exception as e:  # noqa: BLE001 -- the point is to classify what escaped
        assert _CLEAN.search(f"{type(e).__name__}: {e}"), f"{type(e).__name__}: {e}"
        return
    pytest.fail("translated without error")


def _translates_or_clean_error(query, params=None):
    """The SQL, or None when the query is refused with a named Cypher error; a Python exception fails."""
    try:
        return _sql(query, params)
    except Exception as e:  # noqa: BLE001
        assert _CLEAN.search(f"{type(e).__name__}: {e}"), f"{type(e).__name__}: {e}"
        return None


@pytest.mark.xfail(strict=True, reason="m01")
def test_480_m01_round_precision_dropped():
    """functions/mathematical-numeric: `round(x, precision)` rounds to `precision` digits; the translation is ROUND(x, 0)."""
    sql = _sql("WITH 3.14159 AS x RETURN round(x, 2) AS r")
    assert not re.search(r"ROUND\([^()]*,\s*0\)", sql), sql


@pytest.mark.xfail(strict=True, reason="m02")
def test_480_m02_id_and_elementid_of_relationship_read_missing_column():
    """functions/scalar: `id(r)` and `elementId(r)` of a relationship; rdf_edges has no node_id column (its key is edge_id)."""
    for fn in ("id", "elementId"):
        sql = _sql(f"MATCH (a:Person)-[r:KNOWS]->(b:Person) RETURN {fn}(r) AS x")
        for alias in re.findall(r"rdf_edges (\w+)", sql):
            assert f"{alias}.node_id" not in sql, (fn, sql)


@pytest.mark.xfail(strict=True, reason="m03")
def test_480_m03_return_star_with_more_items_projects_a_literal_star():
    """clauses/return: `RETURN *, expr` projects every variable and the expression; it projects the text '*'."""
    sql = _sql("MATCH (n) RETURN *, 1 AS x")
    assert "CAST('*'" not in sql, sql


@pytest.mark.xfail(strict=True, reason="m04")
def test_480_m04_foreach_over_an_expression_leaves_the_variable_unbound():
    """clauses/foreach: the manual's own example, `FOREACH (n IN nodes(p) | SET n.v = 1)`; the SQL reads `None.node_id`."""
    sql = _sql("MATCH p = (a)-[:R]->(b) FOREACH (n IN nodes(p) | SET n.v = 1)")
    assert "None." not in sql, sql


@pytest.mark.xfail(strict=True, reason="m05")
def test_480_m05_nested_foreach_translates_to_nothing():
    """clauses/foreach: a FOREACH inside a FOREACH; the translation has no statement, so the query writes nothing."""
    stmts = _statements("FOREACH (i IN [1, 2] | FOREACH (j IN [1] | CREATE (:P {i: i, j: j})))")
    assert stmts, "no statement: the nested FOREACH was dropped"


@pytest.mark.xfail(strict=True, reason="m06")
def test_480_m06_unit_subquery_translates_to_invalid_sql():
    """clauses/call-subquery: `CALL { CREATE (:X) }` (a subquery with no RETURN) emits `WITH SubQuery0 AS ( SELECT )`."""
    for q in ("CALL { CREATE (:X) } IN TRANSACTIONS", "CALL { CREATE (:X) } RETURN 1 AS x"):
        sql = _translates_or_clean_error(q)
        if sql is not None:
            assert not re.search(r"SELECT\s*\)", sql), sql


@pytest.mark.xfail(strict=True, reason="m07")
def test_480_m07_plus_of_two_string_function_results_is_sql_addition():
    """operators/string: `left(a, 1) + left(b, 1)` concatenates strings; the SQL adds, which IRIS reads as numbers."""
    sql = _sql("MATCH (n:P) RETURN left(n.first, 1) + left(n.last, 1) AS initials")
    assert not re.search(r"\)\s*\+\s*(LEFT|RIGHT|TRIM|LTRIM|RTRIM|LOWER|UPPER)\(", sql), sql
    sql = _sql("MATCH (n:P) RETURN toString(n.a) + toString(n.b) AS r")
    assert not re.search(r"CY_TOSTRING\([^;]*?\)\s*\+\s*\S*CY_TOSTRING\(", sql), sql


@pytest.mark.xfail(strict=True, reason="m08")
def test_480_m08_duration_between_with_a_non_literal_answers_null():
    """functions/temporal-duration: `duration.between(d, date('2020-02-01'))` with d bound by WITH or a property is NULL."""
    sql = _sql("WITH date('2020-01-01') AS d RETURN duration.between(d, date('2020-02-01')) AS r")
    assert not re.search(r"SELECT NULL AS r", sql), sql
    sql = _sql("MATCH (a:P), (b:P) RETURN duration.inDays(a.born, b.born) AS r")
    assert not re.search(r"SELECT NULL AS r", sql), sql


@pytest.mark.xfail(strict=True, reason="m09")
def test_480_m09_temporal_truncate_with_a_non_literal_is_a_bare_sql_call():
    """functions/temporal-instant: `date.truncate('month', n.d)` emits DATE.TRUNCATE(...), which IRIS does not have."""
    sql = _translates_or_clean_error("MATCH (a:P) RETURN date.truncate('month', a.d) AS r")
    if sql is not None:
        assert "DATE.TRUNCATE(" not in sql.upper(), sql


@pytest.mark.xfail(strict=True, reason="m10")
def test_480_m10_unknown_namespaced_function_goes_to_sql():
    """functions: an unknown `ns.fn(...)` is an UnknownFunction error; the translator emits `FOO.BAR(1)` for IRIS to refuse."""
    with pytest.raises(SyntaxError, match="UnknownFunction"):
        _sql("RETURN foo.bar(1) AS r")


@pytest.mark.xfail(strict=True, reason="m11")
def test_480_m11_listed_function_names_with_no_implementation_go_to_sql_bare():
    """functions/scalar: `toIntegerOrNull`, `toStringOrNull`, `valueType`, the `to<Type>List` family and `btrim`,
    `normalize`, `point` pass the name allowlist and are emitted as `TOINTEGERORNULL(...)`, which nothing defines."""
    for q in (
        "RETURN toIntegerOrNull('x') AS r",
        "RETURN toFloatOrNull('x') AS r",
        "RETURN toBooleanOrNull('x') AS r",
        "RETURN toStringOrNull(1) AS r",
        "RETURN toIntegerList(['1', 'x']) AS r",
        "RETURN valueType(1) AS r",
        "RETURN point({x: 1, y: 2}) AS r",
    ):
        sql = _translates_or_clean_error(q)
        if sql is not None:
            assert not re.search(r"(?<![\w.])(TOINTEGERORNULL|TOFLOATORNULL|TOBOOLEANORNULL|TOSTRINGORNULL|"
                                 r"TOINTEGERLIST|VALUETYPE|POINT)\(", sql), (q, sql)


@pytest.mark.xfail(strict=True, reason="m12")
def test_480_m12_scalar_function_arity_is_not_checked():
    """functions: `toString(1, 2)` has one argument too many; the manual gives it one parameter, the translation silently drops the second."""
    _clean_error("RETURN toString(1, 2) AS r")


@pytest.mark.xfail(strict=True, reason="m13")
def test_480_m13_function_with_no_arguments_raises_indexerror():
    """functions: `substring()`, `toString()`, `toInteger()`, `toFloat()`, `toBoolean()` raise IndexError from the translator."""
    for q in ("RETURN substring() AS r", "RETURN toString() AS r", "RETURN toInteger() AS r",
              "RETURN toFloat() AS r", "RETURN toBoolean() AS r"):
        _clean_error(q)


@pytest.mark.xfail(strict=True, reason="m14")
def test_480_m14_range_with_one_argument_is_the_empty_list():
    """functions/list: `range(1)` needs two or three arguments; the translation answers `[]`."""
    _clean_error("RETURN range(1) AS r")


@pytest.mark.xfail(strict=True, reason="m15")
def test_480_m15_percentile_parameter_of_the_wrong_type_raises_a_python_error():
    """functions/aggregating: `percentileCont(x, $p)` with $p null, a list or a string raises float()'s TypeError/ValueError."""
    for p in (None, [], "x", {}):
        _clean_error("UNWIND [1] AS x RETURN percentileCont(x, $p) AS r", {"p": p})
        _clean_error("UNWIND [1] AS x RETURN percentileDisc(x, $p) AS r", {"p": p})


@pytest.mark.xfail(strict=True, reason="m16")
def test_480_m16_percentile_outside_0_1_is_accepted():
    """functions/aggregating: a percentile outside 0.0 to 1.0 is a NumberOutOfRange error in the manual's reference; here it is passed to SQL."""
    _clean_error("UNWIND [1] AS x RETURN percentileCont(x, 1.5) AS r")


@pytest.mark.xfail(strict=True, reason="m17")
def test_480_m17_map_literal_subscript_reads_it_as_a_list():
    """operators/map: `{a: 1}['a']` is 1; the translation is JSON_ARRAYGET(map, CAST('a' AS INTEGER))."""
    sql = _sql("RETURN {a: 1}['a'] AS r")
    assert "JSON_ARRAYGET" not in sql, sql


@pytest.mark.xfail(strict=True, reason="m18")
def test_480_m18_map_subscript_by_a_string_variable_is_a_type_error():
    """operators/map: `m[k]` with m a map and k a string from the same WITH is m.a; the translation raises a list-index error."""
    sql = _sql("WITH {a: 1} AS m, 'a' AS k RETURN m[k] AS r")
    assert "TYPEERROR" not in sql.upper(), sql


@pytest.mark.xfail(strict=True, reason="m19")
def test_480_m19_list_slice_with_a_variable_lower_bound_does_not_parse():
    """operators/list: `l[i..]`, `l[i..j]`, `l[i .. size(l)]`; `i..` is read as the property access `i.` then `.`
    (the grammar: <slicing>, openCypher.bnf `<postfix operator>`)."""
    for q in ("WITH [1, 2, 3] AS l, 1 AS i RETURN l[i..] AS r",
              "WITH [1, 2, 3] AS l, 1 AS i, 2 AS j RETURN l[i..j] AS r",
              "WITH [1, 2, 3] AS l, 1 AS i RETURN l[i .. size(l)] AS r"):
        _sql(q)


@pytest.mark.xfail(strict=True, reason="m20")
def test_480_m20_list_slice_bound_of_the_wrong_type_raises_a_python_error():
    """operators/list: `[1,2,3][..'x']` and `[1,2,3][[]..]` raise int()'s ValueError/TypeError from the translator."""
    _clean_error("RETURN [1, 2, 3][..'x'] AS r")
    _clean_error("RETURN [1, 2, 3][[]..] AS r")


@pytest.mark.xfail(strict=True, reason="m21")
def test_480_m21_count_distinct_star_is_emitted_as_sql():
    """functions/aggregating: `count(DISTINCT *)` is a syntax error in Cypher; the translation is COUNT(DISTINCT *)."""
    sql = _translates_or_clean_error("MATCH (n) RETURN count(DISTINCT *) AS c")
    assert sql is None, sql

