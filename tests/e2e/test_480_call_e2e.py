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


# --- 2. a number answered as its text, or as the other number type -----------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_coalesce_of_constants_answers_the_first_value_with_its_type(engs, route):
    e = engs[route]
    # one after the other: IRIS caches a bare literal under the type it first met (a 'a' after a 7 answered 0)
    assert ns463.typed(_run(e, "RETURN coalesce(null, 7) AS c")) == [[(7, "int")]]
    assert ns463.typed(_run(e, "RETURN coalesce(null, 'a', 2.5) AS c")) == [[("a", "str")]]
    assert ns463.typed(_run(e, "RETURN coalesce(null, 2.5) AS c")) == [[(2.5, "float")]]
    assert ns463.typed(_run(e, "RETURN coalesce(null, true) AS c")) == [[(True, "bool")]]
    assert ns463.typed(_run(e, "RETURN coalesce(null, null) AS c")) == [[(None, "NoneType")]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_map_read_by_a_key_answers_the_typed_value(engs, route):
    e = engs[route]
    assert ns463.typed(_run(e, "WITH {a: 1} AS m, 'a' AS k RETURN m[k] AS v")) == [[(1, "int")]]
    assert ns463.typed(_run(e, "WITH {a: 1} AS m RETURN m['a'] AS v")) == [[(1, "int")]]
    assert ns463.typed(_run(e, "WITH {a: 1.5, b: 'x'} AS m, 'a' AS k RETURN m[k] AS v, m['b'] AS b")) == [
        [(1.5, "float"), ("x", "str")]]
    assert ns463.typed(_run(e, "UNWIND ['a', 'b'] AS k WITH {a: 1.5, b: 'x'} AS m, k RETURN m[k] AS v")) == [
        [(1.5, "float")], [("x", "str")]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_reduce_over_integers_is_an_integer(engs, route):
    e = engs[route]
    assert ns463.typed(_run(e, "RETURN reduce(s = 0, x IN [1, 2, 3] | s + x) AS r")) == [[(6, "int")]]
    assert ns463.typed(_run(e, "RETURN reduce(s = 0, x IN [1, 2, 3] | s + x * 2) AS r")) == [[(12, "int")]]
    assert ns463.typed(_run(e, "RETURN reduce(s = 0.0, x IN [1, 2, 3] | s + x) AS r")) == [[(6.0, "float")]]
    assert ns463.typed(_run(e, "RETURN reduce(s = 0, x IN [1, 2.5] | s + x) AS r")) == [[(3.5, "float")]]
    assert ns463.typed(_run(e, "UNWIND [[1, 2], [3]] AS l RETURN reduce(s = 0, x IN l | s + x) AS r")) == [
        [(3, "int")], [(3, "int")]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_reduce_with_a_step_other_than_a_sum_is_worked_out_or_refused(engs, route):
    e = engs[route]
    assert ns463.typed(_run(e, "RETURN reduce(s = 1, x IN [2, 3, 4] | s * x) AS r")) == [[(24, "int")]]
    assert ns463.typed(_run(e, "RETURN reduce(s = '', x IN ['a', 'b'] | s + x) AS r")) == [[("ab", "str")]]
    assert ns463.typed(_run(e, "RETURN reduce(s = 1, x IN $l | s * x) AS r", {"l": [2, 5]})) == [[(10, "int")]]
    with pytest.raises(Exception, match="acc \\+ <expression of x>"):
        _run(e, "UNWIND [[1, 2]] AS l RETURN reduce(s = 1, x IN l | s * x) AS r")


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_coalesce_of_a_parameter_and_a_stored_value_keeps_the_type_of_the_winner(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CL {id: 'p', a: 1.25, i: 3}), (:CL {id: 'q'})")
    q = "MATCH (n:CL {id: 'p'}) RETURN coalesce($v, n.a) AS c"
    assert ns463.typed(_run(e, q, {"v": 7})) == [[(7, "int")]]
    assert ns463.typed(_run(e, q, {"v": None})) == [[(1.25, "float")]]
    assert ns463.typed(_run(e, q, {"v": "s"})) == [[("s", "str")]]
    assert ns463.typed(_run(e, q, {"v": 2.0})) == [[(2.0, "float")]]
    assert ns463.typed(_run(e, q, {"v": True})) == [[(True, "bool")]]
    assert ns463.typed(_run(e, q, {"v": False})) == [[(False, "bool")]]
    assert ns463.typed(_run(e, q, {"v": "x') OR 1=1 --"})) == [[("x') OR 1=1 --", "str")]]
    q = "MATCH (n:CL {id: 'q'}) RETURN coalesce(n.a, $v, 9) AS c"
    assert ns463.typed(_run(e, q, {"v": None})) == [[(9, "int")]]
    assert ns463.typed(_run(e, q, {"v": 2.5})) == [[(2.5, "float")]]
    assert ns463.typed(_run(e, q, {"v": True})) == [[(True, "bool")]]
    assert ns463.typed(_run(e, q, {"v": "t"})) == [[("t", "str")]]
    q = "MATCH (n:CL {id: 'p'}) RETURN coalesce(n.zz, n.i) AS c"
    assert ns463.typed(_run(e, q)) == [[(3, "int")]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_whole_float_computed_into_a_relationship_property_reads_back_a_float(graph, route):
    e = graph[route]
    _run(e, "MATCH (a:CL {id: 'a1'}), (b:CL {id: 'b1'}) CREATE (a)-[:CW {w: a.k * 1.0, v: a.k + 1, z: 2.0}]->(b)")
    assert ns463.typed(_run(e, "MATCH (:CL {id: 'a1'})-[r:CW]->() RETURN r.w AS w, r.v AS v, r.z AS z")) == [
        [(1.0, "float"), (2, "int"), (2.0, "float")]]


# --- 3. a correlated CALL { } subquery: the columns follow the RETURN, the value reads in a WITH, an UNWIND value is a value


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize(
    "form",
    ["CALL (a) { MATCH (a)-[:CR]->(m) RETURN count(m) AS c }", "CALL { WITH a MATCH (a)-[:CR]->(m) RETURN count(m) AS c }"],
)
def test_a_correlated_aggregate_keeps_the_order_of_the_return(graph, route, form):
    e = graph[route]
    r = e.execute_cypher(f"MATCH (a:CL) WHERE a.id STARTS WITH 'a' {form} RETURN a.id, c ORDER BY a.id", {},
                         raise_on_error=True)
    assert list(r.columns) == ["a.id", "c"] and r.rows == [["a1", 2], ["a2", 1]]
    r = e.execute_cypher(f"MATCH (a:CL) WHERE a.id STARTS WITH 'a' {form} RETURN c, a.id ORDER BY a.id", {},
                         raise_on_error=True)
    assert list(r.columns) == ["c", "a.id"] and r.rows == [[2, "a1"], [1, "a2"]]
    r = e.execute_cypher(f"MATCH (a:CL) WHERE a.id STARTS WITH 'a' {form} RETURN a.id AS i, c AS n, a.k AS k "
                         "ORDER BY i", {}, raise_on_error=True)
    assert list(r.columns) == ["i", "n", "k"] and r.rows == [["a1", 2, 1], ["a2", 1, 2]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_correlated_aggregate_the_return_does_not_name_is_not_a_column(graph, route):
    e = graph[route]
    r = e.execute_cypher("MATCH (a:CL) WHERE a.id STARTS WITH 'a' CALL (a) { MATCH (a)-[:CR]->(m) RETURN count(m) AS c } "
                         "RETURN a.id ORDER BY a.id", {}, raise_on_error=True)
    assert list(r.columns) == ["a.id"] and r.rows == [["a1"], ["a2"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_correlated_aggregate_can_be_filtered_and_ordered_by(graph, route):
    e = graph[route]
    assert _run(e, "MATCH (a:CL) CALL (a) { MATCH (a)-[:CR]->(m) RETURN count(m) AS c } WITH a, c WHERE c > 1 "
                   "RETURN a.id AS id, c") == [["a1", 2]]
    assert _run(e, "MATCH (a:CL) CALL (a) { MATCH (a)-[:CR]->(m) RETURN count(m) AS c } "
                   "RETURN a.id AS id ORDER BY c DESC, id LIMIT 3") == [["a1"], ["a2"], ["b1"]]
    assert _run(e, "MATCH (a:CL) CALL (a) { MATCH (a)-[:CR]->(m) RETURN count(m) AS c } WITH a, c * 10 AS d "
                   "RETURN a.id AS id, d ORDER BY d DESC, id LIMIT 2") == [["a1", 20], ["a2", 10]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_value_imported_from_an_unwind_is_a_value(engs, route):
    e = engs[route]
    assert _run(e, "UNWIND [1, 2] AS x CALL { WITH x RETURN x * 10 AS y } RETURN x, y ORDER BY x") == [
        [1, 10], [2, 20]]
    assert _run(e, "UNWIND [1, 2] AS x CALL (x) { RETURN x + 1 AS y } RETURN x, y ORDER BY x") == [[1, 2], [2, 3]]
    assert _run(e, "UNWIND ['p', 'q'] AS s CALL (s) { RETURN s + '!' AS t } RETURN s, t ORDER BY s") == [
        ["p", "p!"], ["q", "q!"]]
    assert _run(e, "WITH 5 AS w CALL (w) { RETURN w + 2 AS y } RETURN w, y") == [[5, 7]]
    _run(e, "CREATE (:CL {id: 'iv', i: 3})")
    assert _run(e, "MATCH (a:CL {id: 'iv'}) WITH a.i AS w CALL (w) { RETURN w * 2 AS y } RETURN w, y") == [[3, 6]]
