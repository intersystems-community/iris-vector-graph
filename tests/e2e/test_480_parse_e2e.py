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
    _run(e, "CREATE (:PF {k: 'a', name: 'x'}), (:PF {k: 'b', name: 'y'})")
    _run(e, "MATCH (n:PF {k: 'a'}) SET n.end = 5, n.order = 'o', n.limit = 1.5, n.match = true")
    assert _typed(_run(e, "MATCH (n:PF {k: 'a'}) RETURN n.end, n.order, n.limit, n.match")) == _typed(
        [[5, "o", 1.5, True]]
    )
    assert _run(e, "MATCH (n:PF) WHERE n.end = 5 RETURN n.k") == [["a"]]
    assert _run(e, "MATCH (n:PF) RETURN n.k, n.end ORDER BY n.k") == [["a", 5], ["b", None]]
    _run(e, "MATCH (n:PF {k: 'a'}) SET n.end = n.end + 1")
    assert _run(e, "MATCH (n:PF {k: 'a'}) RETURN n.end") == [[6]]
    _run(e, "MATCH (n:PF {k: 'a'}) REMOVE n.end")
    assert _run(e, "MATCH (n:PF {k: 'a'}) RETURN n.end, n.order") == [[None, "o"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_reserved_word_key_of_a_relationship_a_map_and_a_projection(engs, route):
    e = engs[route]
    _run(e, "CREATE (:PF {k: 'a', `in`: 3})-[:PFR {`is`: 7}]->(:PF {k: 'b'})")
    assert _run(e, "MATCH (:PF {k: 'a'})-[r:PFR]->() RETURN r.is") == [[7]]
    assert _run(e, "MATCH (n:PF {k: 'a'}) RETURN n.in") == [[3]]
    assert _run(e, "RETURN {end: 1, a: 2}.end") == [[1]]
    assert _run(e, "MATCH (n:PF {k: 'a'}) RETURN n {.in, .k}") == [[{"in": 3, "k": "a"}]]


# --- map-projection ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_map_projection_reads_selectors_values_and_variables(engs, route):
    e = engs[route]
    _run(e, "CREATE (:PF {k: 'a', name: 'x', n: 3}), (:PF {k: 'b'})")
    assert _run(e, "MATCH (n:PF {k: 'a'}) RETURN n {.name, .n}") == [[{"name": "x", "n": 3}]]
    assert _run(e, "MATCH (n:PF {k: 'a'}) RETURN n {.name, extra: 1 + 1, s: 'v', flag: true}") == [
        [{"name": "x", "extra": 2, "s": "v", "flag": True}]
    ]
    assert _run(e, "MATCH (n:PF {k: 'a'}) WITH n, 7 AS seven RETURN n {.name, seven}") == [
        [{"name": "x", "seven": 7}]
    ]
    assert _run(e, "MATCH (n:PF {k: 'a'}) RETURN n {.name, k: n.n * 2}") == [[{"name": "x", "k": 6}]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_map_projection_of_every_property(engs, route):
    """`.*` is every property of the node; an entry after it adds a key or overrides one."""
    e = engs[route]
    _run(e, "CREATE (:PF {k: 'a', name: 'x', n: 3}), (:PF {k: 'b'})")
    assert _run(e, "MATCH (n:PF {k: 'a'}) RETURN n {.*}") == [[{"k": "a", "name": "x", "n": 3}]]
    assert _run(e, "MATCH (n:PF {k: 'a'}) RETURN n {.*, extra: 'e'}") == [
        [{"k": "a", "name": "x", "n": 3, "extra": "e"}]
    ]
    assert _run(e, "MATCH (n:PF {k: 'a'}) RETURN n {.*, n: 99}") == [[{"k": "a", "name": "x", "n": 99}]]
    # a node with one property: the star adds that one key and no stray comma, and the explicit key wins
    assert _run(e, "MATCH (n:PF {k: 'b'}) RETURN n {.*, k: 1}") == [[{"k": 1}]]
    assert _run(e, "MATCH (n:PF {k: 'a'}) WITH n {.*} AS m RETURN m.name") == [["x"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_map_projection_of_a_relationship(engs, route):
    e = engs[route]
    _run(e, "CREATE (:PF {k: 'a'})-[:PFR {w: 2, kind: 'k'}]->(:PF {k: 'b'})")
    assert _run(e, "MATCH ()-[r:PFR]->() RETURN r {.w, tag: 't'}") == [[{"w": 2, "tag": "t"}]]
    assert _run(e, "MATCH ()-[r:PFR]->() RETURN r {.*}") == [[{"w": 2, "kind": "k"}]]


# --- create-param-properties ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_create_takes_a_parameter_as_the_property_map(engs, route):
    e = engs[route]
    props = {"k": "a", "name": "x", "n": 3, "flag": True, "ratio": 2.5}
    _run(e, "CREATE (:PF $props)", {"props": props})
    assert _typed(_run(e, "MATCH (n:PF) RETURN n.k, n.name, n.n, n.flag, n.ratio")) == _typed(
        [["a", "x", 3, True, 2.5]]
    )


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_create_takes_a_parameter_map_on_each_node_and_on_the_relationship(engs, route):
    e = engs[route]
    _run(e, "CREATE (a:PF $pa)-[r:PFR $pr]->(b:PF $pb)", {"pa": {"k": "a"}, "pb": {"k": "b", "x": 9}, "pr": {"w": 4}})
    assert _run(e, "MATCH (a:PF)-[r:PFR]->(b:PF) RETURN a.k, r.w, b.k, b.x") == [["a", 4, "b", 9]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_parameter_map_per_row_after_unwind_creates_each_node_with_the_map(engs, route):
    e = engs[route]
    _run(e, "UNWIND [1, 2, 3] AS i CREATE (:PF $props)", {"props": {"k": "same", "n": 7}})
    assert _run(e, "MATCH (n:PF) RETURN count(n), collect(DISTINCT n.k), collect(DISTINCT n.n)") == [
        [3, ["same"], [7]]
    ]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_parameter_that_is_not_a_map_creates_nothing(engs, route):
    e = engs[route]
    for bad in (5, "text", [1, 2], None):
        with pytest.raises(Exception, match="props"):
            _run(e, "CREATE (:PF $props)", {"props": bad})
    with pytest.raises(Exception, match="props"):
        _run(e, "CREATE (:PF $props)")
    assert _run(e, "MATCH (n:PF) RETURN count(n)") == [[0]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_match_and_merge_with_a_parameter_map_are_refused(engs, route):
    e = engs[route]
    for q in ("MATCH (n:PF $props) RETURN n", "MERGE (n:PF $props) RETURN n"):
        with pytest.raises(Exception, match="InvalidParameterUse"):
            _run(e, q, {"props": {"k": "a"}})
    assert _run(e, "MATCH (n:PF) RETURN count(n)") == [[0]]


# --- with-star-and-items -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_with_star_carries_the_variables_and_adds_the_items(engs, route):
    e = engs[route]
    _run(e, "CREATE (:PF {k: 'a', v: 1})-[:PFR {w: 5}]->(:PF {k: 'b', v: 2})")
    rows = _run(e, "MATCH (a:PF)-[r:PFR]->(b:PF) WITH *, a.v + b.v AS total RETURN a.k, r.w, b.k, total")
    assert rows == [["a", 5, "b", 3]]
    rows = _run(e, "MATCH (n:PF) WITH *, n.v * 10 AS tenfold WHERE tenfold > 10 RETURN n.k, tenfold")
    assert rows == [["b", 20]]
    rows = _run(e, "MATCH (n:PF) WITH *, n.v AS v ORDER BY v DESC LIMIT 1 RETURN n.k, v")
    assert rows == [["b", 2]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_with_star_after_unwind_and_twice(engs, route):
    e = engs[route]
    _run(e, "CREATE (:PF {k: 'a', v: 1})")
    rows = _run(
        e, "MATCH (n:PF) UNWIND [10, 20] AS x WITH *, n.v + x AS y WITH *, y * 2 AS z RETURN n.k, x, y, z ORDER BY x"
    )
    assert rows == [["a", 10, 11, 22], ["a", 20, 21, 42]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_with_star_and_an_aggregate_groups_by_the_variables(engs, route):
    e = engs[route]
    _run(e, "CREATE (:PF {k: 'a'}), (:PF {k: 'b'})")
    rows = _run(e, "MATCH (n:PF) UNWIND [1, 2, 3] AS x WITH *, count(*) AS c RETURN n.k, x, c ORDER BY n.k, x")
    assert rows == [["a", 1, 1], ["a", 2, 1], ["a", 3, 1], ["b", 1, 1], ["b", 2, 1], ["b", 3, 1]]


# --- doubled-backtick-escape ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_doubled_backtick_is_one_backtick_in_a_label_a_key_and_a_type(engs, route):
    """`a``b` names the text a`b, written and read back, as a label, a property key and a relationship type."""
    e = engs[route]
    _run(e, "CREATE (:PF:`PFX``q` {k: 'a', `p``q`: 1})-[:`PFR``t` {`w``x`: 2}]->(:PF {k: 'b'})")
    assert _run(e, "MATCH (n:`PFX``q`) RETURN n.k, n.`p``q`") == [["a", 1]]
    assert _run(e, "MATCH (n:PF) WHERE n.k = 'a' RETURN labels(n)") == [[["PF", "PFX`q"]]] or _run(
        e, "MATCH (n:PF) WHERE n.k = 'a' RETURN labels(n)"
    ) == [[["PFX`q", "PF"]]]
    assert _run(e, "MATCH (:PF)-[r:`PFR``t`]->(m) RETURN type(r), r.`w``x`, m.k") == [["PFR`t", 2, "b"]]
    assert _run(e, "MATCH (n:PF) WHERE n.k = 'a' RETURN keys(n)")[0][0].count("p`q") == 1
    _run(e, "MATCH (n:`PFX``q`) REMOVE n:`PFX``q`")
    assert _run(e, "MATCH (n:`PFX``q`) RETURN count(n)") == [[0]]
    _run(e, "MATCH (n:PF) WHERE n.k = 'a' SET n:`PFX``q`")
    assert _run(e, "MATCH (n:`PFX``q`) RETURN count(n)") == [[1]]


# --- create-named-path ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_create_binds_a_path_that_the_query_returns(engs, route):
    """The created path holds the nodes and the relationship the CREATE made; they are in the graph afterwards."""
    e = engs[route]
    rows = _run(e, "CREATE p = (a:PF {k: 'a'})-[r:PFR {w: 3}]->(b:PF {k: 'b'}) RETURN length(p), a.k, r.w, b.k")
    assert rows == [[1, "a", 3, "b"]]
    assert _run(e, "MATCH (a:PF)-[r:PFR]->(b:PF) RETURN a.k, r.w, b.k") == [["a", 3, "b"]]
    names = _run(e, "MATCH (a:PF {k: 'a'}) CREATE p = (a)-[:PFR]->(c:PF {k: 'c'}) RETURN [n IN nodes(p) | n.k]")
    assert names == [[["a", "c"]]]
    assert _run(e, "MATCH (n:PF) RETURN count(n)") == [[3]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_created_path_goes_through_with(engs, route):
    e = engs[route]
    rows = _run(e, "CREATE p = (:PF {k: 'a'})-[:PFR]->(:PF {k: 'b'})-[:PFR]->(:PF {k: 'c'}) WITH p RETURN length(p)")
    assert rows == [[2]]


# --- skip-limit-expression and skip-limit-function -----------------------------------------------------------------


def _seed_five(e):
    _run(e, "UNWIND range(1, 5) AS i CREATE (:PF {k: i})")


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize(
    "page, expected",
    [
        ("SKIP 1 + 1 LIMIT 2 * 1", [3, 4]),
        ("SKIP 10 / 5 LIMIT 7 % 4", [3, 4, 5]),
        ("SKIP -0 LIMIT (2)", [1, 2]),
        ("SKIP 0x1 LIMIT 0x2", [2, 3]),
        ("SKIP toInteger(1.9) LIMIT abs(-2)", [2, 3]),
        ("SKIP head([1, 2]) LIMIT last([1, 2])", [2, 3]),
        ("SKIP range(1, 3)[0] LIMIT size(range(0, 9, 3))", [2, 3, 4, 5]),
    ],
)
def test_skip_and_limit_take_a_constant_expression(engs, route, page, expected):
    """The page holds the rows the constant says, in key order."""
    e = engs[route]
    _seed_five(e)
    assert _run(e, f"MATCH (n:PF) RETURN n.k AS k ORDER BY k {page}") == [[v] for v in expected]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_skip_and_limit_take_parameters_in_an_expression(engs, route):
    e = engs[route]
    _seed_five(e)
    rows = _run(e, "MATCH (n:PF) RETURN n.k AS k ORDER BY k SKIP $a + 1 LIMIT $b * 2", {"a": 1, "b": 1})
    assert rows == [[3], [4]]
    rows = _run(e, "MATCH (n:PF) RETURN n.k AS k ORDER BY k SKIP coalesce($x, 3)", {"x": None})
    assert rows == [[4], [5]]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("page", ["LIMIT n.k", "SKIP count(*)", "LIMIT 1 + 'a'", "LIMIT -1", "SKIP 1.5"])
def test_a_page_that_is_not_a_constant_whole_number_is_refused(engs, route, page):
    e = engs[route]
    _seed_five(e)
    with pytest.raises(Exception):
        _run(e, f"MATCH (n:PF) RETURN n.k AS k ORDER BY k {page}")


# --- unary-plus ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unary_plus_is_the_number(engs, route):
    e = engs[route]
    _run(e, "CREATE (:PF {k: 'a', v: 4, f: 1.5}), (:PF {k: 'b'})")
    assert _typed(_run(e, "RETURN +1, +1.5, 1 - +2, +-3")) == [[(1, "int"), (1.5, "float"), (-1, "int"), (-3, "int")]]
    assert _run(e, "MATCH (n:PF) WHERE n.v IS NOT NULL RETURN +n.v, +n.f, +n.v + 1") == [[4, 1.5, 5]]
    assert _run(e, "MATCH (n:PF {k: 'b'}) RETURN +n.v") == [[None]]
    assert _run(e, "MATCH (n:PF) WHERE +n.v > 3 RETURN n.k") == [["a"]]
    assert _run(e, "RETURN +$x", {"x": 7}) == [[7]]
    _run(e, "MATCH (n:PF {k: 'b'}) SET n.v = +9")
    assert _run(e, "MATCH (n:PF {k: 'b'}) RETURN n.v") == [[9]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unary_plus_on_a_string_is_an_error_as_unary_minus_is(engs, route):
    e = engs[route]
    _run(e, "CREATE (:PF {k: 'a', s: 'text'})")
    with pytest.raises(Exception):
        _run(e, "MATCH (n:PF) RETURN -n.s")
    with pytest.raises(Exception):
        _run(e, "MATCH (n:PF) RETURN +n.s")


# --- list-literal-starting-with-parenthesis ------------------------------------------------------------------------


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_list_may_start_with_a_parenthesis(engs, route):
    e = engs[route]
    _run(e, "CREATE (:PF {k: 'a', v: 4})-[:PFR]->(:PF {k: 'b', v: 5})")
    assert _typed(_run(e, "RETURN [(1), 2], [(1 + 2) * 3]")) == [[[(1, "int"), (2, "int")], [(9, "int")]]]
    assert _run(e, "MATCH (n:PF {k: 'a'}) RETURN [(n).v, 2]") == [[[4, 2]]]
    assert _run(e, "MATCH (n:PF) WITH n.v AS v ORDER BY v RETURN [(v), v]") == [[[4, 4]], [[5, 5]]]
    assert _run(e, "MATCH (n:PF) WHERE n.v IN [(4), 9] RETURN n.k") == [["a"]]
    assert _run(e, "UNWIND [(1), 2] AS x RETURN x ORDER BY x") == [[1], [2]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_pattern_comprehension_still_reads_the_graph(engs, route):
    e = engs[route]
    _run(e, "CREATE (:PF {k: 'a', v: 4})-[:PFR]->(:PF {k: 'b', v: 5})")
    assert _run(e, "MATCH (a:PF {k: 'a'}) RETURN [(a)-[:PFR]->(b) | b.v]") == [[[5]]]


# --- exists-subquery-several-patterns and not-exists-subquery-with-return -------------------------------------------


def _seed_exists(e):
    """a: one out-edge to b and one in-edge from c. b: one in-edge. c: one out-edge. d: a self-loop only. f: none."""
    _run(
        e,
        "CREATE (a:PF {k: 'a', v: 1}), (b:PF {k: 'b', v: 2}), (c:PF {k: 'c', v: 3}), (d:PF {k: 'd', v: 4}), "
        "(:PF {k: 'f', v: 5}), (a)-[:PFR]->(b), (c)-[:PFR]->(a), (d)-[:PFR]->(d)",
    )


def _ks(e, query):
    return sorted(r[0] for r in _run(e, query))


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_not_exists_with_a_return_keeps_the_nodes_without_a_match(engs, route):
    e = engs[route]
    _seed_exists(e)
    assert _ks(e, "MATCH (n:PF) WHERE NOT EXISTS { MATCH (n)-[:PFR]->(k) RETURN k } RETURN n.k") == ["b", "f"]
    assert _ks(e, "MATCH (n:PF) WHERE EXISTS { MATCH (n)-[:PFR]->(k) RETURN k } RETURN n.k") == ["a", "c", "d"]
    # a -> b (v 2) and d -> d (v 4) have a target above 1; c -> a (v 1) does not
    assert _ks(e, "MATCH (n:PF) WHERE NOT EXISTS { MATCH (n)-[:PFR]->(k) WHERE k.v > 1 RETURN true } RETURN n.k") == [
        "b",
        "c",
        "f",
    ]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_several_patterns_in_an_exists_need_every_pattern(engs, route):
    e = engs[route]
    _seed_exists(e)
    # a has an out-edge and an in-edge, on two different edges; d has one self-loop, one edge, so not both
    assert _ks(e, "MATCH (n:PF) WHERE EXISTS { (n)-->(), (n)<--() } RETURN n.k") == ["a"]
    assert _ks(e, "MATCH (n:PF) WHERE NOT EXISTS { (n)-->(), (n)<--() } RETURN n.k") == ["b", "c", "d", "f"]
    assert _ks(e, "MATCH (n:PF) WHERE EXISTS { MATCH (n)-[:PFR]->(x), (n)<-[:PFR]-(y) WHERE x.v < y.v } RETURN n.k") == [
        "a"
    ]
    assert _ks(e, "MATCH (n:PF) WHERE EXISTS { MATCH (n)-[:PFR]->(x), (n)<-[:PFR]-(y) WHERE x.v > y.v } RETURN n.k") == []


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_several_patterns_join_on_a_shared_variable(engs, route):
    e = engs[route]
    _seed_exists(e)
    # c -> a -> b is two different edges; d's self-loop is one edge and cannot be both hops
    assert _ks(e, "MATCH (n:PF) WHERE EXISTS { (n)-->(m), (m)-->(o) } RETURN n.k") == ["c"]


# --- call-yield-then-clause ----------------------------------------------------------------------------------------

CALL_A = "CALL ivg.neighbors($src, null, 'out') YIELD neighbor"


def _seed_call(e):
    """a -> b, a -> c, b -> c; the neighbours of a are b and c, the neighbours of b are c."""
    for k in "abc":
        assert e.create_node(f"pf480_{k}", labels=["PF"], properties={"k": k})
    assert e.create_edge("pf480_a", "PFR", "pf480_b")
    assert e.create_edge("pf480_a", "PFR", "pf480_c")
    assert e.create_edge("pf480_b", "PFR", "pf480_c")


SRC = {"src": ["pf480_a"]}


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_set_after_call_yield_writes_the_yielded_nodes(engs, route):
    e = engs[route]
    _seed_call(e)
    _run(e, f"{CALL_A} SET neighbor.seen = 1", SRC)
    assert _run(e, "MATCH (n:PF) WHERE n.seen = 1 RETURN n.k ORDER BY n.k") == [["b"], ["c"]]
    _run(e, f"{CALL_A} REMOVE neighbor.seen", SRC)
    assert _run(e, "MATCH (n:PF) WHERE n.seen IS NOT NULL RETURN count(n)") == [[0]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_create_and_merge_after_call_yield_use_the_yielded_names(engs, route):
    e = engs[route]
    _seed_call(e)
    _run(e, f"{CALL_A} CREATE (:PFX {{k: neighbor}})", SRC)
    assert _run(e, "MATCH (x:PFX) RETURN x.k ORDER BY x.k") == [["pf480_b"], ["pf480_c"]]
    _run(e, f"{CALL_A} MERGE (:PFX {{k: neighbor}})", SRC)
    assert _run(e, "MATCH (x:PFX) RETURN count(x)") == [[2]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_delete_after_call_yield_deletes_the_yielded_nodes(engs, route):
    e = engs[route]
    _seed_call(e)
    _run(e, f"{CALL_A} DETACH DELETE neighbor", SRC)
    assert _run(e, "MATCH (n:PF) RETURN n.k") == [["a"]]
    assert _run(e, "MATCH (:PF)-[r:PFR]->() RETURN count(r)") == [[0]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_and_union_after_call_yield(engs, route):
    e = engs[route]
    _seed_call(e)
    # a RETURN of the yielded node itself is its id, labels and properties (three columns); its id is read by name
    rows = _run(e, f"{CALL_A} UNWIND [1, 2] AS x RETURN neighbor.id AS v, x ORDER BY v, x", SRC)
    assert rows == [["pf480_b", 1], ["pf480_b", 2], ["pf480_c", 1], ["pf480_c", 2]]
    node_rows = _run(e, f"{CALL_A} UNWIND [1] AS x RETURN neighbor, x ORDER BY x", SRC)
    assert [(r[0], r[1], r[-1]) for r in node_rows] == [("pf480_b", '["PF"]', 1), ("pf480_c", '["PF"]', 1)]
    both = (
        f"{CALL_A} RETURN neighbor AS v UNION ALL "
        "CALL ivg.neighbors($other, null, 'out') YIELD neighbor RETURN neighbor AS v"
    )
    assert sorted(r[0] for r in _run(e, both, {**SRC, "other": ["pf480_b"]})) == ["pf480_b", "pf480_c", "pf480_c"]
    dedup = both.replace("UNION ALL", "UNION")
    assert sorted(r[0] for r in _run(e, dedup, {**SRC, "other": ["pf480_b"]})) == ["pf480_b", "pf480_c"]


# --- combining-character-in-name and non-ascii-comprehension-variable ------------------------------------------------

X_ACUTE = "x́"  # x and a combining acute accent: no single character holds both


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_label_and_a_key_with_a_combining_mark_are_stored_and_read_back(engs, route):
    e = engs[route]
    _run(e, f"CREATE (:PF:{X_ACUTE} {{k: 'a', {X_ACUTE}: 7}}), (:PF {{k: 'b'}})")
    assert _run(e, f"MATCH (n:{X_ACUTE}) RETURN n.k, n.{X_ACUTE}") == [["a", 7]]
    assert _run(e, f"MATCH (n:PF) WHERE n:{X_ACUTE} RETURN n.k") == [["a"]]
    # the plain letter is a different label and a different key
    assert _run(e, "MATCH (n:x) RETURN count(n)") == [[0]]
    assert _run(e, "MATCH (n:PF) WHERE n.x IS NOT NULL RETURN count(n)") == [[0]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_non_ascii_comprehension_quantifier_and_reduce_variable(engs, route):
    e = engs[route]
    _run(e, "CREATE (:PF {k: 'a', xs: [1, 2, 3]}), (:PF {k: 'b', xs: [-1, 2]})")
    q = "MATCH (n:PF) RETURN n.k, %s ORDER BY n.k"
    assert _run(e, q % "[名前 IN n.xs WHERE 名前 > 1 | 名前 * 10]") == [["a", [20, 30]], ["b", [20]]]
    assert _run(e, q % "ALL(名前 IN n.xs WHERE 名前 > 0)") == [["a", True], ["b", False]]
    assert _run(e, q % "ANY(名前 IN n.xs WHERE 名前 < 0)") == [["a", False], ["b", True]]
    assert _run(e, q % "reduce(s = 0, 名前 IN n.xs | s + 名前)") == [["a", 6], ["b", 1]]
