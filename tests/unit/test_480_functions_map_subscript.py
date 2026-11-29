"""4.8.0 m17, m18: a map read by a string subscript.

m17: `RETURN {a: 1}['a']` (and `n.m['a']`, any base that is not a variable) was JSON_ARRAYGET(map, CAST('a' AS INTEGER)):
a list's index read of a map.
m18: `WITH {a: 1} AS m, 'a' AS k RETURN m[k]` was an unconditional type error: the key, bound to a string by a WITH, was
read as a non-integer list index. The forms through UNWIND, a parameter or a literal key already read the map.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _sql(query, params=None):
    r = translate_to_sql(parse_query(query), params or {})
    return "\n".join(r.sql) if isinstance(r.sql, list) else r.sql


def test_480_m17_a_map_literal_read_by_its_key_is_that_entry():
    assert _sql("RETURN {a: 1}['a'] AS r").splitlines()[0] == "SELECT 1 AS r"
    assert _sql("RETURN {a: 1, b: 'x'}['b'] AS r").splitlines()[0] == "SELECT CAST('x' AS VARCHAR(256)) AS r"


def test_480_m17_a_key_the_map_lacks_is_null():
    assert _sql("RETURN {a: 1}['b'] AS r").splitlines()[0] == "SELECT NULL AS r"


def test_480_m17_only_the_entry_that_is_read_is_translated():
    """`{a: $x, b: $y}['a']` binds one marker: the entry's, not the map's."""
    r = translate_to_sql(parse_query("RETURN {a: $x, b: $y}['a'] AS r"), {"x": 1, "y": 2})
    assert r.sql if isinstance(r.sql, str) else r.sql[0]
    assert "JSON_ARRAYGET" not in str(r.sql)


def test_480_m17_a_stored_map_read_by_a_string_key_is_a_json_value_not_a_list_index():
    sql = _sql("MATCH (n:P) RETURN n.m['a'] AS r")
    assert "JSON_VALUE(%EXACT(p2.val), '$.a')" in sql, sql
    assert "JSON_ARRAYGET" not in sql, sql


def test_480_m17_a_list_read_by_a_string_key_is_still_a_type_error_at_run_time():
    sql = _sql("RETURN [1, 2]['a'] AS r")
    assert "InvalidArgumentType: a list index must be an integer" in sql, sql


def test_480_m17_integer_subscripts_are_unchanged():
    assert "SELECT 1 AS r" in _sql("RETURN [1, 2][0] AS r")
    assert "CY_LIST_ELEM(%EXACT(p2.val), 1)" in _sql("MATCH (n:P) RETURN n.xs[1] AS r")


def test_480_m18_a_string_key_a_with_bound_reads_the_map():
    sql = _sql("WITH {a: 1} AS m, 'a' AS k RETURN m[k] AS r")
    assert "JSON_VALUE(Stage1.m, '$.' || CAST((Stage1.k) AS VARCHAR(3641144)))" in sql, sql
    assert "WHEN SUBSTRING(Stage1.m, 1, 1) = '{'" in sql, sql  # a list there is still the type error, at run time


def test_480_m18_an_integer_key_of_a_map_is_still_refused():
    with pytest.raises(TypeError, match="MapElementAccessByNonString"):
        _sql("WITH {a: 1} AS m, 1 AS k RETURN m[k] AS r")
