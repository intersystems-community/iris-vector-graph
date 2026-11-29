"""4.8.0: numbers answered as text or as the wrong number type. No database is used: parse and translate only;
tests/e2e/test_480_call_e2e.py asks the same questions of one."""

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _translate(query, params=None):
    return translate_to_sql(parse_query(query), dict(params or {}))


def _sql(query, params=None):
    r = _translate(query, params)
    return r.sql if isinstance(r.sql, str) else "\n".join(str(s) for s in r.sql)


def test_coalesce_of_constants_is_the_first_one_that_is_not_null_as_it_is():
    sql = _sql("RETURN coalesce(null, 7) AS c")
    assert "COALESCE" not in sql.upper() and "VARCHAR" not in sql and "7" in sql
    assert "VARCHAR" in _sql("RETURN coalesce(null, 'a') AS c")  # a string stays a string
    assert "DOUBLE" in _sql("RETURN coalesce(null, 2.5) AS c")
    assert "NULL AS c" in _sql("RETURN coalesce(null, null) AS c")


def test_coalesce_of_a_boolean_constant_is_read_back_as_a_boolean():
    r = _translate("RETURN coalesce(null, true) AS c")
    assert "c" in r.bool_expr_columns


def test_a_known_parameter_among_coalesce_arguments_is_its_value():
    # a `?` among the arguments sent the call down the path that casts each to VARCHAR
    # the value stays a bind (test_480_coalesce_param_bind.py): the first argument is the answer, read as the value it is
    sql = _sql("MATCH (n:L) RETURN coalesce($v, n.a) AS c", {"v": 7})
    assert "CY_TYPED(?)" in sql and "CAST(? AS VARCHAR" not in sql, sql
    sql = _sql("MATCH (n:L) RETURN coalesce($v, n.a) AS c", {"v": None})
    assert "COALESCE(CAST" not in sql and "CY_TYPED" in sql
    sql = _sql("MATCH (n:L) RETURN coalesce(n.a, $v, 9) AS c", {"v": None})
    assert "COALESCE(CAST" not in sql
    # a null parameter is left out of the arguments, and the arguments after a value that is not null are not read
    assert "n.a" not in _sql("MATCH (n:L) RETURN coalesce($v, $w) AS c", {"v": None, "w": 5})


def test_a_map_read_by_a_string_key_is_decoded_as_the_map_access_is():
    for q in ("WITH {a: 1} AS m, 'a' AS k RETURN m[k] AS v", "WITH {a: 1} AS m RETURN m['a'] AS v"):
        assert "v" in _translate(q).map_text_columns, q
    assert "v" not in _translate("WITH [1, 2] AS l RETURN l[0] AS v").map_text_columns


def test_reduce_over_integers_is_an_integer_and_over_a_float_start_a_float():
    assert "r" in _translate("RETURN reduce(s = 0, x IN [1, 2, 3] | s + x) AS r").int_expr_columns
    assert "r" in _translate("RETURN reduce(s = 0.0, x IN [1, 2, 3] | s + x) AS r").float_expr_columns
    assert "r" in _translate("RETURN reduce(s = 0, x IN [1, 2.5] | s + x) AS r").float_expr_columns
    # a list a row holds: read as sum() reads it, a whole number as an integer
    assert "r" in _translate("UNWIND [[1, 2], [3]] AS l RETURN reduce(s = 0, x IN l | s + x) AS r").sum_expr_columns


def test_reduce_over_a_list_written_in_the_query_is_worked_out_whatever_its_step():
    # the SQL sums, which `s * x` is not: 24 was answered as 1
    assert "24" in _sql("RETURN reduce(s = 1, x IN [2, 3, 4] | s * x) AS r")
    assert "'ab'" in _sql("RETURN reduce(s = '', x IN ['a', 'b'] | s + x) AS r")
    assert "24" in _sql("RETURN reduce(s = 1, x IN $l | s * x) AS r", {"l": [2, 3, 4]})


def test_reduce_over_a_list_a_row_holds_refuses_a_step_it_cannot_sum():
    import pytest

    with pytest.raises(SyntaxError, match="acc \\+ <expression of x>"):
        _translate("UNWIND [[1, 2]] AS l RETURN reduce(s = 1, x IN l | s * x) AS r")
    _translate("UNWIND [[1, 2]] AS l RETURN reduce(s = 1, x IN l | s + x * 2) AS r")


def test_a_relationship_property_computed_from_a_row_keeps_its_float():
    # the stage column is DOUBLE: JSON_ARRAY spelled 3.0 as 3, which a read answers as the integer
    sql = _sql("MATCH (a:L {id: 'p'}), (b:L {id: 'q'}) CREATE (a)-[r:T {w: a.i * 1.0}]->(b)")
    assert "CY_JSON_NUM(_ge.__dyn0)" in sql
