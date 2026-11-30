"""4.8.0, live: a MERGE keyed on a computed value finds the node the next run, and the SET after it lands on that node, on
both Cypher routes. Counterpart of tests/unit/test_480_cs_merge_key.py; every case reads the stored data back."""

from __future__ import annotations

import pytest

from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

CLEAN = "MATCH (n) WHERE n:CMA OR n:CMB OR n:CMC DETACH DELETE n"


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


# expression, parameters, the value it works out to
KEYS = [
    ("toString(1)", {}, "1"),
    ("1 + 1", {}, 2),
    ("$p + 1", {"p": 3}, 4),
    ("$p * 2", {"p": 3}, 6),
    ("-$p", {"p": 3}, -3),
    ("CASE WHEN $p > 1 THEN 'a' ELSE 'b' END", {"p": 3}, "a"),
    ("coalesce(null, 'x')", {}, "x"),
    ("toUpper($s)", {"s": "z"}, "Z"),
    ("'a' + 'b'", {}, "ab"),
    ("abs(-3)", {}, 3),
    ("ceil(1.5)", {}, 2.0),
    ("floor(1.5)", {}, 1.0),
    ("toInteger('7')", {}, 7),
    ("$l[0]", {"l": [7, 8]}, 7),
    ("{a: [1, 2]}.a[1]", {}, 2),
    ("[1, 2][0]", {}, 1),
]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("expr,params,value", KEYS)
def test_merge_on_a_computed_key_is_idempotent_and_set_lands(engs, route, expr, params, value):
    e = engs[route]
    for n in (1, 2):
        _run(e, f"MERGE (m:CMA {{k: {expr}}}) SET m.q = {n}", params)
        assert _run(e, "MATCH (m:CMA) RETURN m.k, m.q") == [[value, n]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_merge_on_a_computed_key_matches_a_node_written_with_the_value(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 'a1', q: 0})")
    _run(e, "MERGE (m:CMA {k: 'a' + toString(1)}) SET m.q = 5")
    assert _run(e, "MATCH (m:CMA) RETURN m.k, m.q") == [["a1", 5]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_create_and_on_match_on_a_computed_key(engs, route):
    e = engs[route]
    q = "MERGE (m:CMA {k: toString(1 + 1)}) ON CREATE SET m.c = 'new' ON MATCH SET m.c = 'old'"
    _run(e, q)
    assert _run(e, "MATCH (m:CMA) RETURN m.k, m.c") == [["2", "new"]]
    _run(e, q)
    assert _run(e, "MATCH (m:CMA) RETURN m.k, m.c") == [["2", "old"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_relationship_merge_on_computed_endpoints_and_property(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 2}), (:CMB {k: 4})")
    q = "MATCH (a:CMA {k: 1 + 1}), (b:CMB {k: 2 * 2}) MERGE (a)-[r:R {w: 1 + 2}]->(b)"
    for _ in range(2):
        _run(e, q)
        assert _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN count(r), r.w") == [[1, 3]]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("expr", ["sqrt(4)", "size('abc')", "[1, 2] + 3"])
def test_a_constant_that_cannot_be_worked_out_is_refused_and_writes_nothing(engs, route, expr):
    e = engs[route]
    with pytest.raises(Exception, match="MERGE cannot work out"):
        _run(e, f"MERGE (m:CMA {{k: {expr}}}) SET m.q = 2")
    assert _run(e, "MATCH (m:CMA) RETURN count(m)") == [[0]]


# --- a key read from the rows before the MERGE, with a SET after it -------------------------------------------------

ROW_KEYED = [
    # query, [k, q] of each CMA after it (ordered by k)
    ("MATCH (n:CMC) MERGE (m:CMA {k: n.k + 1}) SET m.q = 2", [[2, 2], [3, 2]]),
    ("MATCH (n:CMC) MERGE (m:CMA {k: n.k}) SET m.q = n.k * 10", [[1, 10], [2, 20]]),
    ("MATCH (n:CMC) WITH n.k + 1 AS j MERGE (m:CMA {k: j}) SET m.q = j", [[2, 2], [3, 3]]),
    ("WITH abs(-3) AS j MERGE (m:CMA {k: j}) SET m.q = 2", [[3, 2]]),
    ("MATCH (n:CMC) MERGE (m:CMA {k: toString(n.k)}) SET m.q = 2", [["1", 2], ["2", 2]]),
]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("query,expected", ROW_KEYED)
def test_a_key_read_from_the_rows_finds_its_node_for_the_set(engs, route, query, expected):
    e = engs[route]
    _run(e, "CREATE (:CMC {k: 1}), (:CMC {k: 2})")
    for _ in range(2):
        _run(e, query)
        assert _run(e, "MATCH (m:CMA) RETURN m.k, m.q ORDER BY m.k") == expected
