"""4.8.0, live: OPTIONAL CALL, parenthesised quantified path patterns and names read from a row, run against a
database, on both Cypher routes. Each case reads back the rows or the stored data, never the SQL; the expected answers
are worked out by hand from the graph below.

Run it with

    IVG_NAMESPACE=IVG470CP IVG_PORT=31972 IVG_TEST_CONTAINER=ivg-iris-enterprise \\
        pytest tests/e2e/test_480_cypher_paths_e2e.py
"""

from __future__ import annotations

import pytest

from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

CLEAN = "MATCH (n) WHERE n:CPN OR n:CPM OR n:CPX DETACH DELETE n"
#: a1 -> b1, b2; a2 -> b3; a3 has no edge; b1 -> b3; b3 -> c1; b2 -> c1; c1 -> d1
GRAPH = (
    "CREATE (a1:CPN {id: 'a1', k: 1}), (a2:CPN {id: 'a2', k: 2}), (a3:CPN {id: 'a3', k: 3}), "
    "(b1:CPN {id: 'b1', k: 11}), (b2:CPN {id: 'b2', k: 12}), (b3:CPN {id: 'b3', k: 13}), "
    "(c1:CPN {id: 'c1', k: 21}), (d1:CPN {id: 'd1', k: 31}), "
    "(a1)-[:CPR]->(b1), (a1)-[:CPR]->(b2), (a2)-[:CPR]->(b3), (b1)-[:CPR]->(b3), (b3)-[:CPR]->(c1), "
    "(b2)-[:CPR]->(c1), (c1)-[:CPR]->(d1)"
)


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


@pytest.fixture()
def graph(engs):
    _run(engs["sql"], GRAPH)
    return engs


def _run(eng, q, params=None):
    return eng.execute_cypher(q, dict(params or {}), raise_on_error=True).rows


# --- OPTIONAL CALL ------------------------------------------------------------------------------------------------------

A_ROWS = "MATCH (a:CPN) WHERE a.id IN ['a1', 'a2', 'a3'] "


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_call_subquery_keeps_the_row_it_gives_nothing_for(graph, route):
    e = graph[route]
    assert _run(e, A_ROWS + "OPTIONAL CALL { WITH a MATCH (a)-[:CPR]->(b) RETURN b.id AS bid } "
                           "RETURN a.id AS a, bid ORDER BY a, bid") == [
        ["a1", "b1"], ["a1", "b2"], ["a2", "b3"], ["a3", None]]
    # the plain CALL drops a3: the same query without OPTIONAL
    assert _run(e, A_ROWS + "CALL { WITH a MATCH (a)-[:CPR]->(b) RETURN b.id AS bid } "
                           "RETURN a.id AS a, bid ORDER BY a, bid") == [["a1", "b1"], ["a1", "b2"], ["a2", "b3"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_call_is_not_a_null_in_every_row(graph, route):
    """a2 has one child and a3 none: two rows either way, but only a3's is null."""
    e = graph[route]
    assert _run(e, "MATCH (a:CPN) WHERE a.id IN ['a2', 'a3'] "
                   "OPTIONAL CALL (a) { MATCH (a)-[:CPR]->(b) RETURN b.id AS bid } "
                   "RETURN a.id AS a, bid ORDER BY a") == [["a2", "b3"], ["a3", None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_call_returning_what_it_matched(graph, route):
    e = graph[route]
    assert _run(e, A_ROWS + "OPTIONAL CALL (a) { MATCH (a)-[:CPR]->(b) RETURN b } "
                           "RETURN a.id AS a, b.id AS bid ORDER BY a, bid") == [
        ["a1", "b1"], ["a1", "b2"], ["a2", "b3"], ["a3", None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_call_with_distinct_and_with_an_aggregate(graph, route):
    e = graph[route]
    # a1 -> b1, b2 -> both reach c1 or b3: DISTINCT of the grand-children's ids
    assert _run(e, A_ROWS + "OPTIONAL CALL { WITH a MATCH (a)-[:CPR]->()-[:CPR]->(g) RETURN DISTINCT g.id AS gid } "
                           "RETURN a.id AS a, gid ORDER BY a, gid") == [
        ["a1", "b3"], ["a1", "c1"], ["a2", "c1"], ["a3", None]]
    assert _run(e, A_ROWS + "OPTIONAL CALL { WITH a MATCH (a)-[:CPR]->(b) RETURN count(b) AS c } "
                           "RETURN a.id AS a, c ORDER BY a") == [["a1", 2], ["a2", 1], ["a3", 0]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_call_that_gives_two_rows_gives_two(graph, route):
    e = graph[route]
    assert _run(e, "MATCH (a:CPN) WHERE a.id IN ['a2', 'a3'] "
                   "OPTIONAL CALL { MATCH (x:CPN) WHERE x.id IN ['b1', 'b2'] RETURN x.id AS xid } "
                   "RETURN a.id AS a, xid ORDER BY a, xid") == [
        ["a2", "b1"], ["a2", "b2"], ["a3", "b1"], ["a3", "b2"]]
    # an uncorrelated subquery that returns nothing keeps both outer rows
    assert _run(e, "MATCH (a:CPN) WHERE a.id IN ['a2', 'a3'] "
                   "OPTIONAL CALL { MATCH (x:CPN {id: 'nobody'}) RETURN x.id AS xid } "
                   "RETURN a.id AS a, xid ORDER BY a") == [["a2", None], ["a3", None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_call_of_a_procedure_keeps_the_row_when_it_gives_nothing(graph, route):
    e = graph[route]
    q = "MATCH (a:CPN) WHERE a.id IN ['a2', 'a3'] OPTIONAL CALL ivg.neighbors('%s') YIELD neighbor " \
        "RETURN a.id AS a, neighbor.id AS n ORDER BY a, n"
    assert _run(e, q % "b1") == [["a2", "b3"], ["a3", "b3"]]
    assert _run(e, q % "a3") == [["a2", None], ["a3", None]]
    # the plain CALL has no row to keep
    assert _run(e, "MATCH (a:CPN) WHERE a.id IN ['a2', 'a3'] CALL ivg.neighbors('a3') YIELD neighbor "
                   "RETURN a.id AS a") == []


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_call_of_a_procedure_that_opens_the_query(graph, route):
    e = graph[route]
    assert _run(e, "OPTIONAL CALL ivg.neighbors('a1') YIELD neighbor RETURN neighbor.id AS n ORDER BY n") == [
        ["b1"], ["b2"]]
    assert _run(e, "OPTIONAL CALL ivg.neighbors('a3') YIELD neighbor RETURN neighbor.id AS n") == [[None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_call_can_be_followed_by_a_write(graph, route):
    e = graph[route]
    _run(e, A_ROWS + "OPTIONAL CALL { WITH a MATCH (a)-[:CPR]->(b) RETURN b.id AS bid } "
                     "SET a.kids = coalesce(bid, 'none')")
    got = dict(_run(e, A_ROWS + "RETURN a.id, a.kids"))
    assert got["a3"] == "none" and got["a2"] == "b3" and got["a1"] in ("b1", "b2")


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_where_inside_an_optional_call_filters_the_call_not_the_row(graph, route):
    """a1's children have k 11 and 12: none passes `> 12`, so a1 stays with a null, as a3 does."""
    e = graph[route]
    assert _run(e, A_ROWS + "OPTIONAL CALL { WITH a MATCH (a)-[:CPR]->(b) WHERE b.k > 12 RETURN b.id AS bid } "
                           "RETURN a.id AS a, bid ORDER BY a") == [["a1", None], ["a2", "b3"], ["a3", None]]
    assert _run(e, A_ROWS + "OPTIONAL CALL (a) { MATCH (a)-[:CPR]->(b) WHERE b.k > 12 RETURN b } "
                           "RETURN a.id AS a, b.id AS bid ORDER BY a") == [["a1", None], ["a2", "b3"], ["a3", None]]
