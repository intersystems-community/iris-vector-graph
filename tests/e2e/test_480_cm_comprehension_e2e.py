"""4.8.0, live: pattern comprehensions that read variables bound outside them, on both Cypher routes. Counterpart of
tests/unit/test_480_cm_comprehension.py; the graph is made in each test and every answer is worked out by hand."""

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


def _nodes(e, label="CMA"):
    """[k, c, x, y, l] of each node of the label, by k then c."""
    return _run(e, f"MATCH (n:{label}) RETURN n.k, n.c, n.x, n.y, n.l ORDER BY n.k, n.c")


# --- 3. pattern comprehensions that read variables bound outside them -------------------------------------------------

# a(x 1) -> b(x 5, bee), a -> c(x 0, sea), b -> f(x 7, eff), d(x 2) -> e(x 9, eee)
GRAPH = (
    "CREATE (a:CMA {id: 'a', x: 1})-[:R {w: 2}]->(b:CMA {id: 'b', x: 5, name: 'bee'}), "
    "(a)-[:R {w: 0}]->(:CMA {id: 'c', x: 0, name: 'sea'}), "
    "(b)-[:R {w: 3}]->(:CMA {id: 'f', x: 7, name: 'eff'}), "
    "(:CMA {id: 'd', x: 2})-[:R]->(:CMA {id: 'e', x: 9, name: 'eee'})"
)
# the neighbours with a larger x, by node
UP = [["a", ["b"]], ["b", ["f"]], ["c", []], ["d", ["e"]], ["e", []], ["f", []]]


@pytest.fixture()
def graph(engs):
    _run(engs["sql"], GRAPH)
    return engs


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize(
    "query",
    [
        "MATCH (a:CMA) RETURN a.id, [(a)-[:R]->(b) WHERE b.x > a.x | b.id] AS l ORDER BY a.id",
        "MATCH (a:CMA) WITH a, [(a)-[:R]->(b) WHERE b.x > a.x | b.id] AS l RETURN a.id, l ORDER BY a.id",
        "MATCH (a:CMA) WITH a RETURN a.id, [(a)-[:R]->(b) WHERE b.x > a.x | b.id] AS l ORDER BY a.id",
        "MATCH (a:CMA) WITH a, a.x AS ax RETURN a.id, [(a)-[:R]->(b) WHERE b.x > ax | b.id] AS l ORDER BY a.id",
        "MATCH (a:CMA) WITH a ORDER BY a.id RETURN a.id, [(a)-[:R]->(b) WHERE b.x > a.x | b.id] AS l ORDER BY a.id",
        "MATCH (a:CMA) WITH collect(a) AS ns UNWIND ns AS a "
        "RETURN a.id, [(a)-[:R]->(b) WHERE b.x > a.x | b.id] AS l ORDER BY a.id",
        "MATCH (a:CMA), (z:CMA {id: 'f'}) RETURN a.id, [(a)-[:R]->(b) WHERE b.x > z.x - 3 | b.id] AS l ORDER BY a.id",
    ],
    ids=["return", "with", "stage-node", "stage-scalar", "stage-order", "unwound-node", "second-node"],
)
def test_comprehension_where_reads_an_outer_variable(graph, route, query):
    # `z.x - 3` is 4: the same neighbours as `b.x > a.x` for this graph
    assert _run(graph[route], query) == UP


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_comprehension_where_reads_an_unwind_variable(graph, route):
    q = "UNWIND [1, 5] AS t MATCH (a:CMA {id: 'a'}) RETURN t, [(a)-[:R]->(b) WHERE b.x > t | b.id] AS l ORDER BY t"
    # b.x is 5 and 0: above 1 only b; above 5 none
    assert _run(graph[route], q) == [[1, ["b"]], [5, []]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_comprehension_in_where_and_order_by_reads_outer_variables(graph, route):
    e = graph[route]
    assert _run(e, "MATCH (a:CMA) WHERE size([(a)-[:R]->(b) WHERE b.x > a.x | b.id]) > 0 RETURN a.id ORDER BY a.id") == [
        ["a"], ["b"], ["d"]]
    assert _run(e, "MATCH (a:CMA) WITH a WHERE size([(a)-[:R]->(b) WHERE b.x > a.x | b.id]) > 0 "
                   "RETURN a.id ORDER BY a.id") == [["a"], ["b"], ["d"]]
    assert _run(e, "MATCH (a:CMA) WHERE a.x > 0 "
                   "RETURN a.id ORDER BY size([(a)-[:R]->(b) WHERE b.x > a.x | b.id]) DESC, a.id") == [
        ["a"], ["b"], ["d"], ["e"], ["f"]]
    assert _run(e, "MATCH (a:CMA) WITH a, size([(a)-[:R]->(b) WHERE b.x > a.x | 1]) AS c ORDER BY c DESC, a.id "
                   "RETURN a.id, c") == [["a", 1], ["b", 1], ["d", 1], ["c", 0], ["e", 0], ["f", 0]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_nested_comprehension_reads_the_outermost_variable(graph, route):
    e = graph[route]
    # for each neighbour b of a, the neighbours c of b with a larger x than a: a -> b -> f only
    q = ("MATCH (a:CMA) RETURN a.id, size([(a)-[:R]->(b) | size([(b)-[:R]->(c) WHERE c.x > a.x | c.id])]) AS n "
         "ORDER BY a.id")
    assert _run(e, q) == [["a", 2], ["b", 1], ["c", 0], ["d", 1], ["e", 0], ["f", 0]]
    q = ("MATCH (a:CMA {id: 'a'}) RETURN [(a)-[:R]->(b) WHERE b.id = 'b' | [(b)-[:R]->(c) WHERE c.x > a.x | c.id]] AS l")
    assert _run(e, q) == [[[["f"]]]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_two_comprehensions_added_concatenate(graph, route):
    e = graph[route]
    q = ("MATCH (a:CMA) RETURN a.id, [(a)-[:R]->(b) WHERE b.x > a.x | b.id] + [(a)<-[:R]-(b) WHERE b.x < a.x | b.id] "
         "AS l ORDER BY a.id")
    # a: out b (5>1) + in none; b: out f + in a (1<5); c: none + in a (1<0 no); d: out e + none; e: none + in d; f: none + in b
    assert _run(e, q) == [["a", ["b"]], ["b", ["f", "a"]], ["c", []], ["d", ["e"]], ["e", ["d"]], ["f", ["b"]]]
    q = "MATCH (a:CMA {id: 'b'}) RETURN ['y'] + [(a)<-[:R]-(b) | b.id] + ['z'] AS l, size([(a)-[:R]->(b) | b.id] + [(a)<-[:R]-(b) | b.id]) AS n"
    assert _run(e, q) == [[["y", "a", "z"], 2]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_reduce_over_a_comprehension_that_lists_nothing_is_its_start(graph, route):
    q = "MATCH (a:CMA {id: 'e'}) RETURN reduce(s = 0, v IN [(a)-[:R]->(b) | b.x] | s + v) AS r"
    assert _run(graph[route], q) == [[0]]
    q = "MATCH (a:CMA {id: 'a'}) RETURN reduce(s = 0, v IN [(a)-[:R]->(b) | b.x] | s + v) AS r"
    assert _run(graph[route], q) == [[5]]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize(
    "query",
    [
        "MATCH (a:CMA {id: 'a'}) RETURN [(a)-[:R]->(b) WHERE b.x > a.x | b.id] AS l, b",
        "MATCH (a:CMA {id: 'a'}) RETURN [(a)-[:R]->(b) | b.name] AS l, b.name",
        "MATCH (a:CMA {id: 'a'}) WITH [(a)-[:R]->(b) | b.name] AS l RETURN l, b",
        "MATCH (a:CMA {id: 'a'}) WITH a, [(a)-[:R]->(b) | b.name] AS l RETURN l, b.name",
        "MATCH (a:CMA {id: 'a'}) WHERE size([(a)-[:R]->(b) | b.id]) > 0 RETURN b.id",
        "MATCH (a:CMA {id: 'a'}) RETURN a.id ORDER BY [(a)-[:R]->(b) | b.id], b.id",
        "MATCH (a:CMA {id: 'a'}) RETURN [(a)-[:R]->(b) | [(b)-[:R]->(c) | c.id]] AS l, c",
        "MATCH (a:CMA {id: 'a'}) RETURN [(a)-[:R]->(b) | z.id] AS l",
    ],
)
def test_a_variable_only_a_comprehension_binds_is_a_scope_error_after_it(graph, route, query):
    with pytest.raises(SyntaxError, match="Undefined variable"):
        _run(graph[route], query)


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_name_a_comprehension_bound_is_free_to_bind_again_after_it(graph, route):
    q = ("MATCH (a:CMA {id: 'a'}) WITH a, [(a)-[:R]->(b) | b.id] AS l MATCH (b:CMA {id: 'f'}) "
         "RETURN size(l), b.id")
    assert _run(graph[route], q) == [[2, "f"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_comprehension_listing_a_comprehension_holds_lists_not_strings(graph, route):
    e = graph[route]
    q = "MATCH (a:CMA {id: 'a'}) RETURN [(a)-[:R]->(b) WHERE b.id = 'b' | [(b)-[:R]->(c) | c.id]] AS l"
    assert _run(e, q) == [[[["f"]]]]
    q = "MATCH (a:CMA {id: 'b'}) RETURN [(a)-[:R]->(b) | [(b)-[:R]->(c) | c.id]] AS l"
    assert _run(e, q) == [[[[]]]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_two_hop_comprehension_after_a_with_and_a_start_bound_by_where(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {id: 'p', a: 1})-[:T]->(:CMA {id: 'q', a: 2})-[:T]->(:CMA {id: 'r', a: 3})")
    two = "MATCH (n:CMA {id: 'p'}) WITH n RETURN [(n)-->(k)-->(j) | j.a]"
    assert _run(e, two) == [[[3]]]
    free = "MATCH (n:CMA {id: $id}) RETURN [(a)-->(m) WHERE a = n | m.a]"
    assert _run(e, free, {"id": "p"}) == [[[2]]]
    assert _run(e, free, {"id": "q"}) == [[[3]]]
    assert _run(e, free, {"id": "r"}) == [[[]]]
