"""Spec 266 T030 (US1, constitution VII): each typed node read answers the same, and the value written, whichever
direction the pattern is spelled in.

A typed namespace reads a node value through CY_TYPED_ID, CY_PROPS_MAP_T and the typed whole-node map; the canonical
``(a)-[:R]->(b)`` and the mirror ``(b)<-[:R]-(a)`` put the read node on either side of the join. The values are stored
as a 4.9.0 writer leaves them: the bytes create_node stores and the marker ``typed_kinds.node_marker`` names, set
through Graph.KG.TypedStore.SetProp. Expected answers are the values written.
"""

from __future__ import annotations

import json
import uuid

import pytest

from iris_vector_graph import typed_kinds

pytestmark = pytest.mark.requires_database

VALUES = {"t": "true", "l": "[1, 2]", "m": '{"a": 1}', "z": "\x00", "b": True, "k": [1, 2], "e": ""}


@pytest.fixture
def eng(iris_connection, iris_master_cleanup, node_graph_reset):
    from iris_vector_graph.engine import IRISGraphEngine

    e = IRISGraphEngine(iris_connection, embedding_dimension=4)
    if not e._typed_storage:
        e.initialize_schema()
        e = IRISGraphEngine(iris_connection, embedding_dimension=4)
    assert e._typed_storage, "initialize_schema() did not turn typed storage on"
    return e


@pytest.fixture
def pair(eng):
    tag = f"ds266_{uuid.uuid4().hex[:8]}_"
    a, b = tag + "a", tag + "b"
    assert eng.create_node(a, labels=["DS266"])
    assert eng.create_node(b, labels=["DS266"], properties=VALUES)
    native = eng._iris_obj()
    for key, value in VALUES.items():
        marker = typed_kinds.node_marker(typed_kinds._kind_of(value), value)
        if marker:
            native.classMethodValue("Graph.KG.TypedStore", "SetProp", "", b, key, marker)
    assert eng.create_edge(a, "DS266R", b)
    eng.conn.commit()
    return a, b


def _rows(eng, query, a):
    res = eng.execute_cypher(query, {"a": a})
    assert not res.error, res.error
    return res.rows


FORMS = {
    "props": "RETURN " + ", ".join(f"b.{k}" for k in VALUES),
    "properties": "RETURN properties(b)",
    "collect": "RETURN collect(b.t), collect(b.b)",
    "with": "WITH b.t AS t, b.l AS l, b.b AS x RETURN t, l, x",
}


NUL_IN_A_MAP = pytest.mark.xfail(
    strict=True, reason="a map's \"\\u0000\" reads as '' (_decode_empty_json_strings, 4.6.0 R274), and on a typed namespace "
    "it is the marked string NUL: open design question for the lead")


@pytest.mark.parametrize("route", ["sql", "native"])
@pytest.mark.parametrize("form", [pytest.param(f, marks=NUL_IN_A_MAP) if f == "properties" else f for f in sorted(FORMS)])
def test_a_typed_read_is_the_same_both_ways_and_the_value_written(eng, pair, form, route):
    """Each form on the SQL route (native_cypher=False) and on the engine's default, which runs a plan it compiled
    natively where it has one."""
    from iris_vector_graph.engine import IRISGraphEngine

    a, _b = pair
    if route == "sql":
        eng = IRISGraphEngine(eng.conn, embedding_dimension=4, native_cypher=False)
    tail = FORMS[form]
    canonical = _rows(eng, "MATCH (a {node_id: $a})-[:DS266R]->(b) " + tail, a)
    mirror = _rows(eng, "MATCH (b)<-[:DS266R]-(a {node_id: $a}) " + tail, a)
    assert canonical == mirror, f"direction asymmetry: {canonical} vs {mirror}"
    want = {
        "props": [list(VALUES.values())],
        "properties": [[{**VALUES, "id": pair[1]}]],
        "collect": [[["true"], [True]]],
        "with": [["true", "[1, 2]", True]],
    }[form]
    got = canonical
    if form == "properties":
        got = [[{k: v for k, v in got[0][0].items()}]]
    assert got == want
    assert [type(v) for v in json.loads(json.dumps(got))[0]] == [type(v) for v in json.loads(json.dumps(want))[0]]


def test_the_whole_node_is_the_same_both_ways_and_holds_the_values_written(eng, pair):
    a, b = pair
    canonical = eng.execute_cypher("MATCH (a {node_id: $a})-[:DS266R]->(b) RETURN b", {"a": a})
    mirror = eng.execute_cypher("MATCH (b)<-[:DS266R]-(a {node_id: $a}) RETURN b", {"a": a})
    assert not canonical.error and not mirror.error
    assert canonical.rows == mirror.rows
    col = canonical.columns.index("b_props")
    props = {}
    for item in json.loads(canonical.rows[0][col] or "[]"):
        kv = json.loads(item) if isinstance(item, str) else item
        props[kv["key"]] = kv["value"]
    assert {k: props[k] for k in VALUES} == VALUES
