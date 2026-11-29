"""4.8.0, live: Cypher scope errors and computed values, run against a database.

The counterpart of tests/unit/test_480_scope.py: each case reads back the rows or the stored data, never the SQL.

Run it with

    IVG_NAMESPACE=IVG470SC IVG_PORT=31972 IVG_TEST_CONTAINER=ivg-iris-enterprise \\
        pytest tests/e2e/test_480_scope_e2e.py
"""

from __future__ import annotations

import pytest

from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

CLEAN = "MATCH (n) WHERE n:SC OR n:SCX OR n:SCY DETACH DELETE n"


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


# --- 1. a WITH's WHERE reads the projected name in IN, CONTAINS, STARTS WITH, ENDS WITH, =~ -------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_with_where_alias_in_a_list_and_string_operators(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {k: 1, label: 'x'}), (:SC {k: 2, label: 'y'}), (:SC {k: 3, label: 'xyz'}), (:SC {k: 4, label: 'q'})")
    base = "MATCH (a:SC) WITH a.k AS k, a.label AS al WHERE "
    assert _run(e, base + "al IN ['x', 'y'] RETURN k ORDER BY k") == [[1], [2]]
    assert _run(e, base + "NOT al IN ['x', 'y'] RETURN k ORDER BY k") == [[3], [4]]
    assert _run(e, base + "al IN $l AND k > 1 RETURN k ORDER BY k", {"l": ["x", "y", "xyz"]}) == [[2], [3]]
    assert _run(e, base + "al CONTAINS 'y' RETURN k ORDER BY k") == [[2], [3]]
    assert _run(e, base + "al STARTS WITH 'x' RETURN k ORDER BY k") == [[1], [3]]
    assert _run(e, base + "al ENDS WITH 'z' RETURN k ORDER BY k") == [[3]]
    assert _run(e, base + "al =~ 'x.*' RETURN k ORDER BY k") == [[1], [3]]


# --- 2. a name a WITH did not carry is bound again by a later clause ------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_name_a_with_dropped_binds_again(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {k: 1}), (:SC {k: 2}), (:SCY {k: 10})")
    # n was a node; after the WITH it is out of scope, so UNWIND binds it as a number
    assert _run(e, "MATCH (n:SC) WITH n.k AS i UNWIND [7, 8] AS n RETURN i, n ORDER BY i, n") == [
        [1, 7], [1, 8], [2, 7], [2, 8]]
    # a scalar the WITH dropped is bound again as a node
    assert _run(e, "UNWIND [1] AS n WITH 5 AS v MATCH (n:SCY) RETURN v, n.k") == [[5, 10]]
    # a node as a count's group, rebound as a different node
    assert _run(e, "MATCH (n:SC) WITH count(*) AS c MATCH (n:SCY) RETURN c, n.k") == [[2, 10]]
    # a relationship variable the WITH dropped is bound again as a node
    _run(e, "CREATE (:SCX {k: 1})-[:SCR {w: 5}]->(:SCX {k: 2})")
    assert _run(e, "MATCH (:SCX)-[r:SCR]->() WITH r.w AS w MATCH (r:SCY) RETURN w, r.k") == [[5, 10]]


# --- 3. relationships(p) of a path a WITH carries -------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_relationships_of_a_carried_path(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SCX {k: 1})-[:SCR {w: 5}]->(:SCY {k: 2})-[:SCS]->(:SCY {k: 3})")
    # the carried path keeps node ids and relationship types: relationships(p) lists the types, in path order
    assert _run(e, "MATCH p = (:SCX)-[:SCR]->(:SCY)-[:SCS]->(:SCY) WITH p RETURN relationships(p), length(p)") == [
        [["SCR", "SCS"], 2]]
    assert _run(e, "MATCH p = (:SCX)-[:SCR]->(:SCY) WITH p AS q RETURN size(relationships(q))") == [[1]]
    assert _run(e, "MATCH p = (:SCX)-[:SCR]->(:SCY)-[:SCS]->(:SCY) WITH p UNWIND relationships(p) AS r "
                   "RETURN r ORDER BY r") == [["SCR"], ["SCS"]]
    # and through a second WITH
    assert _run(e, "MATCH p = (a:SCX)-[:SCR]->(:SCY)-[:SCS]->(:SCY) WITH p, a WITH p AS w WHERE length(w) = 2 "
                   "RETURN relationships(w), length(w)") == [[["SCR", "SCS"], 2]]
