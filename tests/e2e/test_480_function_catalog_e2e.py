"""4.8.0, live: every function the catalog lists answers its documented example, on both Cypher routes.

`iris_vector_graph/cypher/function_catalog.py` holds each function's example and the answer it returned when it ran;
docs/CYPHER_FUNCTIONS.md is written from it. Here each example runs on the `default` route (the native executor first,
SQL when it declines) and on the `sql` route, and the answer is compared with its Python type (3 is not 3.0, 'a' is not
['a']): a function that answers the right value as the wrong type fails. Run on `IVG_NAMESPACE`, an IVG470* scratch
namespace with IVG set up (scripts/dev/make_scratch_namespace.py IVG470CH).

The forms 4.7.2 accepted with nothing behind them (`toIntegerList`, `lTrim(s, c)` ...) get the answers the manual gives, and
the refused names the error that names them.
"""

from __future__ import annotations

import math

import pytest

from iris_vector_graph.cypher.function_catalog import FIXTURE_SETUP, FIXTURE_VECTORS, IMPLEMENTED, REFUSED
from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

LABEL = "FnPerson"


@pytest.fixture(scope="module")
def engines():
    conn = ns463.connect()
    engs = ns463.engines(conn)
    ns463.rows(engs["sql"], f"MATCH (n:{LABEL}) DETACH DELETE n")
    ns463.rows(engs["sql"], FIXTURE_SETUP)
    for graph, nodes in FIXTURE_VECTORS.items():
        for node_id, vector in nodes:
            engs["sql"].create_node(node_id, labels=["FnVec"], graph=graph)
            assert engs["sql"].store_embedding(node_id, vector, graph=graph)
    conn.commit()
    yield engs
    ns463.rows(engs["sql"], f"MATCH (n:{LABEL}) DETACH DELETE n")
    for graph in FIXTURE_VECTORS:
        engs["sql"].erase_graph(graph)
    conn.commit()
    conn.close()


def _typed(value):
    return ns463._typed(value)


def _one(engines, route, query, params=None):
    rows = ns463.rows(engines[route], query, params)
    assert len(rows) == 1 and len(rows[0]) == 1, rows
    return rows[0][0]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("name", list(IMPLEMENTED))
def test_480_catalog_the_example_returns_the_documented_answer(engines, route, name):
    fn = IMPLEMENTED[name]
    assert _typed(_one(engines, route, fn.example)) == _typed(fn.answer), fn.example


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("name", [n for n, f in IMPLEMENTED.items() if f.null_example])
def test_480_catalog_null_in_gives_null_out(engines, route, name):
    assert _one(engines, route, IMPLEMENTED[name].null_example) is None, IMPLEMENTED[name].null_example


# --- what 4.7.2 accepted and nothing implemented -------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize(
    "query,answer",
    [
        ("RETURN toIntegerList(['1', 'x', null, 2.7, true]) AS r", [1, None, None, 2, 1]),
        ("RETURN toIntegerList([]) AS r", []),
        ("RETURN toFloatList(['1.5', 'x', 2]) AS r", [1.5, None, 2.0]),
        ("RETURN toBooleanList(['true', 'FALSE', 'x', null]) AS r", [True, False, None, None]),
        ("RETURN toStringList([1, 2.5, true, 'a', null]) AS r", ["1", "2.5", "true", "a", None]),
        ("RETURN toStringList([[1], {a: 1}]) AS r", [None, None]),
        ("RETURN toIntegerList([[1], '3']) AS r", [None, 3]),
        (f"MATCH (n:{LABEL} {{name: 'Ada'}}) RETURN toIntegerList([n.born, '7', n.name]) AS r", [1815, 7, None]),
        ("RETURN lTrim('xxabxx', 'x') AS r", "abxx"),
        ("RETURN rTrim('xxabxx', 'x') AS r", "xxab"),
        ("RETURN bTrim('xxabxx', 'x') AS r", "ab"),
        ("RETURN bTrim('abc', 'x') AS r", "abc"),
        (f"MATCH (n:{LABEL} {{name: 'Ada'}}) RETURN bTrim(n.name + 'xx', 'x') AS r", "Ada"),
        ("RETURN bTrim(null, 'x') AS r", None),
        ("RETURN lTrim('a', null) AS r", None),
        ("RETURN toIntegerList(null) AS r", None),
        ("RETURN toStringList(null) AS r", None),
    ],
)
def test_480_the_list_conversions_and_the_trim_characters_answer_what_the_manual_gives(engines, route, query, answer):
    assert _typed(_one(engines, route, query)) == _typed(answer), query


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_a_conversion_list_of_a_parameters_list(engines, route):
    assert _one(engines, route, "RETURN toIntegerList($l) AS r", {"l": ["4", "y", None, 5.9]}) == [4, None, None, 5]
    assert _one(engines, route, "RETURN toStringList($l) AS r", {"l": [1, None, True]}) == ["1", None, "true"]
    assert _one(engines, route, "RETURN toFloatList($l) AS r", {"l": None}) is None


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("fn", ["toIntegerList", "toFloatList", "toBooleanList", "toStringList"])
@pytest.mark.parametrize("arg", ["5", "'abc'", "true", "{a: 1}"])
def test_480_a_conversion_list_of_no_list_is_a_type_error(engines, route, fn, arg):
    with pytest.raises(Exception, match=f"InvalidArgumentType: {fn}\\(\\) takes a list"):
        ns463.rows(engines[route], f"RETURN {fn}({arg}) AS r")


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("fn", ["toIntegerList", "toFloatList", "toBooleanList", "toStringList"])
def test_480_a_conversion_list_of_a_list_read_from_a_row_is_refused_by_name(engines, route, fn):
    with pytest.raises(Exception, match=f"UnsupportedFunction: {fn}\\(\\) is not supported for a list read from a row"):
        ns463.rows(engines[route], f"MATCH (n:{LABEL}) RETURN {fn}(collect(n.born)) AS r")


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("name", sorted(REFUSED))
def test_480_a_refused_name_raises_the_error_that_names_it(engines, route, name):
    with pytest.raises(Exception, match=f"UnsupportedFunction: {name}\\(\\) is not supported by IVG"):
        ns463.rows(engines[route], f"RETURN {name}(1) AS r")


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize(
    "query,message",
    [
        ("RETURN vector_distance([1.0, 2.0], [3.0, 4.0]) AS r", "InvalidArgumentType: vector_distance\\(\\) takes a node and a query vector"),
        ("RETURN relationships('abc') AS r", "InvalidArgumentType: relationships\\(\\) takes a path"),
        ("RETURN nodes(1) AS r", "InvalidArgumentType: nodes\\(\\) takes a path"),
        ("RETURN duration.realtime() AS r", "UnknownFunction: Unknown function 'duration.realtime'"),
        ("RETURN bTrim('xax', 'xy') AS r", "InvalidArgumentValue: btrim\\(\\) takes the character to trim as one character"),
        ("RETURN date(1) AS r", "InvalidArgumentType: date\\(\\) takes a string or a map"),
        ("RETURN duration(true) AS r", "InvalidArgumentType: duration\\(\\) takes a string or a map"),
        ("RETURN trim('a', 'x') AS r", "InvalidNumberOfArguments: trim\\(\\) takes 1 argument"),
        ("RETURN isInfinite() AS r", "InvalidNumberOfArguments: isInfinite\\(\\) takes 1 argument"),
    ],
)
def test_480_a_form_that_reached_sql_is_a_named_error_now(engines, route, query, message):
    with pytest.raises(Exception, match=message):
        ns463.rows(engines[route], query)


# --- the answers that were wrong ----------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_isnan_and_isinfinite_are_booleans_that_read_a_nan_and_an_infinity(engines, route):
    row = ns463.rows(
        engines[route],
        "RETURN isNaN($nan) AS a, isNaN($one) AS b, isInfinite($inf) AS c, isInfinite(-$inf) AS d, isInfinite($one) AS e",
        {"nan": math.nan, "one": 1.5, "inf": math.inf},
    )[0]
    assert _typed(row) == _typed([True, False, True, True, False])


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_a_null_column_in_gives_null_out(engines, route):
    q = (f"MATCH (n:{LABEL} {{name: 'Ada'}}) RETURN isNaN(n.nope) AS a, isInfinite(n.nope) AS b, isEmpty(n.nope) AS c, "
         "tail(n.nope) AS d, toBoolean(n.nope) AS e, toIntegerList([n.nope]) AS f")
    assert ns463.rows(engines[route], q) == [[None, None, None, None, None, [None]]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_a_text_the_translator_folds_keeps_its_text_after_a_number_ran_in_the_session(engines, route):
    """IRIS cached `SELECT '2020-05-17' AS r` as the text of `SELECT 5 AS r`, and read it back as 2020."""
    assert _one(engines, route, "RETURN 5 AS r") == 5
    assert _one(engines, route, "RETURN date('2020-05-17') AS r") == "2020-05-17"
    assert _one(engines, route, "RETURN 6 AS r") == 6
    assert _one(engines, route, "RETURN duration.between(date('2020-01-01'), date('2020-02-01')) AS r") == "P1M"
    assert _one(engines, route, "RETURN date('2021-05-17') AS r") == "2021-05-17"


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_statistics_are_floats(engines, route):
    row = ns463.rows(engines[route], "UNWIND [2, 4, 4, 4, 5, 5, 7, 9] AS x RETURN stDev(x) AS a, stDevP(x) AS b")[0]
    assert [type(v).__name__ for v in row] == ["float", "float"]
    assert row[1] == 2.0 and abs(row[0] - 2.138089935299395) < 1e-12
    assert _typed(ns463.rows(engines[route], "UNWIND [1] AS x RETURN stDev(x) AS a, stDevP(x) AS b")[0]) == _typed([0.0, 0.0])


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_480_list_predicates_of_a_null_list_are_null(engines, route):
    row = ns463.rows(
        engines[route],
        "RETURN all(x IN null WHERE x > 0) AS a, any(x IN null WHERE x > 0) AS b, none(x IN null WHERE x > 0) AS c, "
        "single(x IN null WHERE x > 0) AS d",
    )[0]
    assert row == [None, None, None, None]
