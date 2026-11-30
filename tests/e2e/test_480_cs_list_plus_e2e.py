"""4.8.0, live: `+` with a list on either side, on both Cypher routes, in RETURN and in SET, for stored properties,
parameters, literals and WITH columns. openCypher: `list + list` concatenates, `list + x` appends the element, `x + list`
prepends it, and null on either side is null. Every expected value is worked out by hand.

    MATCH (n) SET n.l = n.l + n.k      stored the scalar k (3), not the list [1, 2, 3]
    MATCH (n) SET n.l = n.l + [n.k]    raised TypeError: Object of type PropertyReference is not JSON serializable
    RETURN n.l + n.m                   answered [1, 2]: the scalar was dropped
    RETURN n.l + null                  answered the text '[1, 2]'
    RETURN [1] + null                  answered [1, null]
"""

from __future__ import annotations

import pytest

from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

CLEAN = "MATCH (n) WHERE n:CMA OR n:CMB OR n:CMC DETACH DELETE n"
SEED = "CREATE (:CMA {k: 1, l: [1, 2], l2: [7, 8], m: 3, s: 'x', f: 1.5}), (:CMA {k: 2, m: 4})"
PARAMS = {"x": 9, "xs": [5, 6], "str": "q", "five": "5"}


@pytest.fixture(scope="module")
def engines():
    conn = ns463.connect()
    engs = ns463.engines(conn)
    yield engs
    engs["sql"].execute_cypher(CLEAN, {}, raise_on_error=True)
    conn.close()


@pytest.fixture()
def engs(engines):
    engines["sql"].execute_cypher(CLEAN, {}, raise_on_error=True)
    return engines


def _run(eng, q, params=None):
    return eng.execute_cypher(q, dict(params or {}), raise_on_error=True).rows


# expression over node k = 1 (l = [1, 2], l2 = [7, 8], m = 3, s = 'x'), and its value
CASES = [
    # a stored list and a stored scalar, either way round
    ("n.l + n.m", [1, 2, 3]),
    ("n.m + n.l", [3, 1, 2]),
    ("n.l + [n.m]", [1, 2, 3]),
    ("[n.m] + n.l", [3, 1, 2]),
    ("n.l + n.l2", [1, 2, 7, 8]),
    ("n.l + n.l", [1, 2, 1, 2]),
    ("n.l + n.s", [1, 2, "x"]),
    ("n.l + n.f", [1, 2, 1.5]),
    # a stored list and a literal
    ("n.l + 5", [1, 2, 5]),
    ("5 + n.l", [5, 1, 2]),
    ("n.l + [5]", [1, 2, 5]),
    ("[5] + n.l", [5, 1, 2]),
    ("n.l + 'a'", [1, 2, "a"]),
    ("'a' + n.l", ["a", 1, 2]),
    # a string that spells a number is still a string
    ("n.l + '5'", [1, 2, "5"]),
    ("'5' + n.l", ["5", 1, 2]),
    ("n.l + $five", [1, 2, "5"]),
    ("$xs + $five", [5, 6, "5"]),
    ("$xs + '5'", [5, 6, "5"]),
    ("n.l + toString(n.m)", [1, 2, "3"]),
    ("n.l + [n.m + 1]", [1, 2, 4]),
    ("[0] + n.l + [n.m]", [0, 1, 2, 3]),
    # a stored list and a parameter
    ("n.l + $x", [1, 2, 9]),
    ("$x + n.l", [9, 1, 2]),
    ("n.l + $xs", [1, 2, 5, 6]),
    ("$xs + n.l", [5, 6, 1, 2]),
    ("n.l + $str", [1, 2, "q"]),
    ("$xs + n.m", [5, 6, 3]),
    ("n.m + $xs", [3, 5, 6]),
    # parameters and literals alone
    ("$xs + 3", [5, 6, 3]),
    ("3 + $xs", [3, 5, 6]),
    ("$xs + [3]", [5, 6, 3]),
    ("$xs + $xs", [5, 6, 5, 6]),
    ("$x + $xs", [9, 5, 6]),
    ("[1, 2] + 3", [1, 2, 3]),
    ("[1, 2] + [3]", [1, 2, 3]),
    ("1 + [2]", [1, 2]),
    ("[1] + [2] + [3]", [1, 2, 3]),
    ("[[1]] + [2]", [[1], 2]),
    ("[] + 1", [1]),
    ("[] + []", []),
    # null on either side
    ("n.l + null", None),
    ("null + n.l", None),
    ("n.l + n.zz", None),
    ("n.zz + n.l", None),
    ("n.zz + n.m", None),
    ("null + [1]", None),
    ("[1] + null", None),
    ("$xs + null", None),
    # what + did before is unchanged
    ("n.m + 1", 4),
    ("n.m + n.m", 6),
    ("n.m + $x", 12),
    ("n.s + 'y'", "xy"),
    ("n.s + n.s", "xx"),
    ("n.f + 1", 2.5),
    ("n.m + n.f", 4.5),
    ("n.f + n.m", 4.5),
    ("n.f + n.f", 3.0),
    ("1 + 2", 3),
    # a list that was built, then read
    ("(n.l + n.m)[2]", 3),
    ("size(n.l + n.m)", 3),
    ("last(n.l + n.m)", 3),
    ("head(n.m + n.l)", 3),
]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("expr,expected", CASES, ids=[c[0] for c in CASES])
def test_return_of_plus(engs, route, expr, expected):
    e = engs[route]
    _run(e, SEED)
    assert _run(e, f"MATCH (n:CMA {{k: 1}}) RETURN {expr}", PARAMS) == [[expected]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_node_without_the_list_gives_null(engs, route):
    e = engs[route]
    _run(e, SEED)
    assert _run(e, "MATCH (n:CMA {k: 2}) RETURN n.l + n.m, n.m + n.l, n.l + [n.m]") == [[None, None, None]]


WITH_CASES = [
    ("l + m", [1, 2, 3]),
    ("m + l", [3, 1, 2]),
    ("l + [m]", [1, 2, 3]),
    ("l + l", [1, 2, 1, 2]),
    ("l + null", None),
    ("null + l", None),
    ("m + 1", 4),
]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("expr,expected", WITH_CASES, ids=[c[0] for c in WITH_CASES])
def test_return_of_plus_over_with_columns(engs, route, expr, expected):
    e = engs[route]
    assert _run(e, f"WITH [1, 2] AS l, 3 AS m RETURN {expr}") == [[expected]]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("expr,expected", WITH_CASES, ids=[c[0] for c in WITH_CASES])
def test_return_of_plus_over_with_columns_of_stored_properties(engs, route, expr, expected):
    e = engs[route]
    _run(e, SEED)
    q = f"MATCH (n:CMA {{k: 1}}) WITH n.l AS l, n.m AS m RETURN {expr}"
    assert _run(e, q) == [[expected]]


# --- SET ----------------------------------------------------------------------------------------------------------

SET_CASES = [c for c in CASES if not c[0].startswith(("(", "size", "last", "head"))]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("expr,expected", SET_CASES, ids=[c[0] for c in SET_CASES])
def test_set_of_plus_stores_what_return_answers(engs, route, expr, expected):
    e = engs[route]
    _run(e, SEED)
    _run(e, f"MATCH (n:CMA {{k: 1}}) SET n.res = {expr}", PARAMS)
    assert _run(e, "MATCH (n:CMA {k: 1}) RETURN n.res") == [[expected]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_set_a_list_property_to_itself_plus_a_scalar_property(engs, route):
    e = engs[route]
    _run(e, SEED)
    _run(e, "MATCH (n:CMA {k: 1}) SET n.l = n.l + n.m")
    assert _run(e, "MATCH (n:CMA {k: 1}) RETURN n.l") == [[[1, 2, 3]]]
    _run(e, "MATCH (n:CMA {k: 1}) SET n.l = n.l + n.m")
    assert _run(e, "MATCH (n:CMA {k: 1}) RETURN n.l") == [[[1, 2, 3, 3]]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_set_a_list_property_to_itself_plus_a_list_of_a_property(engs, route):
    e = engs[route]
    _run(e, SEED)
    _run(e, "MATCH (n:CMA {k: 1}) SET n.l = n.l + [n.m]")
    assert _run(e, "MATCH (n:CMA {k: 1}) RETURN n.l") == [[[1, 2, 3]]]
    _run(e, "MATCH (n:CMA {k: 1}) SET n.l = [n.m, n.m] + n.l")
    assert _run(e, "MATCH (n:CMA {k: 1}) RETURN n.l") == [[[3, 3, 1, 2, 3]]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_set_on_every_node_leaves_a_node_without_the_list_unset(engs, route):
    e = engs[route]
    _run(e, SEED)
    _run(e, "MATCH (n:CMA) SET n.r = n.l + n.m")
    assert _run(e, "MATCH (n:CMA) RETURN n.k, n.r ORDER BY n.k") == [[1, [1, 2, 3]], [2, None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_set_from_a_with_column(engs, route):
    e = engs[route]
    _run(e, SEED)
    _run(e, "MATCH (n:CMA {k: 1}) WITH n, n.m AS m SET n.l = n.l + m")
    assert _run(e, "MATCH (n:CMA {k: 1}) RETURN n.l") == [[[1, 2, 3]]]
    _run(e, "MATCH (n:CMA {k: 1}) WITH n, [n.m, 4] AS more SET n.l = n.l + more")
    assert _run(e, "MATCH (n:CMA {k: 1}) RETURN n.l") == [[[1, 2, 3, 3, 4]]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_merge_actions_append_to_a_stored_list(engs, route):
    e = engs[route]
    _run(e, SEED)
    _run(e, "MERGE (n:CMA {k: 1}) ON MATCH SET n.l = n.l + n.m")
    assert _run(e, "MATCH (n:CMA {k: 1}) RETURN n.l") == [[[1, 2, 3]]]
    _run(e, "MERGE (n:CMA {k: 1}) SET n.l = n.l + [n.m]")
    assert _run(e, "MATCH (n:CMA {k: 1}) RETURN n.l") == [[[1, 2, 3, 3]]]
    _run(e, "MERGE (n:CMA {k: 5}) ON CREATE SET n.l = [n.k] + [n.k]")
    assert _run(e, "MATCH (n:CMA {k: 5}) RETURN n.l") == [[[5, 5]]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_set_a_relationship_list_property(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1})-[:R {l: [1, 2], m: 3}]->(:CMB {k: 2})")
    _run(e, "MATCH (:CMA)-[r:R]->(:CMB) SET r.l = r.l + r.m")
    assert _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN r.l") == [[[1, 2, 3]]]
    assert _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN r.l + r.m") == [[[1, 2, 3, 3]]]


# --- the list a `+` builds, used further on ------------------------------------------------------------------------

READS = [
    ("MATCH (n:CMA {k: 1}) WITH n.l + n.m AS x RETURN x", [[[1, 2, 3]]]),
    ("MATCH (n:CMA {k: 1}) WITH n.m + n.l AS x RETURN x", [[[3, 1, 2]]]),
    ("MATCH (n:CMA {k: 1}) RETURN [x IN n.l + n.m | x * 2]", [[[2, 4, 6]]]),
    ("MATCH (n:CMA {k: 1}) UNWIND n.l + n.m AS x RETURN x", [[1], [2], [3]]),
    ("MATCH (n:CMA) WHERE n.l + n.m = [1, 2, 3] RETURN n.k", [[1]]),
    ("MATCH (n:CMA {k: 1}) RETURN size(n.l + n.m), size(n.m + n.l)", [[3, 3]]),
]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("query,expected", READS, ids=[r[0].split("MATCH (n:CMA")[1][:50] for r in READS])
def test_the_list_a_plus_builds_is_read_as_a_list(engs, route, query, expected):
    e = engs[route]
    _run(e, SEED)
    assert _run(e, query) == expected


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_numbers_and_strings_still_add_and_join(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1, a: 2, b: 5, s: 'x', t: 'y'})")
    q = "MATCH (n:CMA) RETURN n.a + n.b, n.a + 1, n.s + n.t, n.s + 'z', 'z' + n.s, n.s + n.a, n.a + n.s"
    assert _run(e, q) == [[7, 3, "xy", "xz", "zx", "x2", "2x"]]
    _run(e, "MATCH (n:CMA) SET n.c = n.a + n.b, n.d = n.s + n.t, n.e = n.s + 'z', n.f = n.a + n.b + n.a")
    assert _run(e, "MATCH (n:CMA) RETURN n.c, n.d, n.e, n.f") == [[7, "xy", "xz", 9]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_set_of_null_plus_a_value_removes_the_property(engs, route):
    e = engs[route]
    _run(e, SEED)
    _run(e, "MATCH (n:CMA {k: 1}) SET n.res = 5")
    _run(e, "MATCH (n:CMA {k: 1}) SET n.res = n.l + n.zz")
    assert _run(e, "MATCH (n:CMA {k: 1}) RETURN n.res, 'res' IN keys(n)") == [[None, False]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_set_a_relationship_property_to_the_sum_of_two_of_its_own(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1})-[:R {a: 2, b: 5, s: 'x', t: 'y'}]->(:CMB {k: 2})")
    _run(e, "MATCH (:CMA)-[r:R]->(:CMB) SET r.total = r.a + r.b, r.j = r.s + r.t, r.k = r.a + 1")
    assert _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN r.total, r.j, r.k") == [[7, "xy", 3]]
