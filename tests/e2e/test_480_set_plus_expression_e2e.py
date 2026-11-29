"""4.8.0, live: `SET n += <map expression>` writes the map's keys, on both routes.

On 4.7.2 (dffe4fe7), `UNWIND $rows AS row MATCH (n {id: row.id}) SET n += row.props`, `WITH {a: 1} AS m MATCH (n) SET
n += m` and the same on a relationship raised "SET n += takes a map literal or a map parameter" (the whole row,
`SET n += row`, answered). The answers are openCypher's: the keys of the map are set, the node's other keys are left
alone, a key mapped to null is removed, and a right side that is not a map is an error that writes nothing.

NOT RUN when this was written: no container was up (the laptop was short of memory). Run it with

    IVG_NAMESPACE=IVG470TIME2 IVG_PORT=31972 IVG_TEST_CONTAINER=ivg-iris-enterprise \\
        pytest tests/e2e/test_480_set_plus_expression_e2e.py
"""

from __future__ import annotations

import pytest

from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]


@pytest.fixture(scope="module")
def engines():
    conn = ns463.connect()
    engs = ns463.engines(conn)
    yield engs
    engs["sql"].execute_cypher("MATCH (n) WHERE n:SP OR n:SPX DETACH DELETE n", {}, raise_on_error=True)
    conn.close()


@pytest.fixture()
def engs(engines):
    q = engines["sql"]
    q.execute_cypher("MATCH (n) WHERE n:SP OR n:SPX DETACH DELETE n", {}, raise_on_error=True)
    q.execute_cypher(
        "CREATE (:SP {id: 'a', keep: 'k', x: 0, gone: 'g'}), (:SP {id: 'b', keep: 'k2'}), (:SP {id: 'c'})", {},
        raise_on_error=True,
    )
    q.execute_cypher(
        "MATCH (a:SP {id: 'a'}), (b:SP {id: 'b'}) CREATE (a)-[:SPR {id: 'r1', keep: 'rk', w: 0, gone: 'g'}]->(b)", {},
        raise_on_error=True,
    )
    return engines


def _write(eng, q, params=None):
    eng.execute_cypher(q, params or {}, raise_on_error=True)


def _read(engs, q):
    return engs["sql"].execute_cypher(q, {}, raise_on_error=True).rows


def _t(v):
    if isinstance(v, list):
        return [_t(e) for e in v]
    return (v, type(v).__name__)


def _typed(rows):
    return [[_t(v) for v in r] for r in rows]


NODE = "MATCH (n:SP) RETURN n.id, n.keep, n.x, n.gone, n.y ORDER BY n.id"


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_row_property_map_merges_into_the_node(engs, route):
    """x is replaced, y is added, gone is removed by its null, keep (not in the map) stays; the other rows' nodes keep
    their own map."""
    rows = [{"id": "a", "props": {"x": 5, "y": "new", "gone": None}}, {"id": "b", "props": {"x": 6}}]
    _write(engs[route], "UNWIND $rows AS row MATCH (n:SP {id: row.id}) SET n += row.props", {"rows": rows})
    assert _typed(_read(engs, NODE)) == _typed([
        ["a", "k", 5, None, "new"],
        ["b", "k2", 6, None, None],
        ["c", None, None, None, None],
    ])


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_set_equals_a_row_property_map_still_replaces(engs, route):
    rows = [{"id": "a", "props": {"x": 5}}]
    _write(engs[route], "UNWIND $rows AS row MATCH (n:SP {id: row.id}) SET n = row.props", {"rows": rows})
    assert _read(engs, "MATCH (n:SP {id: 'a'}) RETURN n.keep, n.x, n.gone") == [[None, 5, None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_row_property_map_merges_into_a_relationship(engs, route):
    rows = [{"id": "r1", "props": {"w": 9, "z": True, "gone": None}}]
    _write(engs[route], "UNWIND $rows AS row MATCH ()-[r:SPR {id: row.id}]->() SET r += row.props", {"rows": rows})
    got = _read(engs, "MATCH ()-[r:SPR]->() RETURN r.keep, r.w, r.z, r.gone")
    assert _typed(got) == _typed([["rk", 9, True, None]])


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_merge_with_a_row_property_map(engs, route):
    """The batch upsert: a row for a node that exists merges its map into it, a row for one that does not creates it."""
    rows = [{"id": "a", "props": {"x": 7}}, {"id": "new", "props": {"x": 8, "y": "n"}}]
    _write(engs[route], "UNWIND $rows AS row MERGE (n:SP {id: row.id}) SET n += row.props", {"rows": rows})
    got = _read(engs, "MATCH (n:SP) WHERE n.id IN ['a', 'new'] RETURN n.id, n.keep, n.x, n.y ORDER BY n.id")
    assert _typed(got) == _typed([["a", "k", 7, None], ["new", None, 8, "n"]])


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_merge_action_with_a_row_property_map(engs, route):
    rows = [{"id": "a", "props": {"x": 7}}, {"id": "new", "props": {"x": 8}}]
    q = "UNWIND $rows AS row MERGE (n:SP {id: row.id}) ON CREATE SET n += row.props ON MATCH SET n += {m: true}"
    _write(engs[route], q, {"rows": rows})
    got = _read(engs, "MATCH (n:SP) WHERE n.id IN ['a', 'new'] RETURN n.id, n.x, n.m ORDER BY n.id")
    assert _typed(got) == _typed([["a", 0, True], ["new", 8, None]])


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_row_without_the_map_changes_nothing(engs, route):
    _write(engs[route], "UNWIND $rows AS row MATCH (n:SP {id: row.id}) SET n += row.props", {"rows": [{"id": "a"}]})
    assert _read(engs, "MATCH (n:SP {id: 'a'}) RETURN n.keep, n.x, n.gone") == [["k", 0, "g"]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_with_bound_map_merges_into_every_matched_node(engs, route):
    _write(engs[route], "WITH {x: 1, gone: null, y: 'm'} AS m MATCH (n:SP) SET n += m")
    assert _typed(_read(engs, NODE)) == _typed([
        ["a", "k", 1, None, "m"],
        ["b", "k2", 1, None, "m"],
        ["c", None, 1, None, "m"],
    ])


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_with_bound_map_parameter(engs, route):
    _write(engs[route], "WITH $p AS m MATCH (n:SP {id: 'b'}) SET n += m", {"p": {"y": [1, 2]}})
    assert _typed(_read(engs, "MATCH (n:SP {id: 'b'}) RETURN n.keep, n.y")) == _typed([["k2", [1, 2]]])


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_a_with_bound_map_merges_into_a_relationship(engs, route):
    _write(engs[route], "MATCH ()-[r:SPR]->() WITH r, {w: 4, gone: null} AS m SET r += m")
    assert _read(engs, "MATCH ()-[r:SPR]->() RETURN r.keep, r.w, r.gone") == [["rk", 4, None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_the_whole_row_still_merges(engs, route):
    """The guard: `SET n += row` answered on 4.7.2 and must keep answering."""
    rows = [{"id": "a", "x": 3}]
    _write(engs[route], "UNWIND $rows AS row MATCH (n:SP {id: row.id}) SET n += row", {"rows": rows})
    assert _read(engs, "MATCH (n:SP {id: 'a'}) RETURN n.keep, n.x") == [["k", 3]]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("bad", [5, "text", [1, 2], True])
def test_a_row_property_that_is_not_a_map_raises_and_writes_nothing(engs, route, bad):
    rows = [{"id": "a", "props": bad}]
    with pytest.raises(Exception, match="not a map"):
        _write(engs[route], "UNWIND $rows AS row MATCH (n:SP {id: row.id}) SET n += row.props", {"rows": rows})
    assert _read(engs, "MATCH (n:SP {id: 'a'}) RETURN n.keep, n.x, n.gone") == [["k", 0, "g"]]
