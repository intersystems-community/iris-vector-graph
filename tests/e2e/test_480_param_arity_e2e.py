"""4.8.0, live: a Cypher `$parameter` is bound where the query uses it, once per place it appears.

On 4.7.2 (dffe4fe7) these queries either raised "Incorrect number of parameters" from the driver (the SQL held more
`?` than values, because a fragment the translator wrote twice bound its parameter once, or a parameter was kept apart
from the statement that used it), or answered from the wrong value (a parameter bound at the front of the list, so
`ORDER BY v + $y` sorted by `$x`), or stored nothing (`CREATE (a)-[:R {w: $w}]->(b)` dropped `$w`). The answers here
are openCypher's, and each test reads the graph back: the stored value, or the rows, are what is asserted.

NOT RUN when this was written: no container was up (the laptop was short of memory). Run it with

    IVG_NAMESPACE=IVG470TIME2 IVG_PORT=31972 IVG_TEST_CONTAINER=ivg-iris-enterprise \\
        pytest tests/e2e/test_480_param_arity_e2e.py
"""

from __future__ import annotations

import pytest

from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

LABELS = ("PA", "PB", "PK", "PU", "PM")
CLEAN = "MATCH (n) WHERE " + " OR ".join(f"n:{label}" for label in LABELS) + " DETACH DELETE n"


@pytest.fixture(scope="module")
def engines():
    conn = ns463.connect()
    engs = ns463.engines(conn)
    yield engs
    engs["sql"].execute_cypher(CLEAN, {}, raise_on_error=True)
    conn.close()


@pytest.fixture()
def engs(engines):
    q = engines["sql"]
    q.execute_cypher(CLEAN, {}, raise_on_error=True)
    q.execute_cypher(
        "CREATE (:PA {id: 'a1', value: 10}), (:PA {id: 'a2', value: 20}), (:PA {id: 'a3', value: 30}), "
        "(:PA:PB {id: 'ab'}), (:PB {id: 'b1'}), (:PK {id: 'k1', p: 'x'}), (:PK {id: 'k2', p: 'y'})",
        {},
        raise_on_error=True,
    )
    return engines


def _run(eng, q, params=None):
    return eng.execute_cypher(q, params or {}, raise_on_error=True).rows


def _read(engs, q, params=None):
    return _run(engs["sql"], q, params)


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_quantifier_over_a_list_that_holds_a_parameter(engs, route):
    """`any(k IN [n.id, $p] WHERE k = $q)` writes `$p` and `$q`, in that order, in the one predicate."""
    rows = _run(
        engs[route],
        "MATCH (n:PA) WHERE any(k IN [n.id, $p] WHERE k = $q) RETURN n.id AS id ORDER BY id",
        {"p": "zz", "q": "a2"},
    )
    assert rows == [["a2"]]
    # `$q` matches the list's second element: every node qualifies, so each of them is returned
    rows = _run(
        engs[route],
        "MATCH (n:PA) WHERE any(k IN [n.id, $p] WHERE k = $q) RETURN n.id AS id ORDER BY id",
        {"p": "same", "q": "same"},
    )
    assert rows == [["a1"], ["a2"], ["a3"], ["ab"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_all_none_single_over_a_parameter_list(engs, route):
    q = "MATCH (n:PA {id: 'a1'}) RETURN QUANT(k IN $xs WHERE k > $m) AS r"
    xs = [1, 5, 9]
    assert _run(engs[route], q.replace("QUANT", "all"), {"xs": xs, "m": 0}) == [[True]]
    assert _run(engs[route], q.replace("QUANT", "all"), {"xs": xs, "m": 4}) == [[False]]
    assert _run(engs[route], q.replace("QUANT", "none"), {"xs": xs, "m": 9}) == [[True]]
    assert _run(engs[route], q.replace("QUANT", "single"), {"xs": xs, "m": 4}) == [[False]]
    assert _run(engs[route], q.replace("QUANT", "single"), {"xs": xs, "m": 5}) == [[True]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_list_comprehension_with_a_parameter_in_its_predicate_and_projection(engs, route):
    """`[v IN [$id, $src] WHERE v IS NOT NULL | v]` keeps the non-null of the two, in order."""
    got = _run(
        engs[route],
        "MATCH (n:PA {id: 'a1'}) RETURN [v IN [$id, $src] WHERE v IS NOT NULL] AS vs",
        {"id": "i", "src": None},
    )
    assert got == [[["i"]]]
    got = _run(
        engs[route],
        "MATCH (n:PA {id: 'a1'}) RETURN [v IN [$id, $src] WHERE v IS NOT NULL] AS vs",
        {"id": "i", "src": "s"},
    )
    assert got == [[["i", "s"]]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_xor_of_two_label_tests(engs, route):
    """The nodes with exactly one of the two labels: the one with both, and the one with neither, are out."""
    got = _run(engs[route], "MATCH (n) WHERE (n:PA OR n:PB) AND (n:PA XOR n:PB) RETURN n.id AS id ORDER BY id")
    assert got == [["a1"], ["a2"], ["a3"], ["b1"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_xor_with_a_parameter_on_each_side(engs, route):
    got = _run(
        engs[route],
        "MATCH (n:PA) WHERE (n.id = $a) XOR (n.id = $b) RETURN n.id AS id ORDER BY id",
        {"a": "a1", "b": "a2"},
    )
    assert got == [["a1"], ["a2"]]
    got = _run(
        engs[route],
        "MATCH (n:PA) WHERE (n.id = $a) XOR (n.id = $b) RETURN n.id AS id ORDER BY id",
        {"a": "a1", "b": "a1"},
    )
    assert got == []


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_group_key_that_holds_a_parameter(engs, route):
    """`RETURN n.value + $x AS v, count(*)` groups by `n.value + $x`, binding `$x` in the select list and the GROUP BY."""
    got = _run(
        engs[route],
        "MATCH (n:PA) WHERE n.value IS NOT NULL RETURN n.value + $x AS v, count(*) AS c ORDER BY v",
        {"x": 1},
    )
    assert got == [[11, 1], [21, 1], [31, 1]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_order_by_an_alias_that_holds_a_parameter(engs, route):
    got = _run(
        engs[route],
        "MATCH (n:PA) WHERE n.value IS NOT NULL RETURN n.id AS id, n.value + $x AS v ORDER BY v DESC",
        {"x": 1},
    )
    assert got == [["a3", 31], ["a2", 21], ["a1", 11]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_order_by_an_expression_with_its_own_parameter(engs, route):
    """`$x` in the select list and `$y` in the ORDER BY: the sort must use `$y`, whichever is bound first."""
    got = _run(
        engs[route],
        "MATCH (n:PA) WHERE n.value IS NOT NULL RETURN n.id AS id, n.value + $x AS v ORDER BY n.value * $y",
        {"x": 1000, "y": -1},
    )
    assert got == [["a3", 1030], ["a2", 1020], ["a1", 1010]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_null_guard_in_a_where_that_feeds_a_write(engs, route):
    """`WHERE $p IS NULL OR k.p = $p SET ...`: a given `$p` limits the write to the nodes it matches; a null `$p`
    writes every node."""
    q = "MATCH (k:PK) WHERE $p IS NULL OR k.p = $p SET k.mark = 1"
    _run(engs[route], q, {"p": "x"})
    assert _read(engs, "MATCH (k:PK) RETURN k.id, k.mark ORDER BY k.id") == [["k1", 1], ["k2", None]]
    _run(engs[route], q, {"p": None})
    assert _read(engs, "MATCH (k:PK) RETURN k.id, k.mark ORDER BY k.id") == [["k1", 1], ["k2", 1]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_null_guard_in_a_where_reads_every_node_when_the_parameter_is_null(engs, route):
    """`$p IS NULL OR k.p = $p` with `$p = null`: the second operand is null, the first true, so every node is kept."""
    q = "MATCH (k:PK) WHERE $p IS NULL OR k.p = $p RETURN k.id AS id ORDER BY id"
    assert _run(engs[route], q, {"p": None}) == [["k1"], ["k2"]]
    assert _run(engs[route], q, {"p": "y"}) == [["k2"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_and_or_with_a_null_operand_in_a_where_keep_three_valued_logic(engs, route):
    """true OR null keeps the row; true AND null drops it; NOT (true OR null) is false, NOT (false AND null) is true."""

    def rows(where):
        return _run(engs[route], f"MATCH (k:PK) WHERE {where} RETURN k.id AS id ORDER BY id")

    assert rows("k.p = 'x' OR null") == [["k1"]]
    assert rows("k.p = 'x' AND null") == []
    assert rows("NOT (k.p = 'x' OR null)") == []
    assert rows("NOT (k.p = 'x' AND null)") == [["k2"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_merge_with_a_parameter_in_each_action(engs, route):
    """ON CREATE writes `$a`, ON MATCH writes `$b`: the first run creates, the second matches."""
    q = "MERGE (u:PU {email: $email}) ON CREATE SET u.a = $a ON MATCH SET u.a = $b RETURN u.a AS a"
    assert _run(engs[route], q, {"email": "e@x", "a": 1, "b": 2}) == [[1]]
    assert _run(engs[route], q, {"email": "e@x", "a": 1, "b": 2}) == [[2]]
    assert _read(engs, "MATCH (u:PU) RETURN u.email, u.a") == [["e@x", 2]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_an_undirected_hop_after_an_unwind(engs, route):
    """The hop is written as two branches; the UNWIND's list and the anchor's `$c` are bound once for each."""
    _run(
        engs[route],
        "MATCH (a:PA {id: 'a1'}), (b:PA {id: 'a2'}), (c:PA {id: 'a3'}) CREATE (a)-[:PR]->(b), (c)-[:PR]->(a)",
    )
    got = _run(
        engs[route],
        "UNWIND $ids AS i MATCH (c:PA {id: $c})-[:PR]-(n:PA {id: i}) RETURN n.id AS u ORDER BY u",
        {"ids": ["a2", "a3", "ab"], "c": "a1"},
    )
    assert got == [["a2"], ["a3"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_case_in_return_binds_each_condition_to_its_own_value(engs, route):
    got = _run(
        engs[route],
        "MATCH (n:PA) WHERE n.value IS NOT NULL "
        "RETURN n.id AS id, CASE WHEN n.value > $lo THEN $hi WHEN n.value > $mid THEN $mid ELSE $lo END AS r "
        "ORDER BY id",
        {"lo": 25, "mid": 15, "hi": 99},
    )
    assert got == [["a1", 25], ["a2", 15], ["a3", 99]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_relationship_property_parameter_is_stored_by_create(engs, route):
    """4.7.2 dropped `$w` here and stored an edge with no `w`."""
    _run(engs[route], "MATCH (a:PA {id: 'a1'}), (b:PA {id: 'a2'}) CREATE (a)-[:PW {w: $w}]->(b)", {"w": 7321})
    got = _read(engs, "MATCH (:PA {id: 'a1'})-[r:PW]->(:PA {id: 'a2'}) RETURN r.w")
    assert [[int(v) for v in row] for row in got] == [[7321]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_relationship_property_parameter_is_stored_by_merge(engs, route):
    _run(
        engs[route],
        "MERGE (a:PM {id: 1})-[:PW {w: $w}]->(b:PM {id: 2})",
        {"w": 7321},
    )
    got = _read(engs, "MATCH (:PM {id: 1})-[r:PW]->(:PM {id: 2}) RETURN r.w")
    assert [[int(v) for v in row] for row in got] == [[7321]]
