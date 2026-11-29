"""4.8.0, live: a procedure call is a CTE of its own wherever it stands, and Cypher's typed answers, run against a database.

The counterpart of tests/unit/test_480_call_chain.py: each case reads back the rows or the stored data, never the SQL,
on both Cypher routes.

Run it with

    IVG_NAMESPACE=IVG470CL IVG_PORT=31972 IVG_TEST_CONTAINER=ivg-iris-enterprise \\
        pytest tests/e2e/test_480_call_e2e.py
"""

from __future__ import annotations

import pytest

from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

CLEAN = "MATCH (n) WHERE n:CL DETACH DELETE n"
#: a1 -> b1, b2; a2 -> b3; b1 -> b3
GRAPH = ("CREATE (a1:CL {id: 'a1', k: 1}), (a2:CL {id: 'a2', k: 2}), (b1:CL {id: 'b1'}), (b2:CL {id: 'b2'}), "
         "(b3:CL {id: 'b3'}), (a1)-[:CR]->(b1), (a1)-[:CR]->(b2), (a2)-[:CR]->(b3), (b1)-[:CR]->(b3)")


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


@pytest.fixture()
def graph(engs):
    _run(engs["sql"], GRAPH)
    return engs


# --- 1. a procedure call is one CTE of its own, joined into the statement where the call stands ------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_second_call_keeps_the_names_of_the_first(graph, route):
    e = graph[route]
    assert _run(e, "CALL ivg.neighbors('a1') YIELD neighbor CALL ivg.neighbors('a2') YIELD neighbor AS nb2 "
                   "RETURN neighbor.id AS x, nb2.id AS y ORDER BY x, y") == [["b1", "b3"], ["b2", "b3"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_second_call_of_another_procedure_is_the_product_of_both(graph, route):
    e = graph[route]
    n = len(_run(e, "CALL ivg.ppr(['a1']) YIELD node, score RETURN node.id"))
    rows = _run(e, "CALL ivg.neighbors('a1') YIELD neighbor CALL ivg.ppr(['a1']) YIELD node AS pn, score "
                   "RETURN neighbor.id AS x, pn.id AS y, score")
    assert n >= 3 and len(rows) == 2 * n
    # the score belongs to the node its row names: a1 is the seed, the highest
    scores = {}
    for x, y, score in rows:
        scores.setdefault(y, set()).add(score)
    assert all(len(v) == 1 for v in scores.values())
    assert max(scores, key=lambda y: next(iter(scores[y]))) == "a1"


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_the_same_name_yielded_twice_is_refused(graph, route):
    e = graph[route]
    with pytest.raises(Exception, match="already bound"):
        _run(e, "CALL ivg.neighbors('a1') YIELD neighbor CALL ivg.neighbors('a2') YIELD neighbor RETURN neighbor.id")


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_call_after_a_match_reads_beside_the_matched_rows(graph, route):
    e = graph[route]
    assert _run(e, "MATCH (n:CL {id: 'a2'}) CALL ivg.neighbors('a1') YIELD neighbor "
                   "RETURN n.id AS n, neighbor.id AS nb ORDER BY nb") == [["a2", "b1"], ["a2", "b2"]]
    assert _run(e, "MATCH (n:CL) WHERE n.id IN ['a1', 'a2'] CALL ivg.neighbors('a1') YIELD neighbor WITH n, neighbor "
                   "RETURN n.id AS n, neighbor.id AS nb ORDER BY n, nb") == [
        ["a1", "b1"], ["a1", "b2"], ["a2", "b1"], ["a2", "b2"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_call_after_an_unwind_or_a_with_reads_beside_its_rows(graph, route):
    e = graph[route]
    assert _run(e, "UNWIND [1, 2] AS i CALL ivg.neighbors('a1') YIELD neighbor "
                   "RETURN i, neighbor.id AS nb ORDER BY i, nb") == [[1, "b1"], [1, "b2"], [2, "b1"], [2, "b2"]]
    assert _run(e, "MATCH (n:CL {id: 'a2'}) WITH n CALL ivg.neighbors('a1') YIELD neighbor "
                   "RETURN n.id AS n, neighbor.id AS nb ORDER BY nb") == [["a2", "b1"], ["a2", "b2"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_match_after_a_call_that_follows_a_match(graph, route):
    e = graph[route]
    assert _run(e, "MATCH (n:CL {id: 'a2'}) CALL ivg.neighbors('a1') YIELD neighbor MATCH (neighbor)-[:CR]->(m) "
                   "RETURN n.id AS n, neighbor.id AS nb, m.id AS m") == [["a2", "b1", "b3"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_set_after_a_call_that_follows_a_match_writes_for_each_row(graph, route):
    e = graph[route]
    _run(e, "MATCH (n:CL {id: 'a2'}) CALL ivg.neighbors('a1') YIELD neighbor SET n.seen = true")
    assert _run(e, "MATCH (n:CL) RETURN n.id AS id, n.seen AS s ORDER BY id") == [
        ["a1", None], ["a2", True], ["b1", None], ["b2", None], ["b3", None]]
    _run(e, "MATCH (n:CL {id: 'a2'}) CALL ivg.neighbors('a1') YIELD neighbor SET neighbor.hit = n.k")
    assert _run(e, "MATCH (n:CL) RETURN n.id AS id, n.hit AS h ORDER BY id") == [
        ["a1", None], ["a2", None], ["b1", 2], ["b2", 2], ["b3", None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_set_reads_the_yielded_value_not_the_node_id(graph, route):
    e = graph[route]
    _run(e, "MATCH (n:CL {id: 'a2'}) CALL ivg.ppr(['a1']) YIELD node, score WHERE score > 0.3 SET n.s = score")
    (a2_score,) = _run(e, "MATCH (n:CL {id: 'a2'}) RETURN n.s")[0]
    (a1_score,) = _run(e, "CALL ivg.ppr(['a1']) YIELD node, score WHERE node.id = 'a1' RETURN score")[0]
    assert isinstance(a2_score, float) and a2_score == pytest.approx(a1_score)


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_create_merge_and_delete_after_a_call_that_follows_a_match(graph, route):
    e = graph[route]
    _run(e, "MATCH (n:CL {id: 'a2'}) CALL ivg.neighbors('a1') YIELD neighbor CREATE (n)-[:SEEN]->(neighbor)")
    assert _run(e, "MATCH (:CL {id: 'a2'})-[:SEEN]->(m) RETURN m.id AS id ORDER BY id") == [["b1"], ["b2"]]
    _run(e, "MATCH (n:CL {id: 'a2'}) CALL ivg.neighbors('a1') YIELD neighbor MERGE (n)-[:SEEN2]->(neighbor)")
    _run(e, "MATCH (n:CL {id: 'a2'}) CALL ivg.neighbors('a1') YIELD neighbor MERGE (n)-[:SEEN2]->(neighbor)")
    assert _run(e, "MATCH (:CL {id: 'a2'})-[r:SEEN2]->(m) RETURN m.id AS id ORDER BY id") == [["b1"], ["b2"]]
    _run(e, "MATCH (n:CL {id: 'a2'}) CALL ivg.neighbors('a1') YIELD neighbor DETACH DELETE neighbor")
    assert _run(e, "MATCH (n:CL) RETURN n.id AS id ORDER BY id") == [["a1"], ["a2"], ["b3"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_call_with_nothing_after_it_stays_the_query(graph, route):
    e = graph[route]
    assert _run(e, "CALL ivg.neighbors('a1') YIELD neighbor RETURN neighbor.id AS id ORDER BY id") == [["b1"], ["b2"]]
