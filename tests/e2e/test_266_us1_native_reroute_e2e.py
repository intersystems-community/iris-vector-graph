"""Spec 266, the FR-026 exemption of Graph.KG.Cypher.Exec and Gen (US1, US3): on a typed namespace each query shape
the native executor plans answers a stored string its marker types as that string, and runs on the executor.

Two nodes of a label of their own, linked by one relationship: the far node's `p` is the string '[1, 2]' (create_node
stores the bytes, Graph.KG.TypedStore.SetProp sets the marker "S"). Each shape is one that `native_plan.plan_query`
plans (asserted), run on an engine with native Cypher on; the expected answer is the string written, never a reader's
output. Every shape is answered by the executor (`_native_answers` counts it), which reads the marker; a shape that
compares the value compares through Graph.KG.Cypher.TypedCmp, as the SQL path's CY_JCMP_T does. Beside each comparing
shape is its twin over a value of another kind with the same bytes (the unmarked boolean 'true' against the string
'true'), which a typed comparison does not match.

    IVG_NS_IVG470TUS=IVG470U3 pytest tests/e2e/test_266_us1_native_reroute_e2e.py
"""

from __future__ import annotations

import os
import uuid

import pytest

from iris_vector_graph import typed_kinds
from iris_vector_graph.cypher import native_plan
from iris_vector_graph.cypher.parser import parse_query
from tests.e2e import ns262, scratch_vars

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TUS")]

NS = os.environ.get("IVG_NS_IVG470TUS", "")
VALUE = "[1, 2]"


@pytest.fixture(scope="module")
def world():
    import iris

    from iris_vector_graph import IRISGraphEngine

    conn = iris.connect("localhost", ns262.PORT, NS, "_SYSTEM", "SYS")
    engine = IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_route_ms=0)
    assert engine._typed_storage, f"{NS} does not store typed values: run initialize_schema() there"
    label = "RR" + uuid.uuid4().hex[:8]
    a, b = f"{label}_a", f"{label}_b"
    assert engine.create_node(a, labels=[label], properties={"k": "x"})
    assert engine.create_node(b, labels=[label + "B"], properties={"p": VALUE, "k": "x"})
    marker = typed_kinds.node_marker("string", VALUE)
    assert marker == "S"
    engine._iris_obj().classMethodValue("Graph.KG.TypedStore", "SetProp", "", b, "p", marker)
    assert engine.create_edge(a, "RRR", b)
    # the boolean true, stored as 4.8.0 stores it ('true', no marker): the same bytes as the string 'true'
    assert engine.create_node(f"{label}_c", labels=[label + "C"], properties={"p": True})
    conn.commit()
    yield engine, label, a, b
    conn.close()


def _shapes(label):
    lb = label + "B"
    return {
        "label scan": (f"MATCH (n:{lb}) RETURN n.p", [[VALUE]]),
        "one hop": (f"MATCH (a:{label})-[:RRR]->(m) RETURN m.p", [[VALUE]]),
        "one hop ordered": (f"MATCH (a:{label})-[:RRR]->(m) RETURN m.p ORDER BY m.p", [[VALUE]]),
        "grouping key": (f"MATCH (a:{label})-[:RRR]->(m) RETURN m.p, count(*)", [[VALUE, 1]]),
        "filter": (f"MATCH (n:{lb}) WHERE n.p = '{VALUE}' RETURN n.p", [[VALUE]]),
        "inline map": (f"MATCH (n:{lb} {{k: 'x'}}) RETURN n.p", [[VALUE]]),
        "variable length": (f"MATCH (a:{label})-[:RRR*1..2]->(m) RETURN DISTINCT m.p", [[VALUE]]),
        "aggregate of aggregate": (f"MATCH (n:{lb}) WITH n.p AS x, count(*) AS c RETURN x, c", [[VALUE, 1]]),
        "range filter": (f"MATCH (n:{lb}) WHERE n.p >= '[' RETURN n.p", [[VALUE]]),
        "filter, a boolean's bytes": (f"MATCH (n:{label}C) WHERE n.p = 'true' RETURN n.node_id", []),
        "inline map, a boolean's bytes": (f"MATCH (n:{label}C {{p: 'true'}}) RETURN n.node_id", []),
        "cross filter": (f"MATCH (a:{label})-[:RRR]->(m) WHERE a.k = m.k RETURN m.p", [[VALUE]]),
    }


@pytest.mark.parametrize("shape", sorted(_shapes("L")))
def test_a_native_shape_reads_the_marked_string_as_the_string(world, shape):
    engine, label, _a, _b = world
    query, want = _shapes(label)[shape]
    assert native_plan.plan_query(parse_query(query), {}) is not None, f"{shape} is no native shape"
    before = getattr(engine, "_native_answers", 0)
    res = engine.execute_cypher(query)
    assert not res.error, res.error
    assert res.rows == want and all(type(v) is type(w) for r, w_ in zip(res.rows, want) for v, w in zip(r, w_))
    assert getattr(engine, "_native_answers", 0) == before + 1, f"{shape} did not run on the native executor"
