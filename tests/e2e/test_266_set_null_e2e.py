"""Spec 266 (census, node null row): a Cypher SET whose parameter is null removes the property.

openCypher removes a property set to null (TCK Set1 [6], "Set a property to null removes the property"), whether the
null is a literal or a parameter. ``SET n.p = $v`` with ``v = None`` bound the null into the UPDATE and the INSERT, so
an ``rdf_props`` row holding SQL NULL stayed: ``properties(n)`` held ``p: ''`` and the native executor answered ``''``.
Each case runs the SET and then asserts the database (no ``rdf_props`` row for the key) and every answer: ``RETURN n.p``
is null on the SQL path and on the native executor, and ``properties(n)`` has no ``p``.

    IVG_NS_IVG470U2=IVG470U2 pytest tests/e2e/test_266_set_null_e2e.py
"""

from __future__ import annotations

import uuid

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us2 as u2

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U2")]


@pytest.fixture(scope="module")
def engines():
    from iris_vector_graph import IRISGraphEngine

    conn = u2.connect()
    native = IRISGraphEngine(conn, embedding_dimension=768, namespace=u2.NS, native_cypher=True)
    sql = IRISGraphEngine(conn, embedding_dimension=768, namespace=u2.NS, native_cypher=False)
    yield conn, native, sql
    conn.close()


def run(eng, query, params=None):
    return [list(r) for r in eng.execute_cypher(query, params or {}, raise_on_error=True)["rows"]]


def prop_rows(conn, graph: str, nid: str, key: str) -> int:
    cur = conn.cursor()
    cur.execute('SELECT COUNT(*) FROM Graph_KG.rdf_props WHERE s = ? AND "key" = ? AND COALESCE(graph_id, \'\') = ?',
                [nid, key, graph])
    n = cur.fetchone()[0]
    cur.close()
    return n


#: (id, statements before the SET, the SET); each SET binds $v
CASES = [
    ("no_value", "CREATE (:{L} {{id: $id}})", "MATCH (n:{L} {{id: $id}}) SET n.p = $v"),
    ("over_a_value", "CREATE (:{L} {{id: $id, p: 'seed'}})", "MATCH (n:{L} {{id: $id}}) SET n.p = $v"),
    ("foreach", "CREATE (:{L} {{id: $id, p: 'seed'}})", "MATCH (n:{L} {{id: $id}}) FOREACH (x IN [1] | SET n.p = $v)"),
    ("with_another_key", "CREATE (:{L} {{id: $id, p: 7}})", "MATCH (n:{L} {{id: $id}}) SET n.p = $v, n.q = 1"),
]


@pytest.mark.parametrize("graph", ["", "g266sn"], ids=["default", "named"])
@pytest.mark.parametrize("cid, create, set_clause", CASES, ids=[c[0] for c in CASES])
def test_set_to_a_null_parameter_removes_the_property(engines, graph, cid, create, set_clause):
    conn, native, sql = engines
    label = "T266SN" + uuid.uuid4().hex[:8]
    nid = f"t266sn-{cid}-{uuid.uuid4().hex[:8]}"
    use = f"USE GRAPH '{graph}' " if graph else ""
    run(sql, use + create.format(L=label), {"id": nid})
    run(sql, use + set_clause.format(L=label), {"id": nid, "v": None})

    assert prop_rows(conn, graph, nid, "p") == 0, "the rdf_props row of p is gone"
    assert run(sql, use + f"MATCH (n:{label} {{id: $id}}) RETURN n.p", {"id": nid}) == [[None]]
    before = getattr(native, "_native_answers", 0)
    assert run(native, use + f"MATCH (n:{label} {{node_id: $id}}) RETURN n.p", {"id": nid}) == [[None]]
    assert getattr(native, "_native_answers", 0) == before + 1, "the read ran on the native executor"
    props = run(sql, use + f"MATCH (n:{label} {{id: $id}}) RETURN properties(n)", {"id": nid})[0][0]
    assert "p" not in props, props
    if cid == "with_another_key":
        assert props.get("q") == 1, props


@pytest.mark.parametrize("graph", ["", "g266sn"], ids=["default", "named"])
def test_set_to_a_parameter_that_is_not_null_still_writes_it(engines, graph):
    conn, native, sql = engines
    label = "T266SN" + uuid.uuid4().hex[:8]
    nid = f"t266sn-value-{uuid.uuid4().hex[:8]}"
    use = f"USE GRAPH '{graph}' " if graph else ""
    run(sql, use + f"CREATE (:{label} {{id: $id}})", {"id": nid})
    run(sql, use + f"MATCH (n:{label} {{id: $id}}) SET n.p = $v", {"id": nid, "v": "x"})
    assert prop_rows(conn, graph, nid, "p") == 1
    assert run(sql, use + f"MATCH (n:{label} {{id: $id}}) RETURN n.p", {"id": nid}) == [["x"]]
