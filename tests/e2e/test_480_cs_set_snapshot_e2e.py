"""4.8.0, live: every right-hand side of one SET clause reads the graph as it was before the clause, so `SET n.a = n.b,
n.b = n.a` swaps. On both Cypher routes, for MATCH ... SET, MERGE ... SET, ON CREATE SET and ON MATCH SET, on nodes and
relationships. Counterpart of tests/unit/test_480_cs_set_snapshot.py; every case reads the stored data back.

The rule: openCypher's SET is one atomic update of the graph the clause received. Green et al., "Updating graph
databases with Cypher" (PVLDB 12(12), 2019), define a clause as a function from a graph to a graph, its assignments
evaluated against the input graph; the TCK's Set2 [2] reads the same way ("removes the existing property, but not before
SET"). The TCK has no scenario that reads a property an earlier item of the same clause wrote.
"""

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


def _abc(e):
    return _run(e, "MATCH (n:CMA) RETURN n.a, n.b, n.c")


def _keys(e):
    return _run(e, "MATCH (n:CMA) RETURN keys(n)")[0][0]


SEED = "CREATE (:CMA {k: 1, a: 1, b: 2, c: 3})"

NODE_CASES = [
    # id, SET items, [a, b, c] after
    ("swap", "n.a = n.b, n.b = n.a", [2, 1, 3]),
    ("swap_with_arithmetic", "n.a = n.b, n.b = n.a + 10", [2, 11, 3]),
    ("read_after_a_literal", "n.a = 5, n.b = n.a", [5, 1, 3]),
    ("three_cycle", "n.a = n.b, n.b = n.c, n.c = n.a", [2, 3, 1]),
    ("plus_equals_reads_old", "n += {a: 10, b: n.a}", [10, 1, 3]),
    ("plus_equals_swap", "n += {a: n.b, b: n.a}", [2, 1, 3]),
    ("plus_equals_then_item", "n += {a: 10}, n.b = n.a", [10, 1, 3]),
    ("item_then_plus_equals", "n.a = 10, n += {b: n.a}", [10, 1, 3]),
    ("independent_items", "n.a = 7, n.b = 8", [7, 8, 3]),
    ("single_item_reads_itself", "n.a = n.a + 1", [2, 2, 3]),
    ("second_reads_unwritten", "n.a = 9, n.b = n.c", [9, 3, 3]),
    ("a_value_from_a_missing_property", "n.a = n.zz, n.b = n.a", [None, 1, 3]),
]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("name,items,expected", NODE_CASES, ids=[c[0] for c in NODE_CASES])
def test_match_set_reads_the_graph_before_the_clause(engs, route, name, items, expected):
    e = engs[route]
    _run(e, SEED)
    _run(e, f"MATCH (n:CMA) SET {items}")
    assert _abc(e) == [expected]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("name,items,expected", NODE_CASES, ids=[c[0] for c in NODE_CASES])
def test_merge_set_reads_the_graph_before_the_clause(engs, route, name, items, expected):
    e = engs[route]
    _run(e, SEED)
    _run(e, f"MERGE (n:CMA {{k: 1}}) SET {items}")
    assert _abc(e) == [expected]
    assert _run(e, "MATCH (n:CMA) RETURN count(n)") == [[1]]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("name,items,expected", NODE_CASES, ids=[c[0] for c in NODE_CASES])
def test_on_match_set_reads_the_graph_before_the_clause(engs, route, name, items, expected):
    e = engs[route]
    _run(e, SEED)
    _run(e, f"MERGE (n:CMA {{k: 1}}) ON MATCH SET {items}")
    assert _abc(e) == [expected]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_create_set_reads_the_node_as_the_merge_made_it(engs, route):
    e = engs[route]
    _run(e, "MERGE (n:CMA {k: 1}) ON CREATE SET n.a = 5, n.b = n.a, n.c = n.k")
    # b reads `a` as it was before the clause (none); c reads `k`, which the MERGE made
    assert _abc(e) == [[5, None, 1]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_the_clause_leaves_no_working_property_behind(engs, route):
    e = engs[route]
    _run(e, SEED)
    _run(e, "MATCH (n:CMA) SET n.a = n.b, n.b = n.a")
    assert sorted(_keys(e)) == ["a", "b", "c", "k"]
    assert _run(e, "MATCH (n:CMA) RETURN properties(n)") == [[{"k": 1, "a": 2, "b": 1, "c": 3}]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_the_return_after_a_swap_reads_the_new_values(engs, route):
    e = engs[route]
    _run(e, SEED)
    assert _run(e, "MATCH (n:CMA) SET n.a = n.b, n.b = n.a RETURN n.a, n.b") == [[2, 1]]


# --- types and lists survive the swap -----------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_swap_keeps_each_value_its_type(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1, a: 1, b: 's', c: 2.5})")
    _run(e, "MATCH (n:CMA) SET n.a = n.b, n.b = n.c, n.c = n.a")
    assert _abc(e) == [["s", 2.5, 1]]
    _run(e, "CREATE (:CMB {k: 2, a: true, b: [1, 2]})")
    _run(e, "MATCH (n:CMB) SET n.a = n.b, n.b = n.a")
    assert _run(e, "MATCH (n:CMB) RETURN n.a, n.b") == [[[1, 2], True]]


# --- two entities, relationships, labels ------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_swap_between_two_nodes(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1, a: 'x'}), (:CMB {k: 2, a: 'y'})")
    _run(e, "MATCH (n:CMA), (m:CMB) SET n.a = m.a, m.a = n.a")
    assert _run(e, "MATCH (n:CMA) RETURN n.a") == [["y"]]
    assert _run(e, "MATCH (n:CMB) RETURN n.a") == [["x"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_swap_on_a_relationship(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1})-[:R {a: 1, b: 2}]->(:CMB {k: 2})")
    _run(e, "MATCH (:CMA)-[r:R]->(:CMB) SET r.a = r.b, r.b = r.a")
    assert _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN r.a, r.b") == [[2, 1]]
    _run(e, "MATCH (:CMA)-[r:R]->(:CMB) SET r += {a: 10, b: r.a}")
    assert _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN r.a, r.b") == [[10, 2]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_swap_on_each_of_several_nodes(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1, a: 1, b: 2}), (:CMA {k: 2, a: 3, b: 4}), (:CMA {k: 3, a: 5})")
    _run(e, "MATCH (n:CMA) SET n.a = n.b, n.b = n.a")
    assert _run(e, "MATCH (n:CMA) RETURN n.k, n.a, n.b ORDER BY n.k") == [[1, 2, 1], [2, 4, 3], [3, None, 5]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_value_read_after_a_label_set_sees_the_labels_before_the_clause(engs, route):
    e = engs[route]
    _run(e, SEED)
    _run(e, "MATCH (n:CMA) SET n:CMC, n.a = size(labels(n))")
    assert _abc(e) == [[1, 2, 3]]
    assert _run(e, "MATCH (n:CMA:CMC) RETURN count(n)") == [[1]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_two_clauses_are_still_sequential(engs, route):
    e = engs[route]
    _run(e, SEED)
    _run(e, "MATCH (n:CMA) SET n.a = n.b SET n.b = n.a")
    assert _abc(e) == [[2, 2, 3]]



@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_plus_equals_of_a_map_only_the_row_knows_is_refused_as_before_and_writes_nothing(engs, route):
    e = engs[route]
    _run(e, SEED)
    # it raised AttributeError ('Variable' object has no attribute 'variable') while the snapshot looked for a property
    with pytest.raises(SyntaxError, match="not known before the query runs"):
        _run(e, "MATCH (n:CMA) SET n.a = 9, n += properties(n)")
    assert _abc(e) == [[1, 2, 3]]
