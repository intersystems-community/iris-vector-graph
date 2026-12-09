"""Spec 266 T038b (US2, constitution VII): each typed relationship read answers the same, and the value written,
whichever direction the pattern is spelled in.

A typed namespace reads a relationship leaf through CY_RPROP_T, a leaf inside collect() through CY_RPJSON_T, a WITH
column of a leaf through the CY_RPROP_T read the stage carries beside it, and the relationship's properties through
CY_RPROPS_MAP_T; the canonical ``(a)-[r:R]->(b)``, the mirror ``(b)<-[r:R]-(a)`` and the undirected ``(a)-[r:R]-(b)``
(a UNION row, walked either way) read the same row. The leaves are stored as a 4.9.0 writer leaves them: the JSON ``typed_kinds.rel_stored`` writes
and the row marker ``typed_kinds.rel_marker`` names, set through Graph.KG.TypedStore.SetQualJson. Expected answers are
the values written.
"""

from __future__ import annotations

import json
import math
import uuid

import pytest

from iris_vector_graph import typed_kinds

pytestmark = pytest.mark.requires_database

VALUES = {"t": "true", "n": "0.95", "i": "1", "l": "[1, 2]", "b": True, "f": 0.5, "k": 7, "x": [1, 2], "s": "plain"}
FLOATS = {"inf": math.inf}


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
    tag = f"ds266r_{uuid.uuid4().hex[:8]}_"
    a, b = tag + "a", tag + "b"
    assert eng.create_node(a, labels=["DS266R"])
    assert eng.create_node(b, labels=["DS266R"])
    leaves = {k: typed_kinds.rel_stored(typed_kinds._kind_of(v), v) for k, v in {**VALUES, **FLOATS}.items()}
    qualifiers = "{" + ", ".join(f"{json.dumps(k)}: {leaf}" for k, leaf in leaves.items()) + "}"
    cur = eng.conn.cursor()
    cur.execute(
        "INSERT INTO Graph_KG.rdf_edges (s, p, o_id, qualifiers) VALUES (?, ?, ?, ?)", [a, "DS266RR", b, qualifiers]
    )
    marks = {k: m for k, v in {**VALUES, **FLOATS}.items() if (m := typed_kinds.rel_marker(typed_kinds._kind_of(v), v))}
    eng._iris_obj().classMethodValue("Graph.KG.TypedStore", "SetQualJson", "", a, "DS266RR", b, 0, json.dumps(marks))
    eng.conn.commit()
    return a, b


def _rows(eng, query, a):
    res = eng.execute_cypher(query, {"a": a})
    assert not res.error, res.error
    return res.rows


FORMS = {
    "props": "RETURN " + ", ".join(f"r.{k}" for k in VALUES) + ", r.inf",
    "properties": "RETURN properties(r)",
    "collect": "RETURN collect(r.t), collect(r.n)",
    "with": "WITH r.t AS t, r.n AS n, r.f AS f RETURN t, n, f",
    "with_rel": "WITH r RETURN r.t, r.n, r.f, properties(r).i",
    "list_map": "RETURN [r.t, r.k], {n: r.n, b: r.b}",
}
WANT = {
    "props": [list(VALUES.values()) + [math.inf]],
    "properties": [[{**VALUES, **FLOATS}]],
    "collect": [[["true"], ["0.95"]]],
    "with": [["true", "0.95", 0.5]],
    "with_rel": [["true", "0.95", 0.5, "1"]],
    "list_map": [[["true", 7], {"n": "0.95", "b": True}]],
}


@pytest.mark.parametrize("form", sorted(FORMS))
def test_a_typed_relationship_read_is_the_same_both_ways_and_the_value_written(eng, pair, form):
    a, _b = pair
    canonical = _rows(eng, "MATCH (a {node_id: $a})-[r:DS266RR]->(b) " + FORMS[form], a)
    mirror = _rows(eng, "MATCH (b)<-[r:DS266RR]-(a {node_id: $a}) " + FORMS[form], a)
    undirected = _rows(eng, "MATCH (a {node_id: $a})-[r:DS266RR]-(b) " + FORMS[form], a)
    assert canonical == mirror == undirected, f"direction asymmetry: {canonical} vs {mirror} vs {undirected}"
    assert canonical == WANT[form]
    flat, want = _flat(canonical[0]), _flat(WANT[form][0])
    assert [type(v) for v in flat] == [type(v) for v in want]


def _flat(row):
    """Every scalar of a row, lists and maps opened, for a type comparison (1 == 1.0 == True in Python)."""
    out = []
    for v in row:
        if isinstance(v, dict):
            out += _flat(list(v.values()))
        elif isinstance(v, list):
            out += _flat(v)
        else:
            out.append(v)
    return out


def test_the_whole_relationship_is_the_same_both_ways_and_holds_the_values_written(eng, pair):
    a, _b = pair
    canonical = eng.execute_cypher("MATCH (a {node_id: $a})-[r:DS266RR]->(b) RETURN r", {"a": a})
    mirror = eng.execute_cypher("MATCH (b)<-[r:DS266RR]-(a {node_id: $a}) RETURN r", {"a": a})
    undirected = eng.execute_cypher("MATCH (a {node_id: $a})-[r:DS266RR]-(b) RETURN r", {"a": a})
    assert not canonical.error and not mirror.error and not undirected.error
    assert canonical.rows == mirror.rows == undirected.rows
    rel = canonical.rows[0][0]
    props = (rel if isinstance(rel, dict) else json.loads(rel))["props"]
    assert {k: props[k] for k in VALUES} == VALUES and props["inf"] == math.inf


#: a walk's relationships as IRIS reads them again (JSON_TABLE over the path): the infinity is its stored text, since
#: IRIS's JSON has no infinity (TypedProps.RelJson; docs/KNOWN_ISSUES.md, NaN in a list)
WALKED = {**VALUES, "inf": "INF"}
#: variable-length reads (CY_VLP_PATHS_T, and CY_VLP_CHAIN_T for a path of named relationships), each form's
#: answer for the pair's one relationship
VLP_FORMS = {
    "properties": ("p = ", "", "RETURN [x IN relationships(p) | properties(x)]", [[[WALKED]]]),
    "leaf": ("p = ", "", "RETURN [x IN relationships(p) | x.t], [x IN relationships(p) | x.n]", [[["true"], ["0.95"]]]),
    "named": ("", "rs", "RETURN [x IN rs | properties(x)]", [[[WALKED]]]),
}


@pytest.mark.parametrize("form", sorted(VLP_FORMS))
def test_a_variable_length_read_is_the_same_both_ways_and_the_value_written(eng, pair, form):
    a, _b = pair
    path, var, ret, want = VLP_FORMS[form]
    hop = f"[{var}:DS266RR*1..1]"
    canonical = _rows(eng, f"MATCH {path}(a {{node_id: $a}})-{hop}->(b) " + ret, a)
    mirror = _rows(eng, f"MATCH {path}(b)<-{hop}-(a {{node_id: $a}}) " + ret, a)
    undirected = _rows(eng, f"MATCH {path}(a {{node_id: $a}})-{hop}-(b) " + ret, a)
    assert canonical == mirror == undirected, f"direction asymmetry: {canonical} vs {mirror} vs {undirected}"
    if form != "leaf":
        # a comprehension of maps lists each map's JSON text as a string, typed or not (JSON_ARRAYAGG of the text;
        # outside spec 266, in the findings): read here so the leaves the walk typed are compared
        canonical = [[[json.loads(m) if isinstance(m, str) else m for m in col] for col in row] for row in canonical]
    assert canonical == want
    assert [type(v) for v in _flat(canonical[0])] == [type(v) for v in _flat(want[0])]
