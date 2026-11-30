"""4.8.0, live: `UNWIND <a list the statement builds when it runs> AS i MERGE ... WITH m, i SET ...` writes what a loop of
single-row statements writes, on both Cypher routes: a range whose bound is a parameter, and a list a MATCH collects.
Counterpart of tests/unit/test_480_cs_unwind_loop.py; every case reads the stored data back."""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher.merge_rows import UNWIND_LOOP_MAX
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


def _nodes(e):
    return _run(e, "MATCH (m:CMA) RETURN m.k, m.q ORDER BY m.k")


# --- a range built from a parameter ---------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize(
    "unwind,params,expected",
    [
        ("range(1, $n)", {"n": 3}, [[1, 2], [2, 4], [3, 6]]),
        ("range(1, $n)", {"n": 1}, [[1, 2]]),
        ("range(1, $n)", {"n": 0}, []),
        ("range($a, $b)", {"a": 2, "b": 4}, [[2, 4], [3, 6], [4, 8]]),
        ("range(1, $n * 2)", {"n": 2}, [[1, 2], [2, 4], [3, 6], [4, 8]]),
        ("range(0, size($xs) - 1)", {"xs": ["a", "b"]}, [[0, 0], [1, 2]]),
        ("range($n, 1, -1)", {"n": 3}, [[1, 2], [2, 4], [3, 6]]),
        ("range(1, $n, 2)", {"n": 6}, [[1, 2], [3, 6], [5, 10]]),
    ],
)
def test_unwind_range_of_a_parameter_merges_and_sets_each_row(engs, route, unwind, params, expected):
    e = engs[route]
    _run(e, f"UNWIND {unwind} AS i MERGE (m:CMA {{k: i}}) WITH m, i SET m.q = i * 2", params)
    assert _nodes(e) == expected
    # run again: the MERGE matches what the first run made, the SET writes the same values
    _run(e, f"UNWIND {unwind} AS i MERGE (m:CMA {{k: i}}) WITH m, i SET m.q = i * 2", params)
    assert _nodes(e) == expected


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_range_of_a_parameter_with_a_count(engs, route):
    e = engs[route]
    out = _run(e, "UNWIND range(1, $n) AS i MERGE (m:CMA {k: i}) WITH m, i SET m.q = i RETURN count(*)", {"n": 4})
    assert out == [[4]]
    assert _nodes(e) == [[1, 1], [2, 2], [3, 3], [4, 4]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_range_beyond_the_limit_raises_and_writes_nothing(engs, route):
    e = engs[route]
    with pytest.raises(Exception, match=rf"limit is {UNWIND_LOOP_MAX}"):
        _run(e, "UNWIND range(1, $n) AS i MERGE (m:CMA {k: i}) WITH m, i SET m.q = i", {"n": UNWIND_LOOP_MAX + 1})
    assert _run(e, "MATCH (m:CMA) RETURN count(m)") == [[0]]


# --- a list a MATCH collects ------------------------------------------------------------------------------------------

COLLECTED = [
    ("MATCH (s:CMC) WITH collect(s.k) AS ks UNWIND ks AS i MERGE (m:CMA {k: i}) WITH m, i SET m.q = i * 2",
     [[1, 2], [2, 4], [3, 6]]),
    ("MATCH (s:CMC) WITH collect(s.k) AS ks UNWIND ks AS i MERGE (m:CMA {k: i}) WITH m, i SET m.q = i",
     [[1, 1], [2, 2], [3, 3]]),
    ("MATCH (s:CMC) WHERE s.k > 1 WITH collect(s.k) AS ks UNWIND ks AS i MERGE (m:CMA {k: i}) WITH m, i SET m.q = i",
     [[2, 2], [3, 3]]),
    ("MATCH (s:CMC) WITH collect(DISTINCT s.k) AS ks UNWIND ks AS i MERGE (m:CMA {k: i}) WITH m, i SET m.q = 7",
     [[1, 7], [2, 7], [3, 7]]),
]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("query,expected", COLLECTED)
def test_unwind_of_a_collected_list_merges_and_sets_each_element(engs, route, query, expected):
    e = engs[route]
    _run(e, "CREATE (:CMC {k: 1}), (:CMC {k: 2}), (:CMC {k: 3})")
    for _ in range(2):
        _run(e, query)
        assert _nodes(e) == expected


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_of_a_collected_list_keyed_by_id(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMC {k: 1}), (:CMC {k: 2})")
    _run(e, "MATCH (s:CMC) WITH collect(s.k) AS ks UNWIND ks AS i MERGE (m:CMA {id: i}) WITH m, i SET m.q = i")
    assert _run(e, "MATCH (m:CMA) RETURN m.id, m.q ORDER BY m.q") == [[1, 1], [2, 2]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_of_a_collected_empty_list_writes_nothing(engs, route):
    e = engs[route]
    _run(e, "MATCH (s:CMC) WITH collect(s.k) AS ks UNWIND ks AS i MERGE (m:CMA {k: i}) WITH m, i SET m.q = i")
    assert _nodes(e) == []


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_of_a_literal_list_held_by_a_with(engs, route):
    e = engs[route]
    _run(e, "WITH [1, 2, 3] AS ks UNWIND ks AS i MERGE (m:CMA {k: i}) WITH m, i SET m.q = i * 2")
    assert _nodes(e) == [[1, 2], [2, 4], [3, 6]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_of_a_collected_list_reading_the_other_labels_nodes(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMC {k: 1}), (:CMC {k: 2})")
    _run(e, "MATCH (s:CMC) WITH collect(s.k) AS ks UNWIND ks AS i "
            "MERGE (m:CMA {k: i}) WITH m, i CREATE (m)-[:R]->(:CMB {k: i * 10})")
    assert _run(e, "MATCH (m:CMA)-[:R]->(b:CMB) RETURN m.k, b.k ORDER BY m.k") == [[1, 10], [2, 20]]
