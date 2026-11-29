"""4.8.0 m12, m13, m14, m15, m16: scalar function arity and the percentile argument.

The manual gives each scalar function a signature. At 4.7.2 a call that did not fit it was never checked: `toString(1, 2)`
dropped its 2, `abs()` and `substring('a')` became invalid SQL, `coalesce()` and `split('a')` answered NULL, `range(1)`
answered `[]`, and `substring()`, `toString()`, `toInteger()`, `toFloat()`, `toBoolean()` raised a Python IndexError. The
TCK lists InvalidNumberOfArguments for procedures only; for functions the manual's signatures decide, and the call is
refused at compile time with that name.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher.parser import CypherParseError, parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _sql(query, params=None):
    r = translate_to_sql(parse_query(query), params or {})
    return "\n".join(r.sql) if isinstance(r.sql, list) else r.sql


@pytest.mark.parametrize(
    "q",
    [
        "RETURN toString(1, 2) AS r",
        "RETURN substring() AS r",
        "RETURN toString() AS r",
        "RETURN toInteger() AS r",
        "RETURN toFloat() AS r",
        "RETURN toBoolean() AS r",
        "RETURN abs() AS r",
        "RETURN abs(1, 2) AS r",
        "RETURN substring('a') AS r",
        "RETURN substring('a', 1, 2, 3) AS r",
        "RETURN coalesce() AS r",
        "RETURN split('a') AS r",
        "RETURN replace('a', 'b') AS r",
        "RETURN left('a') AS r",
        "RETURN range(1) AS r",
        "RETURN range(1, 2, 3, 4) AS r",
        "RETURN size() AS r",
        "RETURN size([1], [2]) AS r",
        "RETURN head() AS r",
        "RETURN toUpper('a', 'b') AS r",
        "RETURN atan2(1) AS r",
        "RETURN rand(1) AS r",
        "RETURN pi(1) AS r",
        "RETURN id() AS r",
    ],
)
def test_480_m12_a_call_that_fits_no_signature_is_refused_at_compile_time(q):
    with pytest.raises(CypherParseError, match="InvalidNumberOfArguments: \\w+\\(\\) takes"):
        _sql(q)


@pytest.mark.parametrize(
    "q",
    [
        "RETURN toString(1) AS r",
        "RETURN substring('abc', 1) AS r",
        "RETURN substring('abc', 1, 1) AS r",
        "RETURN coalesce(null) AS r",
        "RETURN coalesce(null, 1, 2, 3) AS r",
        "RETURN range(1, 3) AS r",
        "RETURN range(1, 3, 2) AS r",
        "RETURN split('a,b', ',') AS r",
        "RETURN replace('a', 'b', 'c') AS r",
        "RETURN left('abc', 1) AS r",
        "RETURN rand() AS r",
        "RETURN pi() AS r",
        "RETURN e() AS r",
        "RETURN timestamp() AS r",
        "RETURN randomUUID() AS r",
        "RETURN atan2(1, 2) AS r",
        "RETURN trim('  a ') AS r",
        "MATCH (n) RETURN size(n.a) AS r, id(n) AS i, labels(n) AS l, keys(n) AS k",
    ],
)
def test_480_m12_a_call_that_fits_its_signature_translates(q):
    assert _sql(q)


def test_480_m12_the_message_names_the_function_the_count_and_the_expected():
    with pytest.raises(CypherParseError) as e:
        _sql("RETURN toString(1, 2) AS r")
    assert "InvalidNumberOfArguments: toString() takes 1 argument, got 2" in str(e.value)
    with pytest.raises(CypherParseError) as e:
        _sql("RETURN substring() AS r")
    assert "substring() takes 2 to 3 arguments, got 0" in str(e.value)
    with pytest.raises(CypherParseError) as e:
        _sql("RETURN coalesce() AS r")
    assert "coalesce() takes at least 1 argument, got 0" in str(e.value)


# --- m15, m16: the percentile -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("fn", ["percentileCont", "percentileDisc"])
@pytest.mark.parametrize("p", [None, [], "x", {}, True])
def test_480_m15_a_percentile_that_is_no_number_is_a_named_error(fn, p):
    with pytest.raises(SyntaxError, match="InvalidArgumentType: percentile\\w+\\(\\) takes a number"):
        _sql(f"UNWIND [1] AS x RETURN {fn}(x, $p) AS r", {"p": p})


def test_480_m15_a_literal_percentile_that_is_no_number_is_a_named_error():
    with pytest.raises(SyntaxError, match="InvalidArgumentType"):
        _sql("UNWIND [1] AS x RETURN percentileCont(x, 'half') AS r")


@pytest.mark.parametrize("p,text", [(0.5, "0.5"), (1, "1.0"), (0, "0.0")])
def test_480_m15_a_numeric_percentile_is_inlined_for_the_udf(p, text):
    sql = _sql("UNWIND [1] AS x RETURN percentileCont(x, $p) AS r", {"p": p})
    assert f"Percentile_PCONT(JSON_ARRAYAGG(CAST(u0.x AS DOUBLE)), {text})" in sql, sql


@pytest.mark.parametrize("p", [1.5, -1, 1000])
def test_480_m16_a_percentile_out_of_range_is_the_udfs_run_time_error(p):
    """TCK Aggregation6 [3]-[5]: `ArgumentError: NumberOutOfRange` raised at run time, from the percentile function the
    SQL calls (iris_src/src/IVG/Percentile.cls), and not at compile time: with no row to aggregate nothing is raised."""
    sql = _sql("UNWIND [1] AS x RETURN percentileDisc(x, $p) AS r", {"p": p})
    assert "Percentile_PDISC(" in sql and f"{float(p)}" in sql, sql
