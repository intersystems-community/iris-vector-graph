"""4.8.0 m01: `round(x, precision [, mode])` keeps the precision and the mode (the translation was ROUND(x, 0)).

Translate-level; the live answers (`round(3.14159, 2)` is 3.14) are in tests/e2e/test_480_functions_e2e.py.
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _sql(query, params=None):
    r = translate_to_sql(parse_query(query), params or {})
    return "\n".join(r.sql) if isinstance(r.sql, list) else r.sql


def test_480_m01_round_binds_the_precision_as_the_scale():
    """`round(3.14159, 2)` is ROUND(3.14159, 2): the second argument is the scale, not a dropped 0."""
    assert "ROUND(3.14159, 2)" in _sql("RETURN round(3.14159, 2) AS r")
    assert "ROUND(Stage1.x, 2)" in _sql("WITH 3.14159 AS x RETURN round(x, 2) AS r")
    assert "ROUND(1234.5, -2)" in _sql("RETURN round(1234.5, -2) AS r")


def test_480_m01_round_one_argument_is_unchanged():
    assert "ROUND(2.5, 0)" in _sql("RETURN round(2.5) AS r")


def test_480_m01_round_precision_may_be_a_parameter():
    sql = _sql("RETURN round($v, $p) AS r", {"v": 2.345, "p": 1})
    assert re.search(r"ROUND\(\?, \?\)", sql), sql


@pytest.mark.parametrize(
    "mode,needle",
    [
        ("UP", "CEILING("),
        ("DOWN", "FLOOR("),
        ("CEILING", "CEILING(__rnd.v * 100)"),
        ("FLOOR", "FLOOR(__rnd.v * 100)"),
        ("HALF_DOWN", "> 0.5"),
        ("HALF_EVEN", "MOD(FLOOR("),
    ],
)
def test_480_m01_round_mode_scales_by_the_precision_and_back(mode, needle):
    """Each mode but HALF_UP scales by 10^precision (100), rounds as the mode says, and divides back."""
    sql = _sql(f"RETURN round(2.675, 2, '{mode}') AS r")
    assert needle in sql, sql
    assert sql.count("/ 100 AS DOUBLE") == 1, sql


def test_480_m01_round_half_up_mode_is_the_default_round():
    assert "ROUND(3.14159, 2)" in _sql("RETURN round(3.14159, 2, 'half_up') AS r")


def test_480_m01_round_a_marker_in_the_value_is_named_once():
    """A mode's SQL reads `x` several times; it sits in a derived table of its own, so its `?` appears once."""
    sql = _sql("RETURN round($v, 1, 'HALF_EVEN') AS r", {"v": 2.25})
    assert sql.count("?") == 1, sql


@pytest.mark.parametrize(
    "q,named",
    [
        ("RETURN round(2.5, 1.5) AS r", "InvalidArgumentType"),
        ("RETURN round(2.5, 'a') AS r", "InvalidArgumentType"),
        ("RETURN round(2.5, 1, 'SIDEWAYS') AS r", "InvalidArgumentValue"),
        ("RETURN round(2.5, 1, 3) AS r", "InvalidArgumentType"),
        ("RETURN round(2.5, 1, 'UP', 1) AS r", "InvalidNumberOfArguments"),
        ("RETURN round(2.5, 40, 'UP') AS r", "NumberOutOfRange"),
        ("RETURN round(2.5, $p, 'UP') AS r", "InvalidArgumentType"),
    ],
)
def test_480_m01_round_bad_arguments_are_cypher_errors(q, named):
    with pytest.raises(SyntaxError, match=named):
        _sql(q, {"p": 1})
