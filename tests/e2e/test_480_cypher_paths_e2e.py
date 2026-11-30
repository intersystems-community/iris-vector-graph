"""4.8.0, live: OPTIONAL CALL, parenthesised quantified path patterns and names read from a row, run against a
database, on both Cypher routes. Each case reads back the rows or the stored data, never the SQL; the expected answers
are worked out by hand from the graph below.

Run it with

    IVG_NAMESPACE=IVG470CP IVG_PORT=31972 IVG_TEST_CONTAINER=ivg-iris-enterprise \\
        pytest tests/e2e/test_480_cypher_paths_e2e.py
"""

from __future__ import annotations

import pytest

from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

CLEAN = "MATCH (n) WHERE n:CPN OR n:CPM OR n:CPX DETACH DELETE n"
#: a1 -> b1, b2; a2 -> b3; a3 has no edge; b1 -> b3; b3 -> c1; b2 -> c1; c1 -> d1
GRAPH = (
    "CREATE (a1:CPN {id: 'a1', k: 1}), (a2:CPN {id: 'a2', k: 2}), (a3:CPN {id: 'a3', k: 3}), "
    "(b1:CPN {id: 'b1', k: 11}), (b2:CPN {id: 'b2', k: 12}), (b3:CPN {id: 'b3', k: 13}), "
    "(c1:CPN {id: 'c1', k: 21}), (d1:CPN {id: 'd1', k: 31}), "
    "(a1)-[:CPR]->(b1), (a1)-[:CPR]->(b2), (a2)-[:CPR]->(b3), (b1)-[:CPR]->(b3), (b3)-[:CPR]->(c1), "
    "(b2)-[:CPR]->(c1), (c1)-[:CPR]->(d1), "
    # u0 -R-> u1 -S-> u2 -R-> u3 -S-> u4 -R-> u5 -S-> u6, and u1 -S-> w2 (a dead end); u1, u3 and u5 are also :CPM
    "(u0:CPN {id: 'u0', k: 50}), (u1:CPN:CPM {id: 'u1', k: 51}), (u2:CPN {id: 'u2', k: 52}), "
    "(u3:CPN:CPM {id: 'u3', k: 53}), (u4:CPN {id: 'u4', k: 54}), (u5:CPN:CPM {id: 'u5', k: 55}), "
    "(u6:CPN {id: 'u6', k: 56}), (w2:CPN {id: 'w2', k: 60}), "
    "(u0)-[:CPR]->(u1), (u1)-[:CPS]->(u2), (u2)-[:CPR]->(u3), (u3)-[:CPS]->(u4), (u4)-[:CPR]->(u5), "
    "(u5)-[:CPS]->(u6), (u1)-[:CPS]->(w2)"
)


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


@pytest.fixture()
def graph(engs):
    _run(engs["sql"], GRAPH)
    return engs


def _run(eng, q, params=None):
    return eng.execute_cypher(q, dict(params or {}), raise_on_error=True).rows


# --- OPTIONAL CALL ------------------------------------------------------------------------------------------------------

A_ROWS = "MATCH (a:CPN) WHERE a.id IN ['a1', 'a2', 'a3'] "


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_call_subquery_keeps_the_row_it_gives_nothing_for(graph, route):
    e = graph[route]
    assert _run(e, A_ROWS + "OPTIONAL CALL { WITH a MATCH (a)-[:CPR]->(b) RETURN b.id AS bid } "
                           "RETURN a.id AS a, bid ORDER BY a, bid") == [
        ["a1", "b1"], ["a1", "b2"], ["a2", "b3"], ["a3", None]]
    # the plain CALL drops a3: the same query without OPTIONAL
    assert _run(e, A_ROWS + "CALL { WITH a MATCH (a)-[:CPR]->(b) RETURN b.id AS bid } "
                           "RETURN a.id AS a, bid ORDER BY a, bid") == [["a1", "b1"], ["a1", "b2"], ["a2", "b3"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_call_is_not_a_null_in_every_row(graph, route):
    """a2 has one child and a3 none: two rows either way, but only a3's is null."""
    e = graph[route]
    assert _run(e, "MATCH (a:CPN) WHERE a.id IN ['a2', 'a3'] "
                   "OPTIONAL CALL (a) { MATCH (a)-[:CPR]->(b) RETURN b.id AS bid } "
                   "RETURN a.id AS a, bid ORDER BY a") == [["a2", "b3"], ["a3", None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_call_returning_what_it_matched(graph, route):
    e = graph[route]
    assert _run(e, A_ROWS + "OPTIONAL CALL (a) { MATCH (a)-[:CPR]->(b) RETURN b } "
                           "RETURN a.id AS a, b.id AS bid ORDER BY a, bid") == [
        ["a1", "b1"], ["a1", "b2"], ["a2", "b3"], ["a3", None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_call_with_distinct_and_with_an_aggregate(graph, route):
    e = graph[route]
    # a1 -> b1, b2 -> both reach c1 or b3: DISTINCT of the grand-children's ids
    assert _run(e, A_ROWS + "OPTIONAL CALL { WITH a MATCH (a)-[:CPR]->()-[:CPR]->(g) RETURN DISTINCT g.id AS gid } "
                           "RETURN a.id AS a, gid ORDER BY a, gid") == [
        ["a1", "b3"], ["a1", "c1"], ["a2", "c1"], ["a3", None]]
    assert _run(e, A_ROWS + "OPTIONAL CALL { WITH a MATCH (a)-[:CPR]->(b) RETURN count(b) AS c } "
                           "RETURN a.id AS a, c ORDER BY a") == [["a1", 2], ["a2", 1], ["a3", 0]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_call_that_gives_two_rows_gives_two(graph, route):
    e = graph[route]
    assert _run(e, "MATCH (a:CPN) WHERE a.id IN ['a2', 'a3'] "
                   "OPTIONAL CALL { MATCH (x:CPN) WHERE x.id IN ['b1', 'b2'] RETURN x.id AS xid } "
                   "RETURN a.id AS a, xid ORDER BY a, xid") == [
        ["a2", "b1"], ["a2", "b2"], ["a3", "b1"], ["a3", "b2"]]
    # an uncorrelated subquery that returns nothing keeps both outer rows
    assert _run(e, "MATCH (a:CPN) WHERE a.id IN ['a2', 'a3'] "
                   "OPTIONAL CALL { MATCH (x:CPN {id: 'nobody'}) RETURN x.id AS xid } "
                   "RETURN a.id AS a, xid ORDER BY a") == [["a2", None], ["a3", None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_call_of_a_procedure_keeps_the_row_when_it_gives_nothing(graph, route):
    e = graph[route]
    q = "MATCH (a:CPN) WHERE a.id IN ['a2', 'a3'] OPTIONAL CALL ivg.neighbors('%s') YIELD neighbor " \
        "RETURN a.id AS a, neighbor.id AS n ORDER BY a, n"
    assert _run(e, q % "b1") == [["a2", "b3"], ["a3", "b3"]]
    assert _run(e, q % "a3") == [["a2", None], ["a3", None]]
    # the plain CALL has no row to keep
    assert _run(e, "MATCH (a:CPN) WHERE a.id IN ['a2', 'a3'] CALL ivg.neighbors('a3') YIELD neighbor "
                   "RETURN a.id AS a") == []


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_call_of_a_procedure_that_opens_the_query(graph, route):
    e = graph[route]
    assert _run(e, "OPTIONAL CALL ivg.neighbors('a1') YIELD neighbor RETURN neighbor.id AS n ORDER BY n") == [
        ["b1"], ["b2"]]
    assert _run(e, "OPTIONAL CALL ivg.neighbors('a3') YIELD neighbor RETURN neighbor.id AS n") == [[None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_call_can_be_followed_by_a_write(graph, route):
    e = graph[route]
    _run(e, A_ROWS + "OPTIONAL CALL { WITH a MATCH (a)-[:CPR]->(b) RETURN b.id AS bid } "
                     "SET a.kids = coalesce(bid, 'none')")
    got = dict(_run(e, A_ROWS + "RETURN a.id, a.kids"))
    assert got["a3"] == "none" and got["a2"] == "b3" and got["a1"] in ("b1", "b2")


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_where_inside_an_optional_call_filters_the_call_not_the_row(graph, route):
    """a1's children have k 11 and 12: none passes `> 12`, so a1 stays with a null, as a3 does."""
    e = graph[route]
    assert _run(e, A_ROWS + "OPTIONAL CALL { WITH a MATCH (a)-[:CPR]->(b) WHERE b.k > 12 RETURN b.id AS bid } "
                           "RETURN a.id AS a, bid ORDER BY a") == [["a1", None], ["a2", "b3"], ["a3", None]]
    assert _run(e, A_ROWS + "OPTIONAL CALL (a) { MATCH (a)-[:CPR]->(b) WHERE b.k > 12 RETURN b } "
                           "RETURN a.id AS a, b.id AS bid ORDER BY a") == [["a1", None], ["a2", "b3"], ["a3", None]]


# --- parenthesised quantified path patterns -----------------------------------------------------------------------------


def _sorted(rows):
    return sorted(rows, key=repr)


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_group_of_one_relationship_answers_what_the_quantified_relationship_does(graph, route):
    e = graph[route]
    for count, want in ((1, [["b1"], ["b2"]]), (2, [["b3"], ["c1"]]), (3, [["c1"], ["d1"]])):
        assert _run(e, f"MATCH (s:CPN {{id: 'a1'}}) ((x)-[:CPR]->(y)){{{count}}} (t) RETURN t.id AS t ORDER BY t") == want
        assert _run(e, f"MATCH (s:CPN {{id: 'a1'}})-[:CPR]->{{{count}}}(t) RETURN t.id AS t ORDER BY t") == want
    # {1,3}: lengths one to three, six rows; `+` has no bound, so d1 is reached again by a1-b1-b3-c1-d1 (length 4),
    # and `*` also reaches the start
    assert _run(e, "MATCH (s:CPN {id: 'a1'}) ((x)-[:CPR]->(y)){1,3} (t) RETURN t.id AS t ORDER BY t") == [
        ["b1"], ["b2"], ["b3"], ["c1"], ["c1"], ["d1"]]
    assert _run(e, "MATCH (s:CPN {id: 'a1'}) ((x)-[:CPR]->(y))+ (t) RETURN t.id AS t ORDER BY t") == [
        ["b1"], ["b2"], ["b3"], ["c1"], ["c1"], ["d1"], ["d1"]]
    assert _run(e, "MATCH (s:CPN {id: 'a2'}) ((x)-[:CPR]->(y))* (t) RETURN t.id AS t ORDER BY t") == [
        ["a2"], ["b3"], ["c1"], ["d1"]]
    assert _run(e, "MATCH (s:CPN {id: 'a2'}) ((x)-[:CPR]->(y))? (t) RETURN t.id AS t ORDER BY t") == [["a2"], ["b3"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_the_group_variables_of_one_relationship_are_lists_of_each_repetitions_nodes(graph, route):
    e = graph[route]
    rows = _run(e, "MATCH (s:CPN {id: 'a1'}) ((x)-[:CPR]->(y)){1,3} (t) "
                   "RETURN size(x) AS n, [v IN x | v.id] AS xs, [v IN y | v.id] AS ys, t.id AS t ORDER BY n, t")
    assert rows == [
        [1, ["a1"], ["b1"], "b1"],
        [1, ["a1"], ["b2"], "b2"],
        [2, ["a1", "b1"], ["b1", "b3"], "b3"],
        [2, ["a1", "b2"], ["b2", "c1"], "c1"],
        [3, ["a1", "b1", "b3"], ["b1", "b3", "c1"], "c1"],
        [3, ["a1", "b2", "c1"], ["b2", "c1", "d1"], "d1"],
    ]
    # a property of each element, and a repetition's relationship as a list of one per hop
    assert _run(e, "MATCH (s:CPN {id: 'a1'}) ((x)-[r:CPR]->(y)){2} (t) "
                   "RETURN [v IN x | v.k] AS ks, size(r) AS hops, t.id AS t ORDER BY t") == [
        [[1, 11], 2, "b3"], [[1, 12], 2, "c1"]]
    # zero repetitions: empty lists, and the start is the end
    assert _run(e, "MATCH (s:CPN {id: 'a2'}) ((x)-[:CPR]->(y)){0,1} (t) "
                   "RETURN size(x) AS n, t.id AS t ORDER BY n") == [[0, "a2"], [1, "b3"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_group_that_stands_alone_binds_both_ends_as_lists(graph, route):
    e = graph[route]
    rows = _run(e, "MATCH ((x)-[:CPR]->(y)){3} RETURN [v IN x | v.id] AS xs, [v IN y | v.id] AS ys")
    assert _sorted(rows) == _sorted([
        [["a1", "b1", "b3"], ["b1", "b3", "c1"]], [["a1", "b2", "c1"], ["b2", "c1", "d1"]],
        [["a2", "b3", "c1"], ["b3", "c1", "d1"]], [["b1", "b3", "c1"], ["b3", "c1", "d1"]]])


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_the_outer_where_reads_the_group_lists(graph, route):
    e = graph[route]
    assert _run(e, "MATCH (s:CPN {id: 'a1'}) ((x)-[:CPR]->(y)){1,3} (t) WHERE size(x) = 2 "
                   "RETURN t.id AS t ORDER BY t") == [["b3"], ["c1"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_group_of_several_relationships_is_the_union_of_its_counts(graph, route):
    e = graph[route]
    q = ("MATCH (s:CPN {id: 'u0'}) ((p)-[:CPR]->(m)-[:CPS]->(q)){%s} (t) "
         "RETURN [v IN p | v.id] AS ps, [v IN m | v.id] AS ms, [v IN q | v.id] AS qs, t.id AS t")
    # exactly two repetitions: one path, and the lists hold each repetition's node
    assert _run(e, q % "2") == [[["u0", "u2"], ["u1", "u3"], ["u2", "u4"], "u4"]]
    # exactly one: u1 has two S-neighbours, so two rows (a count of three would give one row, a different one)
    assert _sorted(_run(e, q % "1")) == _sorted([[["u0"], ["u1"], ["u2"], "u2"], [["u0"], ["u1"], ["w2"], "w2"]])
    # one to two: the union of both
    assert _sorted(_run(e, q % "1,2")) == _sorted([
        [["u0"], ["u1"], ["u2"], "u2"], [["u0"], ["u1"], ["w2"], "w2"],
        [["u0", "u2"], ["u1", "u3"], ["u2", "u4"], "u4"]])
    # zero to one: the start itself with empty lists, and the one-repetition rows
    assert _sorted(_run(e, q % "0,1")) == _sorted([
        [[], [], [], "u0"], [["u0"], ["u1"], ["u2"], "u2"], [["u0"], ["u1"], ["w2"], "w2"]])
    assert _run(e, "MATCH (s:CPN {id: 'u0'}) ((p)-[:CPR]->(m)-[:CPS]->(q)){1,3} (t) RETURN t.id AS t") != []
    assert sorted(r[0] for r in _run(e, "MATCH (s:CPN {id: 'u0'}) ((p)-[:CPR]->(m)-[:CPS]->(q)){1,3} (t) "
                                        "RETURN t.id AS t")) == ["u2", "u4", "u6", "w2"]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_where_inside_a_group_filters_every_repetition(graph, route):
    """x.k < 12 holds for a1 (1) and b1 (11) only: [a1, b1] reaches b3, [a1, b2] does not (b2 is 12). A filter on the
    last repetition alone, or on the first, answers differently."""
    e = graph[route]
    assert sorted(r[0] for r in _run(e, "MATCH (s:CPN {id: 'a1'}) ((x)-[:CPR]->(y) WHERE x.k < 12){1,3} (t) "
                                        "RETURN t.id AS t")) == ["b1", "b2", "b3"]
    assert _run(e, "MATCH (s:CPN {id: 'a1'}) ((x)-[:CPR]->(y) WHERE x.k > 5){1,3} (t) RETURN t.id AS t") == []


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_label_inside_a_group_constrains_every_repetition(graph, route):
    e = graph[route]
    # m is :CPM at u1, u3, u5 only
    assert _run(e, "MATCH (s:CPN {id: 'u0'}) ((p)-[:CPR]->(m:CPM)-[:CPS]->(q)){2} (t) RETURN t.id AS t") == [["u4"]]
    assert _run(e, "MATCH (s:CPN {id: 'u0'}) ((p)-[:CPR]->(m:CPM)-[:CPS]->(q:CPM)){1} (t) RETURN t.id AS t") == []
    assert _run(e, "MATCH (s:CPN {id: 'a1'}) ((x)-[:CPR]->(y:CPM)){1,2} (t) RETURN t.id AS t") == []


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_group_between_other_pattern_elements_and_with_a_path_variable(graph, route):
    e = graph[route]
    assert _run(e, "MATCH (a:CPN)-[:CPR]->(s:CPN {id: 'b1'}) ((x)-[:CPR]->(y)){2} (t)-[:CPR]->(c) "
                   "RETURN a.id AS a, t.id AS t, c.id AS c") == [["a1", "c1", "d1"]]
    assert _run(e, "MATCH p = (s:CPN {id: 'a1'}) ((x)-[:CPR]->(y)){2} (t) "
                   "RETURN length(p) AS l, t.id AS t ORDER BY t") == [[2, "b3"], [2, "c1"]]
    # a count over a group of one relationship (no UNION: any query shape)
    assert _run(e, "MATCH (s:CPN {id: 'a1'}) ((x)-[:CPR]->(y)){1,3} (t) RETURN count(*) AS c") == [[6]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_list_literal_of_nodes_reads_their_properties(graph, route):
    """Before 4.8.0 each element read null."""
    e = graph[route]
    assert _run(e, "MATCH (a:CPN {id: 'a1'})-[:CPR]->(b:CPN {id: 'b2'}) RETURN [n IN [a, b] | n.k] AS ks, "
                   "[n IN [a, b] | n.id] AS ids") == [[[1, 12], ["a1", "b2"]]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_union_answers_its_list_columns_as_lists(graph, route):
    e = graph[route]
    rows = _run(e, "MATCH (a:CPN {id: 'a1'})-[:CPR]->(b:CPN {id: 'b2'}) RETURN [n IN [a, b] | n.k] AS ks "
                   "UNION ALL MATCH (a:CPN {id: 'a2'})-[:CPR]->(b:CPN {id: 'b3'}) RETURN [n IN [a, b] | n.k] AS ks")
    assert _sorted(rows) == [[[1, 12]], [[2, 13]]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_the_group_variables_survive_a_with_that_carries_them(graph, route):
    e = graph[route]
    assert _run(e, "MATCH (s:CPN {id: 'a1'}) ((x)-[:CPR]->(y)){2} (t) WITH t, x "
                   "RETURN t.id AS t, [v IN x | v.id] AS xs ORDER BY t") == [["b3", ["a1", "b1"]], ["c1", ["a1", "b2"]]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_optional_group_keeps_the_row_with_no_match_and_its_variables_are_refused(graph, route):
    e = graph[route]
    # a2 reaches c1 in two hops, d1 reaches nothing: the row stays with a null
    assert _run(e, "MATCH (a:CPN) WHERE a.id IN ['a2', 'd1'] OPTIONAL MATCH (a) ((x)-[:CPR]->(y)){2} (t) "
                   "RETURN a.id AS a, t.id AS t ORDER BY a") == [["a2", "c1"], ["d1", None]]
    with pytest.raises(Exception, match="OPTIONAL MATCH"):
        _run(e, "MATCH (a:CPN {id: 'd1'}) OPTIONAL MATCH (a) ((x)-[:CPR]->(y)){2} (t) RETURN size(x) AS n")


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_group_in_one_branch_of_a_union(graph, route):
    e = graph[route]
    assert _sorted(_run(e, "MATCH (s:CPN {id: 'a2'}) ((x)-[:CPR]->(y)){2} (t) RETURN t.id AS t "
                           "UNION ALL MATCH (s:CPN {id: 'a1'}) ((x)-[:CPR]->(y)){1} (t) RETURN t.id AS t")) == [
        ["b1"], ["b2"], ["c1"]]
