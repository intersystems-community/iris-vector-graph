"""4.8.0, live: `MERGE ... ON MATCH SET` / `ON CREATE SET` values that read the merged node, on both Cypher routes
(`default` and `sql`). Counterpart of tests/unit/test_480_cm_merge_actions.py: each case reads back the stored data,
and every expected value is worked out by hand from the data the test creates."""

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


# --- 1. ON MATCH SET / ON CREATE SET read the merged node ------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_match_adds_one_to_a_stored_number(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1, c: 5})")
    _run(e, "MERGE (n:CMA {k: $k}) ON MATCH SET n.c = n.c + 1", {"k": 1})
    assert _nodes(e) == [[1, 6, None, None, None]]
    _run(e, "MERGE (n:CMA {k: $k}) ON MATCH SET n.c = coalesce(n.c, 0) + 1", {"k": 1})
    assert _nodes(e) == [[1, 7, None, None, None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_match_coalesce_over_a_null_property_starts_at_the_default(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1})")
    _run(e, "MERGE (n:CMA {k: $k}) ON MATCH SET n.c = coalesce(n.c, 0) + 1", {"k": 1})
    assert _nodes(e) == [[1, 1, None, None, None]]
    # null + 1 is null: the property is not written
    _run(e, "MERGE (n:CMA {k: $k}) ON MATCH SET n.x = n.y + 1", {"k": 1})
    assert _nodes(e) == [[1, 1, None, None, None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_match_copies_one_property_to_another(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1, y: 7}), (:CMA {k: 2})")
    _run(e, "MERGE (n:CMA {k: 1}) ON MATCH SET n.x = n.y")
    _run(e, "MERGE (n:CMA {k: 2}) ON MATCH SET n.x = n.y")
    assert _nodes(e) == [[1, None, 7, 7, None], [2, None, None, None, None]]
    _run(e, "MERGE (n:CMA {k: 1}) ON MATCH SET n.c = coalesce(n.zz, n.y)")
    assert _nodes(e)[0] == [1, 7, 7, 7, None]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_match_case_and_functions_of_the_node(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1, y: 4}), (:CMA {k: 2, y: 2})")
    _run(e, "MERGE (n:CMA {k: 1}) ON MATCH SET n.x = CASE WHEN n.y > 3 THEN 'big' ELSE 'small' END")
    _run(e, "MERGE (n:CMA {k: 2}) ON MATCH SET n.x = CASE WHEN n.y > 3 THEN 'big' ELSE 'small' END")
    assert _nodes(e) == [[1, None, "big", 4, None], [2, None, "small", 2, None]]
    _run(e, "MERGE (n:CMA {k: 1}) ON MATCH SET n.c = size(toString(n.y * 100))")
    assert _nodes(e)[0][1] == 3


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_match_appends_to_a_list_property(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1, l: [1, 2]})")
    _run(e, "MERGE (n:CMA {k: 1}) ON MATCH SET n.l = n.l + [3]")
    assert _nodes(e) == [[1, None, None, None, [1, 2, 3]]]
    _run(e, "MERGE (n:CMA {k: 1}) ON MATCH SET n.l = coalesce(n.l, []) + [4]")
    assert _nodes(e) == [[1, None, None, None, [1, 2, 3, 4]]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_match_plus_equals_a_map_built_from_the_node(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1, c: 5, y: 4})")
    _run(e, "MERGE (n:CMA {k: 1}) ON MATCH SET n += {c: n.c + 10, x: coalesce(n.y, 0) * 2}")
    assert _nodes(e) == [[1, 15, 8, 4, None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_match_of_a_node_matched_by_label_only_updates_every_match(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1, c: 5}), (:CMA {k: 2, c: 7}), (:CMA {k: 3})")
    _run(e, "MERGE (n:CMA) ON MATCH SET n.x = coalesce(n.c, 0) + 100")
    assert _nodes(e) == [[1, 5, 105, None, None], [2, 7, 107, None, None], [3, None, 100, None, None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_create_reads_the_properties_just_created_and_on_match_does_not_fire(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1, c: 5})")
    # one SET action: `n.x` reads `n.c` as it was before the action (none; 4.8.0, tests/e2e/test_480_cs_set_snapshot_e2e.py)
    q = "MERGE (n:CMA {k: $k}) ON CREATE SET n.c = 3, n.x = coalesce(n.c, 0) + 1 ON MATCH SET n.y = n.c * 2"
    _run(e, q, {"k": 9})
    assert _nodes(e) == [[1, 5, None, None, None], [9, 3, 1, None, None]]
    _run(e, q, {"k": 1})
    assert _nodes(e) == [[1, 5, None, 10, None], [9, 3, 1, None, None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_match_on_a_relationship_counts_up(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1})-[:R {count: 1}]->(:CMB {k: 2})")
    q = "MATCH (a:CMA {k: 1}), (b:CMB {k: 2}) MERGE (a)-[r:R]->(b) ON MATCH SET r.count = r.count + 1"
    _run(e, q)
    _run(e, q)
    assert _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN r.count") == [[3]]
    q2 = "MATCH (a:CMA {k: 1}), (b:CMB {k: 2}) MERGE (a)-[r:R]->(b) ON MATCH SET r.count = coalesce(r.count, 0) + 10"
    _run(e, q2)
    assert _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN r.count") == [[13]]
    assert _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN count(r)") == [[1]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_create_sets_a_new_relationship_and_on_match_counts_the_next_runs_up(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1}), (:CMB {k: 2})")
    first = ("MATCH (a:CMA {k: 1}), (b:CMB {k: 2}) MERGE (a)-[r:R]->(b) "
             "ON CREATE SET r.count = 1 ON MATCH SET r.count = coalesce(r.count, 0) + 100")
    _run(e, first)
    assert _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN r.count") == [[1]]  # created: ON MATCH did not fire
    count = ("MATCH (a:CMA {k: 1}), (b:CMB {k: 2}) MERGE (a)-[r:R]->(b) "
             "ON MATCH SET r.count = coalesce(r.count, 0) + 1")
    for expected in (2, 3):
        _run(e, count)
        assert _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN r.count") == [[expected]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_create_does_not_write_a_matched_relationship(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1})-[:R {count: 5}]->(:CMB {k: 2})")
    q = "MATCH (a:CMA {k: 1}), (b:CMB {k: 2}) MERGE (a)-[r:R]->(b) ON CREATE SET r.count = 1"
    _run(e, q)
    assert _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN r.count") == [[5]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_match_on_a_relationship_with_no_property_stays_without_it(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1})-[:R]->(:CMB {k: 2})")
    q = "MATCH (a:CMA {k: 1}), (b:CMB {k: 2}) MERGE (a)-[r:R]->(b) ON MATCH SET r.count = r.count + 1"
    _run(e, q)
    # null + 1 is null: openCypher leaves the property unset
    assert _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN r.count") == [[None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_match_on_relationships_of_several_matches_updates_each(engs, route):
    e = engs[route]
    _run(e, "CREATE (a1:CMA {k: 1})-[:R {count: 3}]->(b:CMB {k: 2}), (a2:CMA {k: 7})-[:R {count: 10}]->(b)")
    q = "MATCH (a:CMA), (b:CMB {k: 2}) MERGE (a)-[r:R]->(b) ON MATCH SET r.count = r.count + 1"
    _run(e, q)
    assert _run(e, "MATCH (a:CMA)-[r:R]->(:CMB) RETURN a.k, r.count ORDER BY a.k") == [[1, 4], [7, 11]]
