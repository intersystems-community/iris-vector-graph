"""4.8.0 m09, m10, m11, m21: names that reached SQL with no function behind them, and `count(DISTINCT *)`.

The translator emitted `FOO.BAR(1)`, `TOINTEGERLIST(...)`, `DATE.TRUNCATE(..)` for IRIS to refuse (SQLCODE -359, an IRIS
error and not a Cypher one). Each is now translated, or refused with a named Cypher error at translation.
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher.parser import CypherParseError, parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _sql(query, params=None):
    r = translate_to_sql(parse_query(query), params or {})
    return "\n".join(r.sql) if isinstance(r.sql, list) else r.sql


# --- m10: an unknown namespaced function ------------------------------------------------------------------------------


@pytest.mark.parametrize("q", ["MATCH (n) RETURN apoc.join(['a'], ',') AS r", "RETURN coll.flatten([[1]]) AS r",
                               "RETURN string.join(['a'], ',') AS r", "RETURN graph.names() AS r",
                               "RETURN date.nosuch(1) AS r"])
def test_480_m10_a_namespace_cypher_names_and_ivg_does_not_define_is_unknown(q):
    with pytest.raises(SyntaxError, match="UnknownFunction: Unknown function"):
        _sql(q)


@pytest.mark.parametrize("q,call", [
    ("RETURN foo.bar(1) AS r", "FOO.BAR("),
    ("MATCH (n:Drug) RETURN SQLUser.someCustomFn(n.name)", "SQLUSER.SOMECUSTOMFN("),
])
def test_480_m10_a_qualified_name_that_is_no_cypher_namespace_passes_through_to_sql(q, call):
    """A schema-qualified SQL function (4.7.2 let it through, test_cypher_posos_bugs) and the `ivg.*` functions: only a
    namespace the Cypher manuals define and IVG does not (coll, string, graph, point, apoc, util) is refused."""
    assert call in _sql(q)


def test_480_m10_ivg_namespaced_functions_are_never_unknown():
    assert "VECTOR_COSINE" in _sql("MATCH (n) RETURN ivg.vector_similarity(n, [1.0])")
    assert "VECTOR_COSINE" in _sql("MATCH (n) RETURN ivg.vector_distance(n, [1.0])")


def test_480_m10_the_namespaced_functions_ivg_has_still_translate():
    assert "'P1M'" in _sql("RETURN duration.between(date('2020-01-01'), date('2020-02-01')) AS r")
    assert "'2020-05-01'" in _sql("RETURN date.truncate('month', date('2020-05-17')) AS r")
    assert _sql("RETURN datetime.fromEpoch(0, 0) AS r")


# --- m09: truncate of a value the query does not hold -----------------------------------------------------------------


def test_480_m09_truncate_of_a_property_is_a_named_error_not_a_bare_call():
    with pytest.raises(SyntaxError, match="UnsupportedFunction: date.truncate"):
        _sql("MATCH (a:P) RETURN date.truncate('month', a.d) AS r")


def test_480_m09_truncate_of_a_with_bound_constant_folds():
    sql = _sql("WITH date('2020-05-17') AS d RETURN date.truncate('month', d) AS r")
    assert "SELECT CAST('2020-05-01' AS VARCHAR(256)) AS r" in sql, sql
    sql = _sql("WITH datetime('2020-05-17T12:34:56Z') AS d RETURN datetime.truncate('hour', d) AS r")
    assert "2020-05-17T12:00" in sql, sql


# --- m09/m11: the clocks ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("base", ["date", "datetime", "localdatetime", "time", "localtime"])
@pytest.mark.parametrize("variant", ["statement", "transaction", "realtime"])
def test_480_m11_a_clock_variant_is_the_statement_clock(base, variant):
    """IVG has one clock, the statement's; `date.realtime()` is `date()` (it was the bare call DATE.REALTIME())."""
    sql = _sql(f"RETURN {base}.{variant}() AS r")
    assert re.fullmatch(r"SELECT CAST\('[^']*' AS VARCHAR\(\d+\)\) AS r\n?", sql), sql  # a constant, as `{base}()` is
    assert f"{base}.{variant}".upper() not in sql.upper()


def test_480_m11_a_clock_of_null_is_null():
    assert "SELECT NULL AS r" in _sql("RETURN date.statement(null) AS r")


# --- m11: names the allowlist accepted and nothing defines ------------------------------------------------------------


@pytest.mark.parametrize(
    "q,base",
    [
        ("RETURN toIntegerOrNull('x') AS r", "RETURN toInteger('x') AS r"),
        ("MATCH (n:P) RETURN toFloatOrNull(n.v) AS r", "MATCH (n:P) RETURN toFloat(n.v) AS r"),
        ("MATCH (n:P) RETURN toBooleanOrNull(n.v) AS r", "MATCH (n:P) RETURN toBoolean(n.v) AS r"),
        ("RETURN toStringOrNull(1) AS r", "RETURN toString(1) AS r"),
        ("RETURN btrim('  a ') AS r", "RETURN trim('  a ') AS r"),
    ],
)
def test_480_m11_the_or_null_conversions_and_btrim_are_the_plain_functions(q, base):
    assert _sql(q) == _sql(base)


@pytest.mark.parametrize(
    "q,name",
    [
        ("RETURN toList(1) AS r", "tolist"),
        ("RETURN valueType(1) AS r", "valuetype"),
        ("RETURN point({x: 1, y: 2}) AS r", "point"),
        ("RETURN normalize('a') AS r", "normalize"),
    ],
)
def test_480_m11_a_function_ivg_does_not_have_is_a_named_error(q, name):
    with pytest.raises(SyntaxError, match=f"UnsupportedFunction: {name}\\(\\)"):
        _sql(q)


# --- m21: count(DISTINCT *) -------------------------------------------------------------------------------------------


def test_480_m21_count_distinct_star_is_a_syntax_error():
    with pytest.raises(CypherParseError, match="InvalidArgumentType: `\\*` is the argument of count"):
        _sql("MATCH (n) RETURN count(DISTINCT *) AS c")


@pytest.mark.parametrize("fn", ["sum", "avg", "min", "max", "collect", "size"])
def test_480_m21_star_is_no_argument_of_any_other_function(fn):
    with pytest.raises(CypherParseError, match="InvalidArgumentType"):
        _sql(f"MATCH (n) RETURN {fn}(*) AS c")


def test_480_m21_count_star_and_a_star_text_are_unchanged():
    assert "COUNT(*) AS c" in _sql("MATCH (n) RETURN count(*) AS c")
    assert "COUNT(DISTINCT" in _sql("MATCH (n) RETURN count(DISTINCT n.a) AS c")


def test_480_m11_btrim_ltrim_rtrim_of_a_character_trim_that_character():
    assert "TRIM(BOTH 'x' FROM CAST('xax' AS VARCHAR(256)))" in _sql("RETURN btrim('xax', 'x') AS r")
    assert "TRIM(LEADING 'x' FROM CAST('xax' AS VARCHAR(256)))" in _sql("RETURN ltrim('xax', 'x') AS r")
    assert "TRIM(TRAILING 'x' FROM CAST('xax' AS VARCHAR(256)))" in _sql("RETURN rtrim('xax', 'x') AS r")
    assert _sql("RETURN btrim(null, 'x') AS r").strip() == "SELECT NULL AS r"


@pytest.mark.parametrize("q", ["RETURN btrim('xax', 'xy') AS r", "RETURN ltrim('a', '') AS r", "MATCH (n:P) RETURN rtrim('a', n.c) AS r"])
def test_480_m11_a_trim_character_that_is_not_one_written_character_is_a_named_error(q):
    with pytest.raises(SyntaxError, match="InvalidArgumentValue: \\w+\\(\\) takes the character to trim as one character"):
        _sql(q)


@pytest.mark.parametrize("fn", ["date", "datetime", "localdatetime", "time", "localtime", "duration"])
@pytest.mark.parametrize("arg", ["1", "1.5", "true", "[1]"])
def test_480_m11_a_temporal_constructor_of_a_number_boolean_or_list_is_a_type_error(fn, arg):
    with pytest.raises(SyntaxError, match=f"InvalidArgumentType: {fn}\\(\\) takes a string or a map"):
        _sql(f"RETURN {fn}({arg}) AS r")
