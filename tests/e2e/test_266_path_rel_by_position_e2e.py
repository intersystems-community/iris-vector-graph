"""`relationships(p)[i].w` of a fixed-length path answers the hop's property, as `r.w` does, on the SQL path and the
native executor (tests/unit/test_266_path_rel_by_position.py pins the SQL; before it every value answered null). The
matrix's path_element reader holds every value kind.

    IVG_NS_IVG470TFM=IVG470N28 pytest tests/e2e/test_266_path_rel_by_position_e2e.py
"""

from __future__ import annotations

import os
import uuid

import pytest

from tests.e2e import ns262, scratch_vars

NS = os.environ.get("IVG_NS_IVG470TFM", "")
pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TFM")]

VALUES = {"int": 7, "float": 0.95, "string": "x", "true": True, "list": [1, "a"], "map": {"k": 1}}


@pytest.fixture(scope="module")
def world():
    import iris

    from iris_vector_graph import IRISGraphEngine

    conn = iris.connect("localhost", ns262.PORT, NS, "_SYSTEM", "SYS")
    sql = IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_cypher=False)
    native = IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_route_ms=0, native_cypher=True)
    tag = "P" + uuid.uuid4().hex[:6]
    for kind, v in VALUES.items():
        a, b, c = (f"{tag}_{kind}_{x}" for x in "abc")
        res = sql.execute_cypher(f"CREATE (:{tag}A {{id: $a}})-[:{tag}R {{w: $v}}]->(:{tag}B {{id: $b}})"
                                 f"-[:{tag}S {{w: 'second'}}]->(:{tag}C {{id: $c}})", {"a": a, "b": b, "c": c, "v": v})
        assert res.error is None, res.error
    conn.commit()
    yield {"tag": tag, "sql": sql, "native": native}
    conn.close()


@pytest.mark.parametrize("reader", ["sql", "native"])
@pytest.mark.parametrize("kind", sorted(VALUES))
@pytest.mark.parametrize("read, hop", [("relationships(p)[0].w", 0), ("relationships(p)[-1].w", 1)])
def test_a_relationship_property_read_by_position_is_the_hops_property(world, reader, kind, read, hop):
    t = world["tag"]
    q = (f"MATCH p = (a:{t}A {{id: $a}})-[r:{t}R]->(b)-[s:{t}S]->(c) RETURN {read} AS w, {'rs'[hop]}.w AS want")
    got = world[reader].execute_cypher(q, {"a": f"{t}_{kind}_a"})
    assert got.error is None, got.error
    want = VALUES[kind] if hop == 0 else "second"
    assert got.rows == [[want, want]], got.rows


@pytest.mark.parametrize("reader", ["sql", "native"])
def test_a_filter_on_a_relationship_property_read_by_position(world, reader):
    t = world["tag"]
    q = f"MATCH p = (a:{t}A)-[:{t}R]->(b) WHERE relationships(p)[0].w = 7 RETURN a.id AS a"
    got = world[reader].execute_cypher(q)
    assert got.error is None, got.error
    assert got.rows == [[f"{t}_int_a"]], got.rows
