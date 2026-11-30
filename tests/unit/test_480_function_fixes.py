"""4.8.0: the function names the translator accepted that nothing implemented, and the functions that answered wrongly.

Found by running every accepted function name with a known answer (tests/e2e/test_480_function_catalog_e2e.py):

* `toIntegerList`, `toFloatList`, `toBooleanList`, `toStringList` are the scalar conversion of each element, for a list
  written in the query or a parameter's; a list read from a row is a named error (IVG has no SQL function that maps one
  over a stored list).
* `values`, `tolist`, `valueType`, `point`, `distance`, `normalize` are refused by name.
* `isNaN`, `isInfinite` answered the number 1 or 0 (a boolean now) and 0 for null (null now); `toBoolean(null)` answered
  false, `isEmpty(null)` true, `labels(null)` the empty list and `tail(null)` an SQL error: each is null, as the manual
  says.
* `date('2020-05-17')` and the other temporal constructors of a literal answered `SELECT '2020-05-17' AS r`, which IRIS
  reads back as 2020 (or 0, for text) when an earlier statement of the session cached the same text with a number.
* `vector_distance([..], [..])` and `vector_distance(n, v, 'COSINE')` reached IRIS as invalid SQL; `duration.nosuch(..)`
  reached it as `DURATION.NOSUCH(..)`.
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher.parser import CypherParseError, parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _sql(query, params=None):
    r = translate_to_sql(parse_query(query), params or {})
    return "\n".join(r.sql) if isinstance(r.sql, list) else r.sql


@pytest.mark.parametrize(
    "q,elems",
    [
        ("RETURN toIntegerList(['1', 'x', null, 2.7]) AS r", 4),
        ("RETURN toFloatList(['1.5', 'x', 2]) AS r", 3),
        ("RETURN toBooleanList(['true', 'x', null]) AS r", 3),
        ("RETURN toStringList([1, null, true]) AS r", 3),
    ],
)
def test_480_a_conversion_list_of_a_literal_list_converts_each_element(q, elems):
    sql = _sql(q)
    assert "JSON_ARRAY(" in sql or "'[' ||" in sql, sql
    assert "TOINTEGERLIST" not in sql.upper() and "TOFLOATLIST" not in sql.upper()
    assert "TOSTRINGLIST" not in sql.upper() and "TOBOOLEANLIST" not in sql.upper()


def test_480_a_conversion_list_of_a_nested_list_or_map_element_is_a_null_element():
    """The manual: an element that cannot be converted is null in the list returned."""
    assert _sql("RETURN toIntegerList([[1], {a: 1}, '3']) AS r").count("NULL") >= 2


def test_480_a_conversion_list_of_a_parameter_list_converts_each_element():
    sql = _sql("RETURN toIntegerList($l) AS r", {"l": ["4", "y", None]})
    assert "JSON_ARRAY(" in sql or "'[' ||" in sql, sql


@pytest.mark.parametrize("fn", ["toIntegerList", "toFloatList", "toBooleanList", "toStringList"])
def test_480_a_conversion_list_of_null_is_null(fn):
    assert _sql(f"RETURN {fn}(null) AS r").strip() == "SELECT NULL AS r"


@pytest.mark.parametrize("fn", ["toIntegerList", "toFloatList", "toBooleanList", "toStringList"])
@pytest.mark.parametrize("arg", ["5", "'abc'", "{a: 1}", "true"])
def test_480_a_conversion_list_of_a_value_that_is_no_list_is_a_type_error(fn, arg):
    with pytest.raises(SyntaxError, match=f"InvalidArgumentType: {fn}\\(\\) takes a list"):
        _sql(f"RETURN {fn}({arg}) AS r")


@pytest.mark.parametrize("fn", ["toIntegerList", "toFloatList", "toBooleanList", "toStringList"])
@pytest.mark.parametrize("arg", ["n.tags", "collect(n.a)", "keys(n)"])
def test_480_a_conversion_list_of_a_list_read_from_a_row_is_a_named_error(fn, arg):
    with pytest.raises(SyntaxError, match=f"UnsupportedFunction: {fn}\\(\\) is not supported for a list read from"):
        _sql(f"MATCH (n:P) RETURN {fn}({arg}) AS r")


@pytest.mark.parametrize("fn", ["toIntegerList", "toFloatList", "toBooleanList", "toStringList"])
def test_480_a_conversion_list_with_no_or_two_arguments_is_refused_by_arity(fn):
    for q in (f"RETURN {fn}() AS r", f"RETURN {fn}([1], [2]) AS r"):
        with pytest.raises(CypherParseError, match="InvalidNumberOfArguments"):
            _sql(q)


@pytest.mark.parametrize("name", ["values", "tolist", "valueType", "point", "distance", "normalize"])
def test_480_a_refused_name_is_a_named_error_that_says_it_is_not_supported(name):
    with pytest.raises(SyntaxError, match=f"UnsupportedFunction: {name.lower()}\\(\\) is not supported by IVG: \\w"):
        _sql(f"RETURN {name}(1) AS r")


@pytest.mark.parametrize("q", ["RETURN isNaN(null) AS r", "RETURN isInfinite(null) AS r", "RETURN toBoolean(null) AS r",
                               "RETURN toBooleanOrNull(null) AS r", "RETURN isEmpty(null) AS r", "RETURN labels(null) AS r",
                               "RETURN tail(null) AS r"])
def test_480_a_null_literal_in_is_null_out(q):
    assert _sql(q).strip() == "SELECT NULL AS r"


@pytest.mark.parametrize("fn", ["isNaN", "isInfinite", "isEmpty", "tail"])
def test_480_a_null_valued_column_in_is_null_out(fn):
    """A column that holds null (an OPTIONAL MATCH's, a property a node lacks) is null too, not 0, 1 or a failed UDF."""
    sql = _sql(f"MATCH (n:P) RETURN {fn}(n.v) AS r")
    assert "IS NULL THEN NULL" in sql, sql


def test_480_a_isnan_and_isinfinite_of_a_parameter_name_it_once():
    """`x` repeated would take two parameters for one; the parameter's own value is read, once."""
    for fn in ("isNaN", "isInfinite"):
        r = translate_to_sql(parse_query(f"RETURN {fn}($x) AS r"), {"x": 1.5})
        sql = "\n".join(r.sql) if isinstance(r.sql, list) else r.sql
        assert sql.count("?") == sum(len(p) for p in r.parameters), (sql, r.parameters)


@pytest.mark.parametrize(
    "q",
    [
        "RETURN date('2020-05-17') AS r",
        "RETURN datetime('2020-05-17T12:34:56Z') AS r",
        "RETURN localdatetime('2020-05-17T12:34:56') AS r",
        "RETURN time('12:34:56Z') AS r",
        "RETURN localtime('12:34:56') AS r",
        "RETURN duration('P1D') AS r",
        "RETURN duration.between(date('2020-01-01'), date('2020-02-01')) AS r",
        "RETURN date({year: 2020, month: 5, day: 17}) AS r",
    ],
)
def test_480_a_temporal_constant_in_a_select_list_is_cast_to_text(q):
    """A bare `SELECT '2020-05-17' AS r` is a number or 0 once the session ran `SELECT 5 AS r`: IRIS caches the
    statement with the literal replaced by a parameter, typed by the first value it saw. The CAST keeps the text."""
    sql = _sql(q).strip()
    assert re.fullmatch(r"SELECT CAST\('[^']*' AS VARCHAR\(\d+\)\) AS r", sql), sql


def test_480_a_temporal_constant_inside_another_expression_is_not_wrapped_twice():
    sql = _sql("RETURN date.truncate('month', date('2020-05-17')) AS r").strip()
    assert re.fullmatch(r"SELECT CAST\('2020-05-01' AS VARCHAR\(\d+\)\) AS r", sql), sql


@pytest.mark.parametrize("q", ["RETURN vector_distance([1.0, 2.0], [3.0, 4.0]) AS r",
                               "RETURN vector_similarity([1.0, 2.0], [3.0, 4.0]) AS r",
                               "MATCH (n:P) RETURN vector_distance(n, [1.0], 'COSINE') AS r",
                               "MATCH (n:P) RETURN ivg.vector_similarity(n, [1.0], [2.0]) AS r"])
def test_480_a_vector_function_that_is_not_a_node_and_a_vector_is_a_named_error(q):
    with pytest.raises(SyntaxError, match="InvalidArgumentType: .*vector_(distance|similarity)\\(\\) takes a node and a query vector"):
        _sql(q)


def test_480_a_vector_function_of_a_node_and_a_vector_still_translates():
    assert "VECTOR_COSINE" in _sql("MATCH (n:P) RETURN vector_distance(n, [1.0, 0.0]) AS r")
    assert "VECTOR_COSINE" in _sql("MATCH (n:P) RETURN vector_similarity(n, $v) AS r", {"v": [1.0, 0.0]})


@pytest.mark.parametrize("q", ["RETURN duration.nosuch(1) AS r", "RETURN duration.realtime() AS r",
                               "RETURN duration.truncate('day', duration('P1D')) AS r"])
def test_480_a_duration_function_the_manuals_do_not_define_is_unknown(q):
    with pytest.raises(SyntaxError, match="UnknownFunction: Unknown function 'duration\\."):
        _sql(q)


@pytest.mark.parametrize("fn", ["nodes", "relationships"])
def test_480_a_nodes_or_relationships_of_no_path_is_a_named_error(fn):
    with pytest.raises(SyntaxError, match=f"InvalidArgumentType: {fn}\\(\\) takes a path"):
        _sql(f"RETURN {fn}('abc') AS r")
