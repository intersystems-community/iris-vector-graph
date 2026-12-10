"""`MERGE (n {id: $id}) ON CREATE SET n.p = $v` and `ON MATCH SET` with `$v` a list or a map store the value, which
reads back as it was written, on the SQL path and the native executor (tests/unit/test_266_merge_action_param.py pins
the binding; before it the statement raised <ARGUMENT ERROR>). The matrix writers N18a and N18b hold every value kind.

    IVG_NS_IVG470TFM=IVG470N27 pytest tests/e2e/test_266_merge_action_param_e2e.py
"""

from __future__ import annotations

import os
import uuid

import pytest

from tests.e2e import ns262, scratch_vars

NS = os.environ.get("IVG_NS_IVG470TFM", "")
pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TFM")]

VALUES = {"list": [1, 2.5, "x"], "map": {"a": 1, "b": "two"}, "nested": [{"a": [1, "x"]}, [True, None]]}


@pytest.fixture(scope="module")
def engines():
    import iris

    from iris_vector_graph import IRISGraphEngine

    conn = iris.connect("localhost", ns262.PORT, NS, "_SYSTEM", "SYS")
    sql = IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_cypher=False)
    native = IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_route_ms=0, native_cypher=True)
    yield {"sql": sql, "native": native}
    conn.close()


@pytest.mark.parametrize("reader", ["sql", "native"])
@pytest.mark.parametrize("kind", sorted(VALUES))
@pytest.mark.parametrize("action", ["create", "match"])
def test_a_merge_actions_list_or_map_parameter_is_stored_as_the_value(engines, action, kind, reader):
    eng, v = engines["sql"], VALUES[kind]
    label, nid = "M266" + uuid.uuid4().hex[:6], "m_" + uuid.uuid4().hex[:8]
    if action == "match":
        assert eng.execute_cypher(f"CREATE (:{label} {{id: $id}})", {"id": nid}).error is None
    res = eng.execute_cypher(f"MERGE (n:{label} {{id: $id}}) ON {action.upper()} SET n.p = $v", {"id": nid, "v": v})
    assert res.error is None, res.error
    got = engines[reader].execute_cypher(f"MATCH (n:{label} {{id: $id}}) RETURN n.p AS p", {"id": nid})
    assert got.error is None, got.error
    assert got.rows == [[v]], got.rows


@pytest.mark.parametrize("action", ["create", "match"])
def test_a_merge_actions_list_holding_nan_is_refused_and_nothing_is_written(engines, action):
    eng = engines["sql"]
    label, nid = "M266" + uuid.uuid4().hex[:6], "m_" + uuid.uuid4().hex[:8]
    if action == "match":
        assert eng.execute_cypher(f"CREATE (:{label} {{id: $id}})", {"id": nid}).error is None
    from iris_vector_graph.errors import GraphWriteError

    with pytest.raises(GraphWriteError, match="JSON cannot store"):
        eng.execute_cypher(f"MERGE (n:{label} {{id: $id}}) ON {action.upper()} SET n.p = $v",
                           {"id": nid, "v": [1.0, float("nan")]})
    got = eng.execute_cypher(f"MATCH (n:{label}) RETURN n.p AS p")
    assert got.error is None and got.rows == ([] if action == "create" else [[None]]), got.rows
