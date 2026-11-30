"""4.8.0 m08: `duration.between` / `inMonths` / `inDays` / `inSeconds` with an argument that is not a literal constructor.

At 4.7.2 only two literal constructors folded; anything else (a name a WITH bound, a property) translated to `SELECT
NULL`: every row answered null, whatever it held. A name a WITH bound to a constant temporal now folds as the literal
does; a value only the row knows is a named Cypher error (IVG has no SQL that computes a duration between two stored
values); null still propagates (TCK Temporal10 [13]).
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _sql(query, params=None):
    r = translate_to_sql(parse_query(query), params or {})
    return "\n".join(r.sql) if isinstance(r.sql, list) else r.sql


@pytest.mark.parametrize(
    "fn,lhs,rhs,answer",
    [
        ("between", "2020-01-01", "2020-02-01", "P1M"),
        ("inMonths", "2020-01-01", "2020-04-15", "P3M"),
        ("inDays", "2020-01-01", "2020-02-01", "P31D"),
        ("inSeconds", "2020-01-01", "2020-01-02", "PT24H"),
    ],
)
def test_480_m08_a_with_bound_date_folds_as_the_literal_does(fn, lhs, rhs, answer):
    """`WITH date(..) AS d RETURN duration.f(d, date(..))` answers what the same call with two literals does."""
    literal = _sql(f"RETURN duration.{fn}(date('{lhs}'), date('{rhs}')) AS r")
    assert f"'{answer}'" in literal, literal
    bound = _sql(f"WITH date('{lhs}') AS d RETURN duration.{fn}(d, date('{rhs}')) AS r")
    assert f"SELECT CAST('{answer}' AS VARCHAR(256)) AS r" in bound, bound


def test_480_m08_either_side_and_a_chain_of_withs():
    sql = _sql("WITH date('2020-02-01') AS e, date('2020-01-01') AS d WITH d AS d2, e AS e2 "
               "RETURN duration.inDays(d2, e2) AS r")
    assert "SELECT CAST('P31D' AS VARCHAR(256)) AS r" in sql, sql
    # reversed: negative, as the literal form is
    sql = _sql("WITH date('2020-02-01') AS e, date('2020-01-01') AS d RETURN duration.inDays(e, d) AS r")
    assert "SELECT CAST('P-31D' AS VARCHAR(256)) AS r" in sql, sql


def test_480_m08_a_with_bound_datetime():
    sql = _sql("WITH localdatetime('2018-01-01T12:00') AS a RETURN duration.between(a, localdatetime('2018-01-02T10:00')) AS r")
    assert "SELECT CAST('PT22H' AS VARCHAR(256)) AS r" in sql, sql


@pytest.mark.parametrize("fn", ["between", "inMonths", "inDays", "inSeconds"])
@pytest.mark.parametrize(
    "q",
    [
        "MATCH (a:P), (b:P) RETURN duration.{fn}(a.born, b.born) AS r",
        "MATCH (a:P) RETURN duration.{fn}(a.born, date('2020-02-01')) AS r",
        "MATCH (a:P) WITH a, date('2020-01-01') AS d RETURN duration.{fn}(a.born, d) AS r",
        "UNWIND [date('2020-01-01')] AS d RETURN duration.{fn}(d, date('2020-02-01')) AS r",
        "RETURN duration.{fn}($a, $b) AS r",
    ],
)
def test_480_m08_a_value_only_the_row_knows_is_a_named_error_not_null(fn, q):
    with pytest.raises(SyntaxError, match=f"UnsupportedFunction: duration.{fn.lower()}\\(\\)"):
        _sql(q.format(fn=fn), {"a": "2020-01-01", "b": "2020-02-01"})


@pytest.mark.parametrize("fn", ["between", "inMonths", "inDays", "inSeconds"])
def test_480_m08_null_propagates(fn):
    for args in ("null, null", "null, date('2020-01-01')", "date('2020-01-01'), null", "date(null), date('2020-01-01')"):
        assert "SELECT NULL AS r" in _sql(f"RETURN duration.{fn}({args}) AS r"), args


def test_480_m08_a_rebound_name_is_not_the_old_constant():
    """`WITH d` after the WITH that bound it keeps it; a WITH that drops it, and a name the query rebinds to a
    property, do not."""
    with pytest.raises(SyntaxError, match="UnsupportedFunction"):
        _sql("MATCH (a:P) WITH date('2020-01-01') AS d, a WITH a.born AS d RETURN duration.inDays(d, date('2020-02-01')) AS r")
