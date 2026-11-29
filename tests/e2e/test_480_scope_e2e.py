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


# --- 4. a list that holds a property reference is computed per row ----------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_set_a_list_that_holds_a_property_reference(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {k: 1, y: 7, z: 'q'}), (:SC {k: 2, y: 9, z: 'r'})")
    _run(e, "MATCH (n:SC) SET n.x = [n.y]")
    assert _run(e, "MATCH (n:SC) RETURN n.k, n.x ORDER BY n.k") == [[1, [7]], [2, [9]]]
    _run(e, "MATCH (n:SC) SET n.x = [n.y + 1, n.z, 5]")
    assert _run(e, "MATCH (n:SC) RETURN n.k, n.x ORDER BY n.k") == [[1, [8, "q", 5]], [2, [10, "r", 5]]]
    _run(e, "MATCH (n:SC) SET n += {w: [n.k, n.y]}")
    assert _run(e, "MATCH (n:SC) RETURN n.k, n.w ORDER BY n.k") == [[1, [1, 7]], [2, [2, 9]]]


# --- 5. a parameter inside a SET expression ---------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_set_a_value_that_holds_a_parameter(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {k: 1, a: 10, s: 'x'}), (:SC {k: 2, s: 'y'})")
    # the parameter wins where it is not null, and keeps its type
    _run(e, "MATCH (n:SC) SET n.a = coalesce($v, n.a)", {"v": 5})
    assert ns463.typed(_run(e, "MATCH (n:SC) RETURN n.k, n.a ORDER BY n.k")) == ns463.typed([[1, 5], [2, 5]])
    # a null parameter leaves the stored value; a missing one is null
    _run(e, "MATCH (n:SC) SET n.a = n.a + 1, n.f = 1.5")
    _run(e, "MATCH (n:SC) SET n.a = coalesce($v, n.a), n.f = coalesce($w, n.f)", {"v": None, "w": 2.5})
    assert ns463.typed(_run(e, "MATCH (n:SC) RETURN n.k, n.a, n.f ORDER BY n.k")) == ns463.typed(
        [[1, 6, 2.5], [2, 6, 2.5]])
    _run(e, "MATCH (n:SC) WHERE n.k = $id SET n.s = toUpper($t) + n.s, n.b = coalesce($flag, n.b), n.l = coalesce($l, n.l)",
         {"id": 2, "t": "ab", "flag": True, "l": [1, 2]})
    assert ns463.typed(_run(e, "MATCH (n:SC) RETURN n.k, n.s, n.b, n.l ORDER BY n.k")) == ns463.typed(
        [[1, "x", None, None], [2, "ABy", True, [1, 2]]])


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


# --- 6. a relationship property computed from the row ------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_relationship_property_computed_from_the_matched_nodes(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {id: 'a', k: 4, name: 'ann'}), (:SC {id: 'b', k: 6, name: 'bob'})")
    ab = "MATCH (a:SC {id: 'a'}), (b:SC {id: 'b'}) "
    _run(e, ab + "CREATE (a)-[:SCT {w: a.k + b.k, who: toUpper(a.name), n: 3, l: [a.k, 1], c: 1 + 2}]->(b)")
    rows = _run(e, "MATCH (:SC)-[r:SCT]->() RETURN properties(r)")
    assert rows == [[{"w": 10, "who": "ANN", "n": 3, "l": [4, 1], "c": 3}]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_computed_relationship_property_with_datetime(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {id: 'a', k: 4}), (:SC {id: 'b', k: 6})")
    _run(e, "MATCH (a:SC {id: 'a'}), (b:SC {id: 'b'}) CREATE (a)-[:SCN {at: datetime(), w: b.k - a.k}]->(b)")
    # the qualifiers hold valid JSON: the timestamp is a string leaf, read back as one
    rows = _run(e, "MATCH (:SC)-[r:SCN]->() RETURN r.w, r.at IS NOT NULL, size(toString(r.at)) > 10")
    assert rows == [[2, True, True]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_merge_with_a_computed_relationship_property_is_idempotent(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {id: 'a', k: 4}), (:SC {id: 'b', k: 6})")
    merge = "MATCH (a:SC {id: 'a'}), (b:SC {id: 'b'}) MERGE (a)-[r:SCM {w: a.k + b.k}]->(b)"
    _run(e, merge)
    _run(e, merge)
    assert _run(e, "MATCH (:SC {id: 'a'})-[r:SCM]->() RETURN count(r), r.w") == [[1, 10]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_computed_relationship_property_after_unwind_and_after_a_set(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {id: 'a', k: 4}), (:SC {id: 'b', k: 6}), (:SC {id: 'c', k: 7})")
    ab = "MATCH (a:SC {id: 'a'}), (b:SC {id: 'b'}) "
    # one edge per (source, type, target): two targets, two edges, each with its own row's value
    _run(e, "UNWIND [1, 2] AS x MATCH (a:SC {id: 'a'}), (b:SC) WHERE b.k = 5 + x CREATE (a)-[:SCU {w: x * a.k}]->(b)")
    assert _run(e, "MATCH (:SC)-[r:SCU]->(b) RETURN b.id, r.w ORDER BY b.id") == [["b", 4], ["c", 8]]
    _run(e, ab + "SET a.z = 1 WITH a, b CREATE (a)-[:SCV {w: a.k + 1}]->(b)")
    assert _run(e, "MATCH (:SC)-[r:SCV]->() RETURN r.w") == [[5]]
    assert _run(e, "MATCH (a:SC {id: 'a'}) RETURN a.z") == [[1]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_computed_relationship_property_to_a_node_the_clause_creates(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {id: 'a', k: 4})")
    _run(e, "MATCH (n:SC {id: 'a'}) CREATE (n)-[:SCT {w: n.k}]->(:SCX {id: 'm'})")
    assert _run(e, "MATCH (:SC)-[r:SCT]->(m:SCX) RETURN r.w, m.id") == [[4, "m"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_property_read_from_a_node_the_same_clause_creates_is_refused_and_the_workaround_stores_it(engs, route):
    from iris_vector_graph.errors import GraphWriteError

    e = engs[route]
    with pytest.raises(GraphWriteError, match="computed from variables the same clause creates"):
        _run(e, "CREATE (x:SC {k: 1})-[:SCT {w: x.k}]->(y:SCX {id: 'y'})")
    assert _run(e, "MATCH (n:SC) RETURN count(n)") == [[0]]  # nothing written
    _run(e, "CREATE (x:SC {k: 1}), (y:SCX {id: 'y'}) WITH x, y CREATE (x)-[:SCT {w: x.k}]->(y)")
    assert _run(e, "MATCH (:SC)-[r:SCT]->(:SCX) RETURN r.w") == [[1]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_literal_endpoint_create_keeps_a_computed_property(engs, route):
    e = engs[route]
    # the writer for literal endpoints dropped a computed property silently
    _run(e, "CREATE (:SC {id: 'a'})-[:SCT {w: 1 + 2, at: datetime()}]->(:SCX {id: 'b'})")
    assert _run(e, "MATCH (:SC)-[r:SCT]->() RETURN r.w, r.at IS NOT NULL") == [[3, True]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_set_a_pattern_comprehension_over_an_unnamed_end_node(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {id: 'a'})-[:SCT {w: 3}]->(:SCX {id: 'x'}), (:SC {id: 'b'})")
    _run(e, "MATCH (n:SC {id: 'a'}) MATCH (c:SC {id: 'b'}) SET c.v = [(n)-[x:SCT]->() | x.w]")
    assert ns463.typed(_run(e, "MATCH (c:SC {id: 'b'}) RETURN c.v")) == ns463.typed([[[3]]])


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_set_a_value_read_from_a_map_parameter(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {id: 'a1', k: 1})")
    _run(e, "MATCH (c:SC) SET c.v = $map.a, c.w = $map.s", {"map": {"a": 5, "s": "x"}})
    assert _run(e, "MATCH (c:SC) RETURN c.v, c.w") == [[5, "x"]]


# --- 9. a comprehension's own variable shadows an outer name, and gives it back ------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_comprehension_variable_gives_the_outer_name_back(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {id: 'a', k: 5})")
    got = _run(e, "MATCH (n:SC) WITH n, 7 AS x RETURN [x IN [1, 2] | x + 1] AS l, x, n.k")
    assert ns463.typed(got) == ns463.typed([[[2, 3], 7, 5]])
    got = _run(e, "WITH 7 AS x RETURN [x IN [1, 2, 3] WHERE x > 1] AS l, any(x IN [1, 2] WHERE x > 1) AS a, "
                  "all(x IN [1, 2] WHERE x > 1) AS b, x")
    assert ns463.typed(got) == ns463.typed([[[2, 3], True, False, 7]])
    got = _run(e, "MATCH (n:SC) WITH n.k AS x RETURN [x IN [10, 20] | x * 2] AS l, x")
    assert ns463.typed(got) == ns463.typed([[[20, 40], 5]])


# --- 10 (v). a write to a name nothing bound is an error ---------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("write", ["SET other.k = 1", "SET other:SCY", "REMOVE other.k", "SET other += {k: 1}"])
def test_a_write_to_an_undefined_name_raises_and_writes_nothing(engs, route, write):
    e = engs[route]
    _run(e, "CREATE (:SC {id: 'm1', k: 0})")
    with pytest.raises(Exception, match="Undefined variable"):
        _run(e, f"MATCH (n:SC) {write}")
    assert _run(e, "MATCH (n:SC) RETURN n.k, labels(n)") == [[0, ["SC"]]]


# --- 8. a SET value computed from what a WITH carried ------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_set_a_value_computed_from_carried_names(engs, route):
    e = engs[route]
    _run(e, "CREATE (m:SC {id: 'm1', k: 3, name: 'ann'})-[:SCG {w: 7}]->(:SCX {id: 'g1'})")
    _run(e, "MATCH (m:SC) WITH m, 5 AS s SET m.v1 = s * 2, m.v2 = [s, s + 1], m.v3 = s + m.k")
    _run(e, "MATCH (m:SC) WITH m, m.name AS nm, m.k AS kk SET m.v4 = toUpper(nm) + '!', m.v5 = [kk, kk * 2, m.k]")
    _run(e, "MATCH (m:SC) WITH m, {a: 1, b: 2} AS mp SET m.v6 = mp.a + mp.b")
    _run(e, "MATCH p = (m:SC)-[:SCG]->(:SCX) WITH m, p SET m.v7 = size(relationships(p)), m.v8 = relationships(p), "
            "m.v9 = length(p)")
    got = _run(e, "MATCH (m:SC) RETURN m.v1, m.v2, m.v3, m.v4, m.v5, m.v6, m.v7, m.v8, m.v9")
    assert ns463.typed(got) == ns463.typed([[10, [5, 6], 8, "ANN!", [3, 6, 3], 3, 1, ["SCG"], 1]])


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_set_a_value_computed_from_a_name_a_leading_with_bound(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {id: 'm1', k: 3}), (:SC {id: 'm2', k: 4})")
    _run(e, "WITH 5 AS s, [1, 2] AS l MATCH (c:SC) SET c.v = s * 2, c.w = [s, c.k], c.x = s + size(l), c.y = l + [c.k]")
    got = _run(e, "MATCH (c:SC) RETURN c.id, c.v, c.w, c.x, c.y ORDER BY c.id")
    assert ns463.typed(got) == ns463.typed([["m1", 10, [5, 3], 7, [1, 2, 3]], ["m2", 10, [5, 4], 7, [1, 2, 4]]])


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_set_a_value_read_from_a_map_a_with_carried(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {id: 'm1', title: 'old'})")
    rows = {"rows": [{"id": "m1", "t": "T", "n": 4}]}
    # `row.t` was read as the stored property `t` of a node `row`: null, and the SET wrote nothing, with no error
    _run(e, "UNWIND $rows AS row MATCH (m:SC {id: row.id}) WITH m, row SET m.q = row.t, m.n = row.n + 1", rows)
    _run(e, "UNWIND $rows AS row MATCH (m:SC {id: row.id}) WITH m, row SET m += {a: row.t, b: [row.n, 1]}", rows)
    got = _run(e, "MATCH (m:SC) RETURN m.q, m.n, m.a, m.b")
    assert ns463.typed(got) == ns463.typed([["T", 5, "T", [4, 1]]])


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_set_a_boolean_a_with_carried(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {id: 'm1', k: 1})")
    _run(e, "MATCH (n:SC {id: 'm1'}) WITH n, true AS b, 1 = 2 AS c SET n.vb = b, n.vc = c")
    # the stage holds a boolean as 1 / 0: `SET n.p = b` stored the integer 1
    assert ns463.typed(_run(e, "MATCH (n:SC) RETURN n.vb, n.vc")) == ns463.typed([[True, False]])


# --- 7. a write after a WITH, behind a SET of the same rows -----------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_write_after_a_with_that_carries_a_scalar_behind_a_set_of_the_matched_key(engs, route):
    e = engs[route]
    _run(e, "CREATE (m:SC {id: 'm1', title: 'old'}), (m)-[:SCG]->(:SCX {id: 'g1'}), (m)-[:SCK]->(:SCX {id: 'g2'})")
    # the SET writes `title`, which the MATCH filters on, so the stage is read ahead of it; the WITH carries a scalar,
    # and the MATCH after it reads neither `title` nor a label the SET changed
    _run(e, "MATCH (m:SC {title: 'old'}) SET m.title = 'new' "
            "WITH m, 5 AS s OPTIONAL MATCH (m)-[old:SCG]->(:SCX) DELETE old")
    assert _run(e, "MATCH (m:SC {id: 'm1'}) RETURN m.title") == [["new"]]
    assert _run(e, "MATCH (:SC {id: 'm1'})-[r:SCG]->() RETURN count(r)") == [[0]]
    assert _run(e, "MATCH (:SC {id: 'm1'})-[r:SCK]->() RETURN count(r)") == [[1]]  # only the relationship asked for
    assert _run(e, "MATCH (g:SCX) RETURN count(g)") == [[2]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_write_after_a_with_that_carries_values_of_every_kind(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {id: 'm1', k: 1})")
    _run(e, "MATCH (n:SC {k: 1}) SET n.k = 2 "
            "WITH n, 5 AS i, 'x' AS s, [1, 2] AS l, true AS b, 1.5 AS f "
            "SET n.vi = i, n.vs = s, n.vl = l, n.vb = b, n.vf = f")
    assert ns463.typed(_run(e, "MATCH (n:SC {id: 'm1'}) RETURN n.k, n.vi, n.vs, n.vl, n.vb, n.vf")) == ns463.typed(
        [[2, 5, "x", [1, 2], True, 1.5]])


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_write_after_a_with_that_carries_a_relationship(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {id: 'm1'})-[:SCG {a: 0}]->(:SCX {id: 'g1'})")
    rows = _run(e, "MATCH (n:SC)-[r:SCG]->(m) WHERE n.id IS NOT NULL AND n:SC SET r.a = [1, 2] "
                   "WITH r AS w MERGE (q:SCY {id: 'q'}) ON MATCH SET q.m = 1 RETURN id(w)")
    assert len(rows) == 1 and rows[0][0] is not None
    assert _run(e, "MATCH (:SC)-[r:SCG]->() RETURN r.a") == [[[1, 2]]]
    assert _run(e, "MATCH (q:SCY) RETURN q.id") == [["q"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_write_after_a_with_that_reads_a_changed_label_is_refused_and_writes_nothing(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SC {id: 'm1'})")
    with pytest.raises(Exception, match="write after a WITH that reads a property or label"):
        _run(e, "MATCH (n:SC) SET n:SCX WITH n WHERE n:SCX CREATE (n)-[:SCT]->(:SCY {id: 'y'})")
    assert _run(e, "MATCH (n:SCX) RETURN count(n)") == [[0]]
    assert _run(e, "MATCH (n:SCY) RETURN count(n)") == [[0]]


# --- 10 (iii). a property map in an EXISTS pattern narrows the match --------------------------------------------------


def _ids(e, q, params=None):
    return [r[0] for r in _run(e, q, params)]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_exists_pattern_applies_its_node_and_relationship_maps(engs, route):
    e = engs[route]
    _run(e, "CREATE (a:SC {id: 'n1'}), (b:SC {id: 'n2'}), (a)-[:SCT {w: 1}]->(:SCY {k: 1}), "
            "(b)-[:SCT {w: 2}]->(:SCY {k: 2}), (b)-[:SCT {w: 3}]->(:SCY {k: 3})")
    pick = "MATCH (n:SC) WHERE {} RETURN n.id ORDER BY n.id"
    # a node map, unnamed and named, with and without a label
    assert _ids(e, pick.format("EXISTS { (n)-[:SCT]->(:SCY {k: 1}) }")) == ["n1"]
    assert _ids(e, pick.format("EXISTS { (n)-[:SCT]->(y {k: 1}) }")) == ["n1"]
    assert _ids(e, pick.format("EXISTS { (n)-[:SCT]->(y:SCY {k: 3}) }")) == ["n2"]
    assert _ids(e, pick.format("EXISTS { (n)-[:SCT]->(:SCY {k: 9}) }")) == []
    assert _ids(e, pick.format("NOT EXISTS { (n)-[:SCT]->(:SCY {k: 1}) }")) == ["n2"]
    assert _ids(e, pick.format("EXISTS { (n)-[:SCT]->(:SCY {k: $v}) }"), {"v": 2}) == ["n2"]
    # a map and a WHERE together
    assert _ids(e, pick.format("EXISTS { (n)-[:SCT]->(y:SCY {k: 3}) WHERE y.k > 2 }")) == ["n2"]
    assert _ids(e, pick.format("EXISTS { (n)-[:SCT]->(y:SCY {k: 1}) WHERE y.k > 2 }")) == []
    # a relationship's map, and the bound node's own map
    assert _ids(e, pick.format("EXISTS { (n)-[r:SCT {w: 1}]->(:SCY) }")) == ["n1"]
    assert _ids(e, pick.format("EXISTS { (n)-[:SCT {w: 3}]->() }")) == ["n2"]
    assert _ids(e, pick.format("EXISTS { (n)-[:SCT {zz: 1}]->(:SCY) }")) == []
    assert _ids(e, pick.format("EXISTS { (n {id: 'n2'})-[:SCT]->() }")) == ["n2"]
    # the same pattern as a value
    assert _run(e, "MATCH (n:SC) RETURN n.id, EXISTS { (n)-[:SCT]->(:SCY {k: 1}) } AS e ORDER BY n.id") == [
        ["n1", True], ["n2", False]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_skip_or_limit_in_an_exists_is_refused_or_changes_nothing(engs, route):
    e = engs[route]
    _run(e, "CREATE (a:SC {id: 'n1'}), (b:SC {id: 'n2'}), (a)-[:SCT]->(:SCY {k: 1}), (b)-[:SCT]->(:SCY {k: 2}), "
            "(b)-[:SCT]->(:SCY {k: 3})")
    for tail in ("SKIP 1", "LIMIT 0", "SKIP 0 + 1"):
        with pytest.raises(Exception, match="SKIP or LIMIT"):
            _run(e, f"MATCH (n:SC) WHERE EXISTS {{ MATCH (n)-->(m) RETURN m {tail} }} RETURN n.id")
    for tail in ("SKIP 0", "LIMIT 1", "ORDER BY m.k DESC SKIP 0 LIMIT 2"):
        assert _ids(e, f"MATCH (n:SC) WHERE EXISTS {{ MATCH (n)-->(m) RETURN m {tail} }} RETURN n.id ORDER BY n.id") == [
            "n1", "n2"]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_rand_in_a_skip_or_limit_is_drawn_for_each_run(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SCY {k: 1}), (:SCY {k: 2}), (:SCY {k: 3}), (:SCY {k: 4})")
    counts = {len(_run(e, "MATCH (n:SCY) RETURN n.k ORDER BY n.k LIMIT toInteger(rand() * 4)")) for _ in range(25)}
    assert len(counts) > 1 and counts <= {0, 1, 2, 3}, counts


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_exists_unnamed_labelled_node_keeps_its_label_beside_a_where(engs, route):
    e = engs[route]
    _run(e, "CREATE (a:SC {id: 'n1'}), (b:SC {id: 'n2'}), (a)-[:SCT]->(:SCY {k: 1}), (b)-[:SCT]->(:SCX {k: 1})")
    q = "MATCH (n:SC) WHERE EXISTS { (n)-[:SCT]->(:SCY) WHERE n:SC } RETURN n.id ORDER BY n.id"
    assert _ids(e, q) == ["n1"]
