"""Spec 266 US3, SC-005: the native executor's group key takes 4.8.0's path for plain text, and the answers stay
openCypher's. Grouping by a node value answers the same groups, with the same counts, on the SQL path and on the
native executor (interpreted and compiled), through a label scan (ScanGroups), a scan grouped with a filter (the
per-match GroupOf) and a hop.

Each case is one set of node values and the groups openCypher makes of them (tests/fixtures/cypher_compare's
equivalence: numbers by value, -0.0 equal to 0, a string never equal to a number or a boolean):

- `numbers_and_text`: the int 84, the float 84.0, a ledger float's FloatText "84.0" (marker F), the string "84"
  (unmarked: its bytes are text, which every reader reads as the string) and the string "84" with marker S. Two groups:
  the three numbers, and the two strings.
- `zeros`: 0, -0.0 and 0.0, one group.
- `true`: the boolean true and the string 'true' (which the writer marks S), two groups.
- `plain`: plain strings, grouped by their text: the fast path's own case.

    IVG_NS_IVG470TFM=IVG470N16 pytest tests/e2e/test_266_group_fast_path_e2e.py
"""

from __future__ import annotations

import math
import os
import uuid
from collections import Counter

import pytest

from tests.e2e import ns262, scratch_vars

NS = os.environ.get("IVG_NS_IVG470TFM", "")
pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TFM")]

#: (case, [(node suffix, value written, marker set after the write or None)], {group: count}); a group is
#: ("number", value) or ("string", text) or ("boolean", value), the kind and value openCypher answers
CASES = [
    ("numbers_and_text",
     [("i", 84, None), ("f", 84.0, None), ("lf", "84.0", "F"), ("s", "84", None), ("ms", "84", "S")],
     {("number", 84.0): 3, ("string", "84"): 2}),
    ("zeros", [("i", 0, None), ("nf", -0.0, None), ("f", 0.0, None)], {("number", 0.0): 3}),
    ("true", [("b", True, None), ("s", "true", None)], {("boolean", True): 1, ("string", "true"): 1}),
    ("plain", [("a1", "alpha", None), ("a2", "alpha", None), ("b", "beta", None), ("e", "", None)],
     {("string", "alpha"): 2, ("string", "beta"): 1, ("string", ""): 1}),
]
SHAPES = {
    "scan": "MATCH (n:{L}) RETURN n.p AS v, count(*) AS c",
    "scan_filtered": "MATCH (n:{L}) WHERE n.id <> 'none' RETURN n.p AS v, count(*) AS c",
    "hop": "MATCH (a:{A})-[:{R}]->(m) RETURN m.p AS v, count(*) AS c",
}
MODES = ("off", "sync")


def _group(v):
    if isinstance(v, bool):
        return ("boolean", v)
    if isinstance(v, (int, float)):
        return ("number", 0.0 if v == 0 else float(v))
    assert isinstance(v, str), v
    return ("string", v)


@pytest.fixture(scope="module")
def world():
    import iris

    from iris_vector_graph import IRISGraphEngine

    conn = iris.connect("localhost", ns262.PORT, NS, "_SYSTEM", "SYS")
    nat = iris.createIRIS(conn)
    tag = os.environ.get("IVG_266_RUN_TAG") or ("g" + uuid.uuid4().hex[:6])
    native = IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_route_ms=0, native_cypher=True)
    sql = IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_cypher=False)
    for case, values, _want in CASES:
        label, anchor = f"G266{tag}{case}", f"{tag}_{case}_anchor"
        assert native.create_node(anchor, labels=[f"A{label}"])
        for suffix, value, mark in values:
            nid = f"{tag}_{case}_{suffix}"
            assert native.create_node(nid, labels=[label], properties={"id": nid, "p": value}), nid
            if mark:
                nat.classMethodValue("Graph.KG.TypedStore", "SetProp", "", nid, "p", mark)
            assert native.create_edge(anchor, f"R{label}", nid), nid
    conn.commit()
    yield {"tag": tag, "native": native, "sql": sql, "nat": nat}
    nat.classMethodValue("Graph.KG.Cypher.Gen", "Mode", "")
    conn.close()


def _answer(world, surface, mode, case, shape):
    label = f"G266{world['tag']}{case}"
    q = SHAPES[shape].format(L=label, A=f"A{label}", R=f"R{label}")
    eng = world[surface]
    world["nat"].classMethodValue("Graph.KG.Cypher.Gen", "Mode", mode)
    before = getattr(eng, "_native_answers", 0)
    res = eng.execute_cypher(q)
    assert res.error is None, (q, res.error)
    if surface == "native":
        assert getattr(eng, "_native_answers", 0) - before == 1, f"the native executor did not answer {q}"
    got = Counter()
    for v, c in res.rows:
        assert not (isinstance(v, float) and math.isnan(v)), v
        got[_group(v)] += c
    rows = Counter(_group(v) for v, _c in res.rows)
    assert all(n == 1 for n in rows.values()), f"one group answered as two rows: {res.rows}"
    return dict(got)


@pytest.mark.parametrize("shape", sorted(SHAPES))
@pytest.mark.parametrize("case, values, want", CASES, ids=[c[0] for c in CASES])
@pytest.mark.parametrize("mode", MODES)
def test_native_groups_are_opencypher_groups(world, mode, case, values, want, shape):
    assert _answer(world, "native", mode, case, shape) == want


@pytest.mark.parametrize("shape", sorted(SHAPES))
@pytest.mark.parametrize("case, values, want", CASES, ids=[c[0] for c in CASES])
def test_sql_groups_are_opencypher_groups(world, case, values, want, shape):
    assert _answer(world, "sql", "off", case, shape) == want
