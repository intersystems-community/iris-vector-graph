"""4.8.0, live: Cypher syntax that applications write and 4.7.2 refused, run against a database.

Each case reads back what the query answered or stored (rows, not SQL), on both Cypher routes. The forms: `||`, a
trailing `;`, a WHERE inside a pattern, label expressions, the type predicate, dynamic labels and property keys,
COUNT/COLLECT subqueries, `CALL (n) { ... }`, and quantified relationships.

Run it with

    IVG_NAMESPACE=IVG470SY IVG_PORT=31972 IVG_TEST_CONTAINER=ivg-iris-enterprise \\
        pytest tests/e2e/test_480_syntax_e2e.py
"""

from __future__ import annotations

import pytest

from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

CLEAN = "MATCH (n) WHERE n:SYN OR n:SYA OR n:SYB OR n:SYT OR n:SYC OR n:SYD DETACH DELETE n"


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


# --- `||` ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_concat_joins_strings_and_lists_and_reads_stored_values(engs, route):
    e = engs[route]
    assert _run(e, "RETURN 'a' || 'b' || 'c' AS s") == [["abc"]]
    assert _run(e, "RETURN [1, 2] || [3] AS s") == [[[1, 2, 3]]]
    _run(e, "CREATE (:SYN {name: 'x', tags: ['p']}), (:SYN {name: 'y', tags: ['q', 'r']})")
    assert _run(e, "MATCH (n:SYN) RETURN n.name || '!' AS s ORDER BY s") == [["x!"], ["y!"]]
    assert _run(e, "MATCH (n:SYN) WHERE n.name || '!' = 'y!' RETURN n.name") == [["y"]]
    assert _run(e, "MATCH (n:SYN {name: 'y'}) RETURN n.tags || ['z'] AS t") == [[["q", "r", "z"]]]
    assert _run(e, "MATCH (n:SYN {name: 'x'}) SET n.full = n.name || '-' || 'tail'") == []
    assert _run(e, "MATCH (n:SYN {name: 'x'}) RETURN n.full") == [["x-tail"]]


# --- a trailing semicolon -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_trailing_semicolon_ends_the_statement(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SYN {k: 1}), (:SYN {k: 2});")
    assert _run(e, "MATCH (n:SYN) RETURN n.k AS k ORDER BY k;") == [[1], [2]]
    assert _run(e, "MATCH (n:SYN) RETURN count(n) AS c ;  ") == [[2]]


# --- a WHERE inside a pattern -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_where_inside_a_pattern_filters_its_element(engs, route):
    e = engs[route]
    _run(e, "CREATE (a:SYA {k: 'a1'})-[:SYR {w: 1}]->(:SYB {k: 'b1', n: 5}), (a)-[:SYR {w: 9}]->(:SYB {k: 'b2', n: 50}), "
            "(:SYA {k: 'a2'})-[:SYR {w: 9}]->(:SYB {k: 'b3', n: 500})")
    assert _run(e, "MATCH (n:SYB WHERE n.n > 10) RETURN n.k ORDER BY n.k") == [["b2"], ["b3"]]
    assert _run(e, "MATCH (a:SYA)-[r:SYR WHERE r.w > 5]->(b:SYB) RETURN a.k, b.k ORDER BY b.k") == [
        ["a1", "b2"], ["a2", "b3"]]
    assert _run(e, "MATCH (a:SYA WHERE a.k = 'a1')-[:SYR]->(b:SYB WHERE b.n < 100) RETURN b.k ORDER BY b.k") == [
        ["b1"], ["b2"]]
    assert _run(e, "MATCH (n:SYB WHERE n.n > 10) WHERE n.k <> 'b3' RETURN n.k") == [["b2"]]
    assert _run(e, "MATCH (a:SYA) OPTIONAL MATCH (a)-[:SYR]->(b:SYB WHERE b.n > 100) RETURN a.k, b.k ORDER BY a.k") == [
        ["a1", None], ["a2", "b3"]]


# --- label expressions ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_label_expressions_select_by_the_labels_a_node_has(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SYA {k: 1, t: 'le'}), (:SYA:SYB {k: 2, t: 'le'}), (:SYB {k: 3, t: 'le'}), (:SYC {k: 4, t: 'le'})")

    def ks(q):
        return [r[0] for r in _run(e, q)]

    assert ks("MATCH (n:SYA&SYB {t: 'le'}) RETURN n.k ORDER BY n.k") == [2]
    assert ks("MATCH (n:SYA|SYB {t: 'le'}) RETURN n.k ORDER BY n.k") == [1, 2, 3]
    assert ks("MATCH (n:!SYA {t: 'le'}) RETURN n.k ORDER BY n.k") == [3, 4]
    assert ks("MATCH (n:SYA&!SYB {t: 'le'}) RETURN n.k ORDER BY n.k") == [1]
    assert ks("MATCH (n:(SYA|SYB)&!SYA {t: 'le'}) RETURN n.k ORDER BY n.k") == [3]
    assert ks("MATCH (n:!(SYA|SYB) {t: 'le'}) RETURN n.k ORDER BY n.k") == [4]
    assert ks("MATCH (n:% {t: 'le'}) RETURN n.k ORDER BY n.k") == [1, 2, 3, 4]
    assert ks("MATCH (n {t: 'le'}) WHERE n:SYA&SYB RETURN n.k") == [2]
    assert ks("MATCH (n {t: 'le'}) WHERE n:!SYA RETURN n.k ORDER BY n.k") == [3, 4]
    assert ks("MATCH (n {t: 'le'}) WHERE n:(SYB|SYC) RETURN n.k ORDER BY n.k") == [2, 3, 4]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_label_expressions_on_relationship_types(engs, route):
    e = engs[route]
    _run(e, "CREATE (a:SYA {k: 1})-[:SYR1]->(:SYB {k: 'x'}), (a)-[:SYR2]->(:SYB {k: 'y'}), (a)-[:SYR3]->(:SYB {k: 'z'})")

    def ks(q):
        return [r[0] for r in _run(e, q)]

    assert ks("MATCH (:SYA)-[:!SYR1]->(b:SYB) RETURN b.k ORDER BY b.k") == ["y", "z"]
    assert ks("MATCH (:SYA)-[:(SYR1|SYR3)]->(b:SYB) RETURN b.k ORDER BY b.k") == ["x", "z"]
    assert ks("MATCH (:SYA)-[:%]->(b:SYB) RETURN b.k ORDER BY b.k") == ["x", "y", "z"]
    assert ks("MATCH (:SYA)-[:SYR1&SYR2]->(b:SYB) RETURN b.k") == []
    assert ks("MATCH (:SYA)-[:!(SYR1|SYR2)]->(b:SYB) RETURN b.k") == ["z"]


# --- the type predicate --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_the_type_predicate_tells_stored_types_apart(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SYT {k: 'int', v: 7}), (:SYT {k: 'flt', v: 2.5}), (:SYT {k: 'str', v: 'seven'}), "
            "(:SYT {k: 'numstr', v: '7'}), (:SYT {k: 'bool', v: true}), (:SYT {k: 'list', v: [1, 2]}), (:SYT {k: 'none'})")

    def ks(q):
        return [r[0] for r in _run(e, q)]

    assert ks("MATCH (n:SYT) WHERE n.v IS :: INTEGER NOT NULL RETURN n.k ORDER BY n.k") == ["int"]
    assert ks("MATCH (n:SYT) WHERE n.v IS :: FLOAT NOT NULL RETURN n.k ORDER BY n.k") == ["flt"]
    assert ks("MATCH (n:SYT) WHERE n.v IS :: STRING NOT NULL RETURN n.k ORDER BY n.k") == ["numstr", "str"]
    assert ks("MATCH (n:SYT) WHERE n.v IS :: BOOLEAN NOT NULL RETURN n.k ORDER BY n.k") == ["bool"]
    assert ks("MATCH (n:SYT) WHERE n.v IS :: LIST NOT NULL RETURN n.k ORDER BY n.k") == ["list"]
    assert ks("MATCH (n:SYT) WHERE n.v IS :: NULL RETURN n.k ORDER BY n.k") == ["none"]
    assert ks("MATCH (n:SYT) WHERE n.v IS :: INTEGER NOT NULL | FLOAT NOT NULL RETURN n.k ORDER BY n.k") == ["flt", "int"]
    assert ks("MATCH (n:SYT) WHERE n.v IS NOT :: STRING RETURN n.k ORDER BY n.k") == ["bool", "flt", "int", "list"]
    assert ks("MATCH (n:SYT) WHERE n.v IS NOT :: STRING NOT NULL RETURN n.k ORDER BY n.k") == [
        "bool", "flt", "int", "list", "none"]
    assert ks("MATCH (n:SYT) WHERE n.v IS :: INTEGER RETURN n.k ORDER BY n.k") == ["int", "none"]  # null is of every nullable type
    assert _run(e, "MATCH (n:SYT {k: 'int'}) RETURN n.v IS :: INTEGER AS i, n.v IS :: STRING AS s") == [[True, False]]
    assert _run(e, "RETURN $p IS :: STRING AS s, 1 IS :: INTEGER AS i, [1, 'a'] IS :: LIST<INTEGER> AS l", {"p": "x"}) == [
        [True, True, False]]
    assert _run(e, "MATCH (n:SYT {k: 'int'}) RETURN n IS :: NODE AS a, n IS :: RELATIONSHIP AS b") == [[True, False]]


# --- dynamic labels and property keys ------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_dynamic_label_names_the_label_its_parameter_holds(engs, route):
    e = engs[route]
    _run(e, "CREATE (n:$($l) {k: 1, t: 'dl'})", {"l": "SYD"})
    _run(e, "CREATE (n:$($ls) {k: 2, t: 'dl'})", {"ls": ["SYD", "SYC"]})
    assert _run(e, "MATCH (n:$($l) {t: 'dl'}) RETURN n.k ORDER BY n.k", {"l": "SYD"}) == [[1], [2]]
    assert _run(e, "MATCH (n:$($l) {t: 'dl'}) RETURN n.k ORDER BY n.k", {"l": "SYC"}) == [[2]]
    assert _run(e, "MATCH (n:$all($ls) {t: 'dl'}) RETURN n.k ORDER BY n.k", {"ls": ["SYD", "SYC"]}) == [[2]]
    assert _run(e, "MATCH (n:$any($ls) {t: 'dl'}) RETURN n.k ORDER BY n.k", {"ls": ["SYC", "SYA"]}) == [[2]]
    assert _run(e, "MATCH (n:SYD {k: 1}) SET n:$($l)", {"l": "SYC"}) == []
    assert _run(e, "MATCH (n:SYC {t: 'dl'}) RETURN n.k ORDER BY n.k") == [[1], [2]]
    assert _run(e, "MATCH (n:SYD {k: 1}) REMOVE n:$($l)", {"l": "SYC"}) == []
    assert _run(e, "MATCH (n:SYC {t: 'dl'}) RETURN n.k ORDER BY n.k") == [[2]]
    assert _run(e, "MATCH (n:SYD {k: 1}) RETURN labels(n)") == [[["SYD"]]]
    # the other run's name is not left in the cached tree
    assert _run(e, "MATCH (n:$($l) {t: 'dl'}) RETURN count(n)", {"l": "SYA"}) == [[0]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_dynamic_relationship_type_names_the_type_its_parameter_holds(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SYA {k: 1})-[:$($t)]->(:SYB {k: 2})", {"t": "SYRX"})
    assert _run(e, "MATCH (:SYA)-[r:$($t)]->(b:SYB) RETURN type(r), b.k", {"t": "SYRX"}) == [["SYRX", 2]]
    assert _run(e, "MATCH (:SYA)-[r:$($t)]->(b:SYB) RETURN b.k", {"t": "SYRY"}) == []


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_dynamic_property_key_is_set_read_and_removed(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SYN {id: 'p', n: 0})")
    _run(e, "MATCH (n:SYN {id: 'p'}) SET n[$k] = $v", {"k": "color", "v": "red"})
    _run(e, "MATCH (n:SYN {id: 'p'}) SET n[$k] = $v, n[$j] = $w", {"k": "size", "v": 7, "j": "ratio", "w": 2.5})
    assert _run(e, "MATCH (n:SYN {id: 'p'}) RETURN n.color, n.size, n.ratio") == [["red", 7, 2.5]]
    assert _run(e, "MATCH (n:SYN {id: 'p'}) RETURN n[$k] AS v", {"k": "color"}) == [["red"]]
    assert _run(e, "MATCH (n:SYN {id: 'p'}) RETURN n[$k] AS v", {"k": "size"}) == [[7]]
    assert _run(e, "MATCH (n:SYN) WHERE n[$k] = $v RETURN n.id", {"k": "color", "v": "red"}) == [["p"]]
    assert _run(e, "MATCH (n:SYN) WHERE n[$k] = $v RETURN n.id", {"k": "color", "v": "blue"}) == []
    _run(e, "MATCH (n:SYN {id: 'p'}) REMOVE n[$k]", {"k": "color"})
    assert _run(e, "MATCH (n:SYN {id: 'p'}) RETURN n.color, n.size") == [[None, 7]]
    _run(e, "MATCH (a:SYN {id: 'p'}) CREATE (a)-[:SYRK {w: 1}]->(:SYN {id: 'q'})")
    _run(e, "MATCH (:SYN {id: 'p'})-[r:SYRK]->() SET r[$k] = $v", {"k": "w", "v": 9})
    assert _run(e, "MATCH (:SYN {id: 'p'})-[r:SYRK]->() RETURN r.w") == [[9]]


# --- COUNT { } and COLLECT { } -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_count_and_collect_subqueries_answer_per_row(engs, route):
    e = engs[route]
    _run(e, "CREATE (a:SYA {k: 'a1'})-[:SYR]->(:SYB {k: 'b1', n: 1}), (a)-[:SYR]->(:SYB {k: 'b2', n: 20}), "
            "(a)-[:SYR]->(:SYB {k: 'b3', n: 30}), (:SYA {k: 'a2'})-[:SYR]->(:SYB {k: 'b4', n: 40}), (:SYA {k: 'a3'})")
    assert _run(e, "MATCH (a:SYA) RETURN a.k, COUNT { (a)-[:SYR]->() } AS c ORDER BY a.k") == [
        ["a1", 3], ["a2", 1], ["a3", 0]]
    assert _run(e, "MATCH (a:SYA) WHERE COUNT { (a)-[:SYR]->() } > 1 RETURN a.k") == [["a1"]]
    assert _run(e, "MATCH (a:SYA) WHERE COUNT { MATCH (a)-[:SYR]->(b:SYB) WHERE b.n > 10 } = 2 RETURN a.k") == [["a1"]]
    assert _run(e, "MATCH (a:SYA) WHERE COUNT { (a)-[:SYR]->() } = 0 RETURN a.k") == [["a3"]]
    assert _run(e, "MATCH (b:SYB {k: 'b4'}) RETURN COUNT { (b)<-[:SYR]-() } AS c") == [[1]]
    assert _run(e, "MATCH (a:SYA {k: 'a1'}) RETURN COUNT { MATCH (a)-[:SYR]->(b) RETURN b } AS c") == [[3]]
    rows = _run(e, "MATCH (a:SYA {k: 'a1'}) RETURN COLLECT { MATCH (a)-[:SYR]->(b:SYB) WHERE b.n > 10 RETURN b.k } AS ks")
    assert len(rows) == 1 and sorted(rows[0][0]) == ["b2", "b3"]
    rows = _run(e, "MATCH (a:SYA {k: 'a3'}) RETURN COLLECT { MATCH (a)-[:SYR]->(b) RETURN b.k } AS ks")
    assert rows == [[[]]]
    # a plain count() over rows is the aggregate it always was
    assert _run(e, "MATCH (a:SYA) RETURN count(a) AS c") == [[3]]


# --- CALL (vars) { } and CALL (*) { } ------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_scoped_call_runs_its_body_once_per_outer_row(engs, route):
    e = engs[route]
    _run(e, "CREATE (a:SYA {k: 'a1'})-[:SYR]->(:SYB {k: 'b1', n: 5}), (a)-[:SYR]->(:SYB {k: 'b2', n: 50}), "
            "(:SYA {k: 'a2'})-[:SYR]->(:SYB {k: 'b3', n: 500}), (:SYA {k: 'a3'})")
    assert _run(e, "MATCH (a:SYA) CALL (a) { MATCH (a)-[:SYR]->(m) RETURN count(m) AS c } RETURN c, a.k ORDER BY a.k") == [
        [2, "a1"], [1, "a2"], [0, "a3"]]
    assert _run(e, "MATCH (a:SYA) CALL (a) { MATCH (a)-[:SYR]->(m) RETURN m } RETURN a.k, m.k ORDER BY m.k") == [
        ["a1", "b1"], ["a1", "b2"], ["a2", "b3"]]
    assert _run(e, "MATCH (a:SYA) CALL (*) { MATCH (a)-[:SYR]->(m) WHERE m.n > 10 RETURN m } RETURN a.k, m.k ORDER BY m.k") == [
        ["a1", "b2"], ["a2", "b3"]]
    assert _run(e, "MATCH (a:SYA {k: 'a1'}) CALL () { MATCH (m:SYB) RETURN count(m) AS c } RETURN a.k, c") == [["a1", 3]]
    assert _run(e, "MATCH (a:SYA) WITH a.k AS x CALL (x) { RETURN x + 'z' AS y } RETURN x, y ORDER BY x") == [
        ["a1", "a1z"], ["a2", "a2z"], ["a3", "a3z"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_scoped_call_without_a_return_writes_for_each_outer_row(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SYA {k: 'a1'}), (:SYA {k: 'a2'})")
    _run(e, "MATCH (a:SYA) CALL (a) { SET a.seen = true }")
    assert _run(e, "MATCH (a:SYA) RETURN a.k, a.seen ORDER BY a.k") == [["a1", True], ["a2", True]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_scoped_call_cannot_read_an_outer_variable_it_does_not_import(engs, route):
    e = engs[route]
    with pytest.raises(Exception, match="not imported by the CALL"):
        _run(e, "MATCH (a:SYA), (b:SYB) CALL (a) { RETURN b.k AS v } RETURN v")


@pytest.mark.xfail(strict=True, reason="a correlated CALL subquery's aggregate column is projected first, whatever "
                   "order the RETURN gives (the importing form `CALL { WITH a ... }` has the same defect)")
@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_scoped_call_aggregate_keeps_the_order_of_the_return(engs, route):
    e = engs[route]
    _run(e, "CREATE (a:SYA {k: 'a1'})-[:SYR]->(:SYB {k: 'b1'})")
    r = e.execute_cypher("MATCH (a:SYA) CALL (a) { MATCH (a)-[:SYR]->(m) RETURN count(m) AS c } RETURN a.k, c",
                         {}, raise_on_error=True)
    assert list(r.columns) == ["a.k", "c"] and r.rows == [["a1", 1]]


# --- quantified relationships --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_quantifier_on_a_relationship_walks_the_hops_it_names(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SYA {k: 'q1'})-[:SYR]->(:SYA {k: 'q2'})-[:SYR]->(:SYA {k: 'q3'})-[:SYR]->(:SYA {k: 'q4'})")

    def ks(q):
        return sorted(r[0] for r in _run(e, q))

    assert ks("MATCH (a:SYA {k: 'q1'})-[:SYR]->+(b) RETURN b.k") == ["q2", "q3", "q4"]
    assert ks("MATCH (a:SYA {k: 'q1'})-[:SYR]->*(b) RETURN b.k") == ["q1", "q2", "q3", "q4"]
    assert ks("MATCH (a:SYA {k: 'q1'})-[:SYR]->?(b) RETURN b.k") == ["q1", "q2"]
    assert ks("MATCH (a:SYA {k: 'q1'})-[:SYR]->{2}(b) RETURN b.k") == ["q3"]
    assert ks("MATCH (a:SYA {k: 'q1'})-[:SYR]->{2,3}(b) RETURN b.k") == ["q3", "q4"]
    assert ks("MATCH (a:SYA {k: 'q1'})-[:SYR]->{2,}(b) RETURN b.k") == ["q3", "q4"]
    assert ks("MATCH (a:SYA {k: 'q1'})-[:SYR]->{,2}(b) RETURN b.k") == ["q1", "q2", "q3"]
    assert ks("MATCH (a:SYA {k: 'q4'})<-[:SYR]-{1,2}(b) RETURN b.k") == ["q2", "q3"]
    assert ks("MATCH (a:SYA {k: 'q2'})-[:SYR]-{1,}(b) RETURN b.k") == ["q1", "q3", "q4"]
    assert ks("MATCH (a:SYA {k: 'q1'})-[:SYR]->{3,1}(b) RETURN b.k") == []
    assert ks("MATCH (a:SYA {k: 'q1'})-[:SYR]->+(b WHERE b.k > 'q2') RETURN b.k") == ["q3", "q4"]
    assert _run(e, "MATCH (a:SYA {k: 'q1'})-[r:SYR]->{2}(b) RETURN size(r), b.k") == [[2, "q3"]]


# --- exists(pattern), a FOREACH variable in a SET value, the refusals ------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_exists_of_a_pattern_keeps_the_nodes_that_have_the_edge(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SYA {k: 'e1'})-[:SYR]->(:SYB {k: 'e2'}), (:SYA {k: 'e3'})")
    assert _run(e, "MATCH (a:SYA) WHERE exists((a)-[:SYR]->()) RETURN a.k") == [["e1"]]
    assert _run(e, "MATCH (a:SYA) WHERE NOT exists((a)-[:SYR]->()) RETURN a.k") == [["e3"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_foreach_variable_is_each_element_in_a_set_value(engs, route):
    e = engs[route]
    _run(e, "CREATE (:SYA {k: 'f1'})")
    _run(e, "MATCH (n:SYA {k: 'f1'}) FOREACH (x IN [1, 2, 3] | SET n.v = x)")
    assert _run(e, "MATCH (n:SYA {k: 'f1'}) RETURN n.v") == [[3]]
    _run(e, "MATCH (n:SYA {k: 'f1'}) FOREACH (x IN [10, 20] | SET n.w = x + 1)")
    assert _run(e, "MATCH (n:SYA {k: 'f1'}) RETURN n.w") == [[21]]
    _run(e, "MATCH (n:SYA {k: 'f1'}) FOREACH (x IN ['p', 'q'] | SET n.s = x)")
    assert _run(e, "MATCH (n:SYA {k: 'f1'}) RETURN n.s") == [["q"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("q, message", [
    ("RETURN a.b.c(1) AS v", "UnsupportedFunction: a.b.c"),
    ("OPTIONAL CALL db.labels() YIELD label RETURN label", "UnsupportedFeature: OPTIONAL CALL of a procedure"),
])
def test_a_form_ivg_cannot_answer_is_refused_by_name(engs, route, q, message):
    with pytest.raises(Exception, match=message):
        engs[route].execute_cypher(q, {}, raise_on_error=True)
