"""4.8.0, live: Cypher that applications write and 4.7.2 refused to parse, now run against a database.

Each case reads back what the query stored or answered: the rows, not the SQL. The constructs: a reserved word as a
property key (`n.end`), a map projection, `CREATE (n:L $props)`, `WITH *, expr AS a`, a delimited parameter name,
`CREATE p = (a)-[:T]->(b)`, `SKIP` and `LIMIT` over constant expressions, `CALL ... YIELD ... SET`, a unary plus.

NOT RUN when this was written: no container was up (the laptop was short of memory). Run it with

    IVG_NAMESPACE=IVG470TIME2 IVG_PORT=31972 IVG_TEST_CONTAINER=ivg-iris-enterprise \\
        pytest tests/e2e/test_480_parse_e2e.py
"""

from __future__ import annotations

import pytest

from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

LABELS = ("PF", "PFX")
CLEAN = "MATCH (n) WHERE n:PF OR n:PFX DETACH DELETE n"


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


def _t(v):
    if isinstance(v, list):
        return [_t(e) for e in v]
    if isinstance(v, dict):
        return {k: _t(e) for k, e in v.items()}
    return (v, type(v).__name__)


def _typed(rows):
    return [[_t(v) for v in r] for r in rows]


# --- keyword-after-dot ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_reserved_word_is_a_property_key(engs, route):
    """`n.end`, `n.order`, `n.limit`, `n.match` are written, read, filtered on and removed like any key."""
    e = engs[route]
    _run(e, "CREATE (:PF {id: 'a', name: 'x'}), (:PF {id: 'b', name: 'y'})")
    _run(e, "MATCH (n:PF {id: 'a'}) SET n.end = 5, n.order = 'o', n.limit = 1.5, n.match = true")
    assert _typed(_run(e, "MATCH (n:PF {id: 'a'}) RETURN n.end, n.order, n.limit, n.match")) == _typed(
        [[5, "o", 1.5, True]]
    )
    assert _run(e, "MATCH (n:PF) WHERE n.end = 5 RETURN n.id") == [["a"]]
    assert _run(e, "MATCH (n:PF) RETURN n.id, n.end ORDER BY n.id") == [["a", 5], ["b", None]]
    _run(e, "MATCH (n:PF {id: 'a'}) SET n.end = n.end + 1")
    assert _run(e, "MATCH (n:PF {id: 'a'}) RETURN n.end") == [[6]]
    _run(e, "MATCH (n:PF {id: 'a'}) REMOVE n.end")
    assert _run(e, "MATCH (n:PF {id: 'a'}) RETURN n.end, n.order") == [[None, "o"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_reserved_word_key_of_a_relationship_a_map_and_a_projection(engs, route):
    e = engs[route]
    _run(e, "CREATE (:PF {id: 'a', `in`: 3})-[:PFR {`is`: 7}]->(:PF {id: 'b'})")
    assert _run(e, "MATCH (:PF {id: 'a'})-[r:PFR]->() RETURN r.is") == [[7]]
    assert _run(e, "MATCH (n:PF {id: 'a'}) RETURN n.in") == [[3]]
    assert _run(e, "RETURN {end: 1, a: 2}.end") == [[1]]
    assert _run(e, "MATCH (n:PF {id: 'a'}) RETURN n {.in, .id}") == [[{"in": 3, "id": "a"}]]
