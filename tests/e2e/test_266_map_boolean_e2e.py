"""A map value holding a boolean is JSON's true / false / null, not IRIS's 1 / 0, on typed and untyped namespaces.

`RETURN {k: n.p = 1}` answered {k: 1} and {k: 0} (SC-002's value_map cells): the map spelled the comparison's SQL value
as a number. Each shape below is read over three nodes, p = 1, p = 2 and no p, and must answer the booleans openCypher
gives, each a Python bool (1 == True in Python, so the type is checked) or None. The expected values are written here
from openCypher's rules, never taken from IVG.

The untyped surface is an engine that takes the namespace as untyped (`_typed_on` False), writing and reading its own
nodes as 4.8.0 does; the typed surface is the namespace's own engine.

On the untyped surface a number comparison with a missing property (`n.p = 1`, `n.p <> 1`, over the node with no p)
answers false where openCypher answers null, in a map and as a bare column alike, as 4.8.0 does (spec 266 census item
24). Those shapes check the nodes with a p as every other shape does, and the node without one as a known gap that
fails this file when it closes (`UNTYPED_NULL_GAP`).

    IVG_NS_IVG470TUS=IVG470U3 pytest tests/e2e/test_266_map_boolean_e2e.py
"""

from __future__ import annotations

import os
import uuid

import pytest

from tests.e2e import ns262, scratch_vars

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TUS")]

NS = os.environ.get("IVG_NS_IVG470TUS", "")
LABEL = "T266MB"
#: node -> its p (None: no p)
NODES = {"one": 1, "two": 2, "none": None}
CMP = {"one": True, "two": False, "none": None}  # n.p = 1
NOT_CMP = {"one": False, "two": True, "none": None}  # n.p <> 1

#: shape id -> (RETURN expression over n, parameters, node -> the map openCypher answers)
SHAPES = {
    "literal_true": ("{k: true}", {}, {n: {"k": True} for n in NODES}),
    "literal_null": ("{k: null}", {}, {n: {"k": None} for n in NODES}),
    "literal_true_beside_id": ("{k: true, i: n.node_id}", {}, None),
    "param_true": ("{k: $b}", {"b": True}, {n: {"k": True} for n in NODES}),
    "param_false": ("{k: $b}", {"b": False}, {n: {"k": False} for n in NODES}),
    "eq": ("{k: n.p = 1}", {}, {n: {"k": v} for n, v in CMP.items()}),
    "ne": ("{k: n.p <> 1}", {}, {n: {"k": v} for n, v in NOT_CMP.items()}),
    "in_literal": ("{k: n.p IN [1]}", {}, {n: {"k": v} for n, v in CMP.items()}),
    "in_param": ("{k: n.p IN $l}", {"l": [1]}, {n: {"k": v} for n, v in CMP.items()}),
    "eq_param": ("{k: n.p = $v}", {"v": 1}, {n: {"k": v} for n, v in CMP.items()}),
    "case": ("{k: CASE WHEN n.p = 1 THEN true ELSE false END}", {}, {"one": {"k": True}, "two": {"k": False},
                                                                  "none": {"k": False}}),
    "nested": ("{a: {k: n.p = 1}}", {}, {n: {"a": {"k": v}} for n, v in CMP.items()}),
    "projection": ("n {k: n.p = 1}", {}, {n: {"k": v} for n, v in CMP.items()}),
    "is_null": ("{k: n.p IS NULL}", {}, {"one": {"k": False}, "two": {"k": False}, "none": {"k": True}}),
}
#: shapes whose node without p answers false, not null, on the untyped surface (census item 24)
UNTYPED_NULL_GAP = {"eq", "eq_param", "ne", "nested", "projection", "with_bool_var"}
#: shapes read through a WITH-held boolean (a bool_var): shape id -> (query tail after MATCH, node -> map)
WITH_SHAPES = {
    "with_bool_var": ("WITH n, n.p = 1 AS b RETURN n.node_id AS i, {k: b} AS m", {n: {"k": v} for n, v in CMP.items()}),
}


def _same(got, want) -> bool:
    """`got` is `want` as openCypher values: booleans are bools, maps compare key by key."""
    if isinstance(want, dict):
        return isinstance(got, dict) and set(got) == set(want) and all(_same(got[k], want[k]) for k in want)
    if want is None or isinstance(want, bool):
        return got is want
    return got == want


def _judge(surface, shape, got, want):
    bad = {n: (got[n], want[n]) for n in NODES if n != "none" and not _same(got[n], want[n])}
    assert not bad, bad
    none_bad = not _same(got["none"], want["none"])
    if surface == "untyped" and shape in UNTYPED_NULL_GAP:
        assert none_bad, f"census item 24 closed for {shape}: take it out of UNTYPED_NULL_GAP"
        pytest.xfail(f"census item 24: a missing property compares false, not null, untyped: {got['none']}")
    assert not none_bad, {"none": (got["none"], want["none"])}


def test_the_judge_tells_a_boolean_from_one():
    assert _same({"k": True}, {"k": True}) and not _same({"k": 1}, {"k": True}) and not _same({"k": 0}, {"k": False})
    assert _same({"a": {"k": None}}, {"a": {"k": None}}) and not _same({"a": {"k": 0}}, {"a": {"k": None}})


@pytest.fixture(scope="module")
def surfaces():
    import iris

    from iris_vector_graph import IRISGraphEngine

    conn = iris.connect("localhost", ns262.PORT, NS, "_SYSTEM", "SYS")
    typed = IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_cypher=False)
    assert typed._typed_storage, f"{NS} does not store typed values: run initialize_schema() there"
    untyped = IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_cypher=False)
    untyped.__dict__["_typed_on"] = False
    out = {}
    for name, engine in (("typed", typed), ("untyped", untyped)):
        tag = f"{LABEL}{name[0]}{uuid.uuid4().hex[:8]}"
        ids = {}
        for node, p in NODES.items():
            nid = f"{tag}_{node}"
            props = "" if p is None else ", p: $p"
            r = engine.execute_cypher(f"CREATE (:{LABEL} {{node_id: $id{props}}})", {"id": nid, "p": p})
            assert not r.error, r.error
            ids[nid] = node
        out[name] = (engine, ids)
    conn.commit()
    yield out
    conn.close()


def _answers(engine, ids, query, params):
    r = engine.execute_cypher(query, dict(params, ids=list(ids)))
    if r.error:
        raise RuntimeError(f"{query}: {str(r.error)[:300]}")
    got = {}
    for row in r.rows:
        assert row[0] in ids and ids[row[0]] not in got, (row, query)
        got[ids[row[0]]] = row[1]
    assert set(got) == set(NODES), (got, query)
    return got


@pytest.mark.parametrize("surface", ["typed", "untyped"])
@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_a_map_value_holding_a_boolean_is_a_json_boolean(surfaces, surface, shape):
    engine, ids = surfaces[surface]
    expr, params, want = SHAPES[shape]
    q = f"MATCH (n:{LABEL}) WHERE n.node_id IN $ids RETURN n.node_id AS i, {expr} AS m"
    got = _answers(engine, ids, q, params)
    if want is None:  # literal_true_beside_id: the id is each node's own
        want = {node: {"k": True, "i": nid} for nid, node in ids.items()}
    _judge(surface, shape, got, want)


@pytest.mark.parametrize("surface", ["typed", "untyped"])
@pytest.mark.parametrize("shape", sorted(WITH_SHAPES))
def test_a_with_held_boolean_in_a_map_is_a_json_boolean(surfaces, surface, shape):
    engine, ids = surfaces[surface]
    tail, want = WITH_SHAPES[shape]
    got = _answers(engine, ids, f"MATCH (n:{LABEL}) WHERE n.node_id IN $ids {tail}", {})
    _judge(surface, shape, got, want)
