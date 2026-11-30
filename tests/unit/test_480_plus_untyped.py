"""4.8.0: `+` over an operand whose type only the row knows decides on the value at run time.

`MATCH (a:SYA) WITH a.k AS x CALL (x) { RETURN x + 'z' AS y } RETURN x, y` answered y = '["a1","z"]'; `l[0] + l[1]` of
two strings, `coalesce(..) + coalesce(..)` and `$a + $b` of two strings answered 0 (SQL's numeric `+`). Nothing here runs
SQL; the live counterpart, with the answers of eight pairs of values for each source below on both routes, is
tests/e2e/test_480_plus_untyped_e2e.py. What these pin is the shape of the statement, per operand source:

* a one-element list holding the string (`'["z"]'`) reaches LIST_CONCAT only behind a test that the other operand is a
  list (`= '['`): LIST_CONCAT of a scalar and that list is a list, and the operand may be text;
* the CASE that tests for a list is not preceded by `x IS NULL THEN NULL WHEN` on the same outer column: IRIS 2026.3
  answered that CASE's list branch for a text value read inside a correlated subquery (measured: '["a1","z"]');
* SQL's `+` between two untyped operands is guarded by an ISNUMERIC test (strings and lists go to CY_ARITH), and
  a text parameter beside a text parameter is joined, never added.
"""

from __future__ import annotations

import re

import pytest

from tests.unit.cm_support_480 import statements

SOURCES = {
    "call_import_beside_string": ("MATCH (a:SYA) WITH a.k AS x CALL (x) { RETURN x + 'z' AS y } RETURN x, y", {}),
    "call_import_two_columns": ("MATCH (n:PUA) WITH n.a AS a, n.b AS b CALL (a, b) { RETURN a + b AS r } RETURN r", {}),
    "call_column": ("CALL () { MATCH (m:PUA {id: 'n'}) RETURN m.a AS a, m.b AS b } RETURN a + b AS r", {}),
    "with_property": ("MATCH (n:PUA) WITH n.a AS a, n.b AS b RETURN a + b AS r", {}),
    "unwind": ("UNWIND ['a'] AS a UNWIND ['b'] AS b RETURN a + b AS r", {}),
    "map_element": ("WITH {a: 'a', b: 'b'} AS m RETURN m.a + m.b AS r", {}),
    "list_element": ("WITH ['a', 'b'] AS l RETURN l[0] + l[1] AS r", {}),
    "coalesce": ("RETURN coalesce(null, 'a') + coalesce(null, 'b') AS r", {}),
    "case": ("RETURN CASE WHEN 1 = 1 THEN 'a' END + CASE WHEN 1 = 1 THEN 1 END AS r", {}),
    "parameter": ("RETURN $a + $b AS r", {"a": "a", "b": "b"}),
    "parameter_beside_number": ("RETURN $a + 1 AS r", {"a": "a"}),
    "function_result": ("MATCH (n:PUA) RETURN head(n.l) + last(n.l) AS r", {}),
    "collect_subquery": ("MATCH (s:PUA {id: 's'}) RETURN COLLECT { MATCH (s)-[:PUR]->(m) RETURN m.a } + 'b' AS r", {}),
    "quantified_group": (
        "MATCH (:PUA {id: 's'}) ((x)-[:PUR]->(y)){1} (t) RETURN head([v IN y | v.a]) + head([v IN y | v.b]) AS r",
        {},
    ),
    "map_element_beside_string": ("MATCH (n:PUA) WITH {a: n.a} AS m RETURN m.a + 'z' AS r", {}),
    "coalesce_beside_string": ("MATCH (n:PUA) RETURN coalesce(n.a, 'q') + 'z' AS r", {}),
}


def _sql(name):
    query, params = SOURCES[name]
    return "\n".join(statements(query, params))


def _closed(text):
    """True when the parenthesis that opened just before `text` is closed inside it."""
    depth = 0
    for ch in _without_strings(text):
        depth += (ch == "(") - (ch == ")")
        if depth < 0:
            return True
    return False


def _without_strings(sql):
    return re.sub(r"'(?:[^']|'')*'", "''", sql)


# a COLLECT subquery is a list the statement builds: its LIST_CONCAT needs no test of the row's value
@pytest.mark.parametrize("name", [n for n in SOURCES if n != "collect_subquery"])
def test_a_one_element_list_of_a_string_reaches_list_concat_only_behind_a_list_test(name):
    sql = _sql(name)
    for m in re.finditer(r"'\[\"(?:[^']|'')*\"\]'", sql):  # a one-element JSON list literal holding a string
        before = sql[: m.start()]
        call = before.rfind("LIST_CONCAT(")
        if call == -1 or _closed(before[call + len("LIST_CONCAT(") :]):
            continue  # not an argument of a LIST_CONCAT
        case_start = before.rfind("CASE WHEN", 0, call)
        assert case_start != -1 and "= '['" in before[case_start:call], (name, sql)


@pytest.mark.parametrize("name", SOURCES)
def test_the_list_test_is_not_behind_an_is_null_when_on_the_same_column(name):
    sql = _sql(name)
    assert not re.search(r"IS NULL THEN NULL WHEN SUBSTRING\(CAST\(", sql), sql


@pytest.mark.parametrize("name", SOURCES)
def test_sql_plus_between_untyped_operands_is_behind_an_isnumeric_test(name):
    sql = _without_strings(_sql(name))
    if re.search(r"[\w)] \+ [\w(]", sql):
        assert "ISNUMERIC(" in sql, sql


@pytest.mark.parametrize("name", ["parameter", "parameter_beside_number"])
def test_a_text_parameter_beside_a_scalar_is_joined_as_text(name):
    sql = _sql(name)
    assert "||" in sql and " + " not in sql, sql


@pytest.mark.parametrize(
    "name",
    ["map_element", "list_element", "coalesce", "case", "function_result", "map_element_beside_string",
     "coalesce_beside_string", "quantified_group"],
)
def test_an_untyped_operand_is_decided_by_the_value_the_row_holds(name):
    sql = _sql(name)
    assert "CY_ARITH(" in sql or "LIST_CONCAT(" in sql, sql
    # the column reads through CY_TYPED: a number keeps its type (1.5 + 2 answered 4), a list its JSON
    assert "CY_TYPED(" in sql, sql


def test_a_call_column_that_reads_through_cy_typed_is_a_plain_column_in_the_subquery():
    # the outer + and RETURN read the column through CY_TYPED; the mark in the subquery's own column was added to as text
    # ('2' + '3' answered '\x01N2\x01N3')
    sql = _sql("call_column")
    assert not re.search(r"CY_TYPED\(%EXACT\(p\d+\.val\)\) AS [ab]\b", sql), sql
    sql = _sql("call_import_two_columns")
    assert "CY_TYPED(lat" in sql and not re.search(r"SELECT Graph_KG\.CY_TYPED\(Graph_KG\.LIST_CONCAT", sql), sql
