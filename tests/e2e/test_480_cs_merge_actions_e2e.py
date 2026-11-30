"""4.8.0, live: `MERGE ... ON CREATE SET` acts only on what the MERGE created and `ON MATCH SET` only on what it matched,
for a node and for a relationship, on both Cypher routes (`default` and `sql`). Every case reads the stored data back.

openCypher (Merge, "ON CREATE" / "ON MATCH"): ON CREATE runs only when the pattern was created, ON MATCH only when it
was matched.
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


NODE_SET = {
    "both": "ON CREATE SET {v}.p = 'created' ON MATCH SET {v}.p = 'matched'",
    "create_only": "ON CREATE SET {v}.p = 'created'",
    "match_only": "ON MATCH SET {v}.p = 'matched'",
    "both_map": "ON CREATE SET {v} += {{p: 'created'}} ON MATCH SET {v} += {{p: 'matched'}}",
    "create_only_map": "ON CREATE SET {v} += {{p: 'created'}}",
    "match_only_map": "ON MATCH SET {v} += {{p: 'matched'}}",
    "both_expr": "ON CREATE SET {v}.p = 'c' + toString(1 + 1) ON MATCH SET {v}.p = 'm' + toString(1 + 1)",
}
# what a MERGE that creates, and one that matches, leaves in `p` (the value an object had before is 'old')
EXPECT = {
    "both": ("created", "matched"),
    "create_only": ("created", "old"),
    "match_only": (None, "matched"),
    "both_map": ("created", "matched"),
    "create_only_map": ("created", "old"),
    "match_only_map": (None, "matched"),
    "both_expr": ("c2", "m2"),
}


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("existing", [False, True], ids=["created", "matched"])
@pytest.mark.parametrize("actions", sorted(NODE_SET))
def test_node_merge_actions_fire_only_for_what_the_merge_did(engs, route, existing, actions):
    e = engs[route]
    if existing:
        _run(e, "CREATE (:CMA {k: 1, p: 'old'})")
    _run(e, "MERGE (n:CMA {k: 1}) " + NODE_SET[actions].format(v="n"))
    want = EXPECT[actions][1 if existing else 0]
    assert _run(e, "MATCH (n:CMA) RETURN n.k, n.p") == [[1, want]]


REL_FORMS = {
    "match_bound": ("MATCH (a:CMA {k: 1}), (b:CMB {k: 2}) MERGE (a)-[r:R]->(b) ", "CREATE (:CMA {k: 1}), (:CMB {k: 2})"),
    "inline": ("MERGE (a:CMA {k: 1})-[r:R]->(b:CMB {k: 2}) ", None),
}


def _seed_rel(e, form, existing):
    _, seed = REL_FORMS[form]
    if seed is not None:
        _run(e, seed)
    if existing:
        _run(e, "MATCH (a:CMA {k: 1}), (b:CMB {k: 2}) CREATE (a)-[:R {p: 'old'}]->(b)" if seed else
              "CREATE (:CMA {k: 1})-[:R {p: 'old'}]->(:CMB {k: 2})")


# `MERGE (a:CMA {k: 1})-[r:R]->(b:CMB {k: 2})` with no MATCH before it makes the whole pattern again on every run (a
# node found by a property is not matched), and its ON CREATE / ON MATCH writes of `r` raise SQLCODE -1: KNOWN_ISSUES
_INLINE_OPEN = pytest.mark.xfail(strict=True, reason="MERGE of a whole pattern of property-keyed nodes: KNOWN_ISSUES")


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("existing", [False, True], ids=["created", "matched"])
@pytest.mark.parametrize("form", ["match_bound", pytest.param("inline", marks=_INLINE_OPEN)])
@pytest.mark.parametrize("actions", sorted(NODE_SET))
def test_relationship_merge_actions_fire_only_for_what_the_merge_did(engs, route, existing, form, actions):
    e = engs[route]
    _seed_rel(e, form, existing)
    _run(e, REL_FORMS[form][0] + NODE_SET[actions].format(v="r"))
    want = EXPECT[actions][1 if existing else 0]
    assert _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN r.p") == [[want]]
    assert _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN count(r)") == [[1]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_create_on_several_pairs_writes_only_the_new_pair(engs, route):
    e = engs[route]
    _run(e, "CREATE (a1:CMA {k: 1}), (a2:CMA {k: 2}), (b1:CMB {k: 1}), (b2:CMB {k: 2}), "
            "(a1)-[:R {p: 'old'}]->(b1)")
    _run(e, "MATCH (a:CMA), (b:CMB) MERGE (a)-[r:R]->(b) ON CREATE SET r.p = 'created' ON MATCH SET r.p = 'matched'")
    assert _run(e, "MATCH (a:CMA)-[r:R]->(b:CMB) RETURN a.k, b.k, r.p ORDER BY a.k, b.k") == [
        [1, 1, "matched"], [1, 2, "created"], [2, 1, "created"], [2, 2, "created"],
    ]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_on_create_counter_survives_a_second_run(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {k: 1}), (:CMB {k: 2})")
    q = ("MATCH (a:CMA {k: 1}), (b:CMB {k: 2}) MERGE (a)-[r:R]->(b) "
         "ON CREATE SET r.count = 1 ON MATCH SET r.count = r.count + 1")
    for expected in (1, 2, 3):
        _run(e, q)
        assert _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN r.count") == [[expected]]
