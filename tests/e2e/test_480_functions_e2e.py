"""4.8.0, live: the answers of the Cypher function and expression fixes (unit counterparts: tests/unit/test_480_functions*.py).

Written without a container (the laptop had none to spare) and not yet run: the first run is the lead's, on
`IVG_NAMESPACE` an IVG470*/IVG463* scratch namespace. The known answers are openCypher's, by hand:

- m07: `left('ab', 1) + left('cd', 1)` is 'ac' and `toString(1) + toString(2)` is '12' (string `+` concatenates); at
  4.7.2 the translation was SQL addition, which IRIS reads as 0 for text.
- m01: `round(3.14159, 2)` is 3.14, `round(1234.5, -2)` is 1200.0; modes: 2.5 is 2.0 HALF_EVEN and 3.0 HALF_UP, 3.5 is 4.0
  HALF_EVEN, -2.5 is -3.0 UP and FLOOR, -2.0 DOWN and CEILING, 2.0 HALF_DOWN.
- m08: `WITH date('2020-01-01') AS d RETURN duration.between(d, date('2020-02-01'))` is P1M; a property argument is the
  named error UnsupportedFunction, not a null.
"""

from __future__ import annotations

import pytest

from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

LABEL = "T480F"


@pytest.fixture(scope="module")
def engines():
    conn = ns463.connect()
    engs = ns463.engines(conn)
    ns463.rows(engs["sql"], f"MATCH (n:{LABEL}) DETACH DELETE n")
    ns463.rows(
        engs["sql"],
        f"CREATE (:{LABEL} {{id: 't480f:p', first: 'ab', last: 'cd', a: 1, b: 2, x: 3.14159, born: '2020-01-01'}})",
    )
    conn.commit()
    yield engs
    ns463.rows(engs["sql"], f"MATCH (n:{LABEL}) DETACH DELETE n")
    conn.commit()
    conn.close()


def _one(engines, route, q):
    rows = ns463.typed(ns463.rows(engines[route], q))
    assert len(rows) == 1 and len(rows[0]) == 1, rows
    return rows[0][0]


P = f"MATCH (n:{LABEL}) "


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m07_plus_of_string_functions_concatenates(engines, route):
    assert _one(engines, route, "RETURN left('ab', 1) + left('cd', 1) AS r") == ("ac", "str")
    assert _one(engines, route, P + "RETURN left(n.first, 1) + left(n.last, 1) AS r") == ("ac", "str")
    assert _one(engines, route, P + "RETURN toString(n.a) + toString(n.b) AS r") == ("12", "str")
    assert _one(engines, route, P + "RETURN toUpper(n.first) + trim(' ' + n.last) AS r") == ("ABcd", "str")
    assert _one(engines, route, P + "RETURN toString(n.a) + 1 AS r") == ("11", "str")
    assert _one(engines, route, "WITH 'ab' AS a, 'cd' AS b RETURN right(a, 1) + right(b, 1) AS r") == ("bd", "str")


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m07_numeric_plus_still_adds(engines, route):
    assert _one(engines, route, P + "RETURN size(n.first) + size(n.last) AS r") == (4, "int")


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize(
    "q,answer",
    [
        ("round(3.14159, 2)", 3.14),
        ("round(3.14159)", 3.0),
        ("round(1234.5, -2)", 1200.0),
        ("round(2.5, 0, 'HALF_EVEN')", 2.0),
        ("round(3.5, 0, 'HALF_EVEN')", 4.0),
        ("round(2.5, 0, 'HALF_UP')", 3.0),
        ("round(2.5, 0, 'HALF_DOWN')", 2.0),
        ("round(-2.5, 0, 'UP')", -3.0),
        ("round(-2.5, 0, 'DOWN')", -2.0),
        ("round(-2.5, 0, 'FLOOR')", -3.0),
        ("round(-2.5, 0, 'CEILING')", -2.0),
        ("round(2.25, 1, 'HALF_EVEN')", 2.2),
        ("round(2.35, 1, 'CEILING')", 2.4),
    ],
)
def test_480_m01_round_precision_and_mode(engines, route, q, answer):
    got = _one(engines, route, f"RETURN {q} AS r")
    assert got == (answer, "float"), (q, got)


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m01_round_of_a_property_and_a_parameter(engines, route):
    assert _one(engines, route, P + "RETURN round(n.x, 2) AS r") == (3.14, "float")
    assert _one(engines, route, P + "RETURN round(n.x, 3, 'FLOOR') AS r") == (3.141, "float")
    rows = ns463.rows(engines[route], "RETURN round($v, $p) AS r", {"v": 2.345, "p": 2})
    assert rows == [[2.35]] or rows == [[2.34]], rows  # a double 2.345 is 2.34499999...: either spelling of it, never 2.0


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m08_duration_of_a_with_bound_date(engines, route):
    q = "WITH date('2020-01-01') AS d RETURN duration.{f}(d, date('{to}')) AS r"
    assert _one(engines, route, q.format(f="between", to="2020-02-01")) == ("P1M", "str")
    assert _one(engines, route, q.format(f="inDays", to="2020-02-01")) == ("P31D", "str")
    assert _one(engines, route, q.format(f="inMonths", to="2020-04-15")) == ("P3M", "str")


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m08_duration_of_a_stored_value_is_a_named_error(engines, route):
    with pytest.raises(Exception, match="UnsupportedFunction"):
        ns463.rows(engines[route], P + "RETURN duration.between(n.born, date('2020-02-01')) AS r")


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m08_duration_of_null_is_null(engines, route):
    assert _one(engines, route, "RETURN duration.between(null, date('2020-02-01')) AS r") == (None, "NoneType")


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize(
    "q,answer",
    [
        ("l[i..]", [2, 3]),
        ("l[i..j]", [2]),
        ("l[i .. size(l)]", [2, 3]),
        ("l[0..i]", [1]),
        ("l[size(l) - 2..]", [2, 3]),
    ],
)
def test_480_m19_list_slice_with_a_variable_bound(engines, route, q, answer):
    got = ns463.rows(engines[route], f"WITH [1, 2, 3] AS l, 1 AS i, 2 AS j RETURN {q} AS r")
    assert got == [[answer]], got


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m19_list_slice_of_a_stored_list(engines, route):
    rows = ns463.rows(engines[route], "WITH $xs AS l, 1 AS i RETURN l[i..] AS r", {"xs": [10, 20, 30]})
    assert rows == [[[20, 30]]], rows


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("bound", ["..'x'", "[]..", "true..", "1.5.."])
def test_480_m20_list_slice_bound_that_is_no_integer(engines, route, bound):
    with pytest.raises(Exception, match="InvalidArgumentType"):
        ns463.rows(engines[route], f"RETURN [1, 2, 3][{bound}] AS r")


# --- m04, m05: FOREACH over nodes(p), range(), a parameter's list; a FOREACH inside a FOREACH -----------------------


@pytest.fixture()
def chain(engines):
    """T480G nodes g:a -[:R480]-> g:b, no `v` yet; removed after the test."""
    e = engines["sql"]
    ns463.rows(e, "MATCH (n:T480G) DETACH DELETE n")
    ns463.rows(e, "CREATE (:T480G {id: 'g:a'})-[:R480]->(:T480G {id: 'g:b'})")
    yield e
    ns463.rows(e, "MATCH (n:T480G) DETACH DELETE n")
    ns463.rows(e, "MATCH (n:T480H) DETACH DELETE n")


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m04_foreach_over_nodes_of_a_path_sets_both_ends(engines, chain, route):
    ns463.rows(engines[route], "MATCH p = (a:T480G)-[:R480]->(b:T480G) FOREACH (n IN nodes(p) | SET n.v = 1)")
    got = ns463.rows(chain, "MATCH (n:T480G) RETURN n.id, n.v ORDER BY n.id")
    assert got == [["g:a", 1], ["g:b", 1]], got


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m04_foreach_over_relationships_of_a_path_sets_the_edge(engines, chain, route):
    ns463.rows(engines[route], "MATCH p = (a:T480G)-[:R480]->(b:T480G) FOREACH (r IN relationships(p) | SET r.w = 7)")
    got = ns463.rows(chain, "MATCH (:T480G)-[r:R480]->(:T480G) RETURN r.w")
    assert got == [[7]], got


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m04_foreach_over_range_and_a_parameter(engines, chain, route):
    e = engines[route]
    ns463.rows(e, "FOREACH (i IN range(1, 3) | CREATE (:T480H {i: i}))")
    ns463.rows(e, "FOREACH (i IN $l | CREATE (:T480H {i: i}))", {"l": [10, 20]})
    got = ns463.rows(chain, "MATCH (n:T480H) RETURN n.i ORDER BY n.i")
    assert got == [[1], [2], [3], [10], [20]], got


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m05_nested_foreach_writes_every_pair(engines, chain, route):
    ns463.rows(engines[route], "FOREACH (i IN [1, 2] | FOREACH (j IN [7, 8] | CREATE (:T480H {i: i, j: j})))")
    got = ns463.rows(chain, "MATCH (n:T480H) RETURN n.i, n.j ORDER BY n.i, n.j")
    assert got == [[1, 7], [1, 8], [2, 7], [2, 8]], got


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m04_foreach_over_a_property_is_a_named_error_and_writes_nothing(engines, chain, route):
    with pytest.raises(Exception, match="UnsupportedClause"):
        ns463.rows(engines[route], "MATCH (n:T480G) FOREACH (x IN n.tags | CREATE (:T480H {i: x}))")
    assert ns463.rows(chain, "MATCH (n:T480H) RETURN count(n)") == [[0]]


# --- m02: id(r) / elementId(r); m03: RETURN *, expr ------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m02_id_and_element_id_of_a_relationship(engines, chain, route):
    """Two relationships give two different ids; elementId is the same number as text; `WHERE id(r) = <it>` finds it."""
    ns463.rows(chain, "MATCH (a:T480G {id: 'g:b'}) CREATE (a)-[:R480B]->(:T480G {id: 'g:c'})")
    rows = ns463.rows(engines[route], "MATCH (:T480G)-[r]->(:T480G) RETURN id(r), elementId(r) ORDER BY id(r)")
    assert len(rows) == 2, rows
    (i1, e1), (i2, e2) = rows
    assert isinstance(i1, int) and i1 != i2, rows
    assert (e1, e2) == (str(i1), str(i2)), rows
    again = ns463.rows(engines[route], "MATCH (:T480G)-[r]->(:T480G) WHERE id(r) = $i RETURN type(r)", {"i": i2})
    assert again == [["R480B"]], again
    kept = ns463.rows(engines[route], "MATCH (:T480G)-[r:R480]->(:T480G) WITH r RETURN id(r)")
    assert kept == [[i1]], kept


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m03_return_star_with_an_expression(engines, chain, route):
    res = engines[route].execute_cypher(
        "MATCH (n:T480G {id: 'g:a'}) RETURN *, n.id AS nid, 1 AS x", {}, raise_on_error=True)
    assert len(res.rows) == 1 and res.rows[0][-2:] == ["g:a", 1], res.rows
    assert len(res.rows[0]) == 5, res.rows  # the node n (id, labels, properties), nid and x; no '*' column
    assert "*" not in res.rows[0], res.rows


# --- m06: a subquery with no RETURN ----------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m06_unit_subquery_writes(engines, chain, route):
    e = engines[route]
    ns463.rows(e, "CALL { CREATE (:T480H {i: 1}) } IN TRANSACTIONS")
    ns463.rows(e, "CALL { CREATE (:T480H {i: 2}) } IN TRANSACTIONS OF 10 ROWS")
    assert ns463.rows(e, "CALL { CREATE (:T480H {i: 3}) } RETURN 1 AS x") == [[1]]
    ns463.rows(e, "MATCH (n:T480G {id: 'g:a'}) CALL { WITH n SET n.v = 5 } RETURN n.id")
    assert ns463.rows(chain, "MATCH (n:T480H) RETURN n.i ORDER BY n.i") == [[1], [2], [3]]
    assert ns463.rows(chain, "MATCH (n:T480G {id: 'g:a'}) RETURN n.v") == [[5]]


# --- m09, m10, m11, m21: names and forms that reached IRIS with no function behind them ---------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m11_or_null_conversions_and_btrim_answer(engines, route):
    e = engines[route]
    assert ns463.rows(e, "RETURN toIntegerOrNull('42') AS a, toIntegerOrNull('x') AS b, toFloatOrNull('1.5') AS c") == [
        [42, None, 1.5]]
    assert ns463.rows(e, "RETURN toStringOrNull(12) AS a, btrim('  a b  ') AS b") == [["12", "a b"]]
    assert ns463.rows(e, "RETURN date.realtime() = date() AS same") == [[True]]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize(
    "q,named",
    [
        ("RETURN coll.flatten([[1]]) AS r", "UnknownFunction"),
        ("RETURN toIntegerList(['1']) AS r", "UnsupportedFunction"),
        ("RETURN valueType(1) AS r", "UnsupportedFunction"),
        ("MATCH (n:T480G) RETURN date.truncate('month', n.born) AS r", "UnsupportedFunction"),
        ("MATCH (n:T480G) RETURN count(DISTINCT *) AS c", "InvalidArgumentType"),
    ],
)
def test_480_names_ivg_cannot_compute_are_named_cypher_errors(engines, route, q, named):
    with pytest.raises(Exception, match=named):
        ns463.rows(engines[route], q)


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m09_truncate_of_a_with_bound_date(engines, route):
    got = ns463.rows(engines[route], "WITH date('2020-05-17') AS d RETURN date.truncate('month', d) AS r")
    assert got == [["2020-05-01"]], got


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize(
    "q",
    ["RETURN toString(1, 2) AS r", "RETURN substring('a') AS r", "RETURN coalesce() AS r", "RETURN range(1) AS r"],
)
def test_480_m12_a_call_with_the_wrong_number_of_arguments_is_a_named_error(engines, route, q):
    with pytest.raises(Exception, match="InvalidNumberOfArguments"):
        ns463.rows(engines[route], q)


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m12_calls_that_fit_still_answer(engines, route):
    assert ns463.rows(engines[route], "RETURN substring('abc', 1) AS a, range(1, 3) AS b") == [["bc", [1, 2, 3]]]


@pytest.mark.xfail(strict=True, reason="open at 4.7.2 and 4.8.0: coalesce(null, 7) answers the text '7', not the integer 7")
@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_coalesce_of_a_null_and_an_integer_answers_an_integer(engines, route):
    assert ns463.rows(engines[route], "RETURN coalesce(null, 7) AS c") == [[7]]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("p", [None, "x", [], True])
def test_480_m15_a_percentile_that_is_no_number_is_a_named_error(engines, route, p):
    with pytest.raises(Exception, match="InvalidArgumentType"):
        ns463.rows(engines[route], "UNWIND [1, 2] AS x RETURN percentileCont(x, $p) AS r", {"p": p})


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("p", [1.5, -1])
def test_480_m16_a_percentile_out_of_range_raises_at_run_time(engines, route, p):
    # openCypher TCK Aggregation6 [3]-[5]: ArgumentError NumberOutOfRange, from the UDF, once a row is aggregated
    with pytest.raises(Exception, match="NumberOutOfRange"):
        ns463.rows(engines[route], "UNWIND [1, 2] AS x RETURN percentileDisc(x, $p) AS r", {"p": p})


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize(
    "q,answer",
    [
        ("RETURN {a: 1, b: 2}['b'] AS r", 2),
        ("RETURN {a: 1}['z'] AS r", None),
        ("WITH {a: 1} AS m, 'z' AS k RETURN m[k] AS r", None),
    ],
)
def test_480_m17_m18_a_map_read_by_a_string_key(engines, route, q, answer):
    assert ns463.rows(engines[route], q) == [[answer]]


@pytest.mark.xfail(strict=True, reason="open at 4.8.0: a map read by a variable key answers the text '1', not the integer 1 (4.7.2: SQL error)")
@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m17_a_map_read_by_a_variable_key_answers_the_typed_value(engines, route):
    assert ns463.rows(engines[route], "WITH {a: 1} AS m, 'a' AS k RETURN m[k] AS r") == [[1]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_m17_a_list_read_by_a_string_key_is_an_error_at_run_time(engines, route):
    # the error comes from the IRIS side ("Non-integer index type for list subscript"), not under a Cypher error name
    with pytest.raises(Exception, match="list subscript"):
        ns463.rows(engines[route], "WITH [1, 2] AS l, 'a' AS k RETURN l[k] AS r")
