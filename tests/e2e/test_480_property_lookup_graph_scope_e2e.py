"""4.8.0, live: a property lookup reads one graph, and the schema procedures report each property's stored type from
the graph in force.

Known answers, by hand. Two graphs each hold a node `shared` with different property values: the default graph's is
`{kind: 'dflt', color: 'red'}`, graph `T480LxA`'s `{kind: 'named', color: 'blue'}`. `only-d` is in the default graph
alone, `only-a` in `T480LxA` alone, both `{kind: ...}` of their graph. A lookup in a graph answers that graph's nodes with
that graph's properties: release-4.8.0 at 9e614038 answered `get_nodes_by_property('color', 'blue')` (default graph)
with the default graph's `shared`, `color: 'red'`, and `get_node_ids_by_property('kind')` with the ids of both graphs.

For the types, a node `ty` labelled T480Ty in each graph. Default graph: i=7, f=2.5, b=true, s='x', l=['a', 'b'], dd='d'.
Graph `T480LxT`: i='seven', f=3, b=true, s='y', l=[1, 2], nn='n'. Each property reads back as Python's int, float, bool,
str, list (get_node answers them so), so its Neo4j type is Long, Double, Boolean, String, StringArray / LongArray.
`id` is a String in both (create_node stores it).
"""

from __future__ import annotations

import pytest

from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

GA, GT = "T480LxA", "T480LxT"
LABEL, TY = "T480Lx", "T480Ty"
CALL = "CALL db.schema.nodeTypeProperties() YIELD nodeType, nodeLabels, propertyName, propertyTypes, mandatory"

DEFAULT_TYPES = {"id": ("String",), "i": ("Long",), "f": ("Double",), "b": ("Boolean",), "s": ("String",),
                 "l": ("StringArray",), "dd": ("String",)}
NAMED_TYPES = {"id": ("String",), "i": ("String",), "f": ("Long",), "b": ("Boolean",), "s": ("String",),
               "l": ("LongArray",), "nn": ("String",)}


def _clear(e):
    for g in ("", GA, GT):
        ns463.rows(e, f"USE GRAPH '{g}' MATCH (n) WHERE n:{LABEL} OR n:{TY} DETACH DELETE n")


@pytest.fixture(scope="module")
def engines():
    conn = ns463.connect()
    engs = ns463.engines(conn)
    e = engs["sql"]
    _clear(e)
    conn.commit()
    assert e.create_node("shared", [LABEL], {"kind": "dflt", "color": "red"})
    assert e.create_node("only-d", [LABEL], {"kind": "dflt"})
    assert e.create_node("shared", [LABEL], {"kind": "named", "color": "blue"}, graph=GA)
    assert e.create_node("only-a", [LABEL], {"kind": "named"}, graph=GA)
    assert e.create_node("ty", [TY], {"i": 7, "f": 2.5, "b": True, "s": "x", "l": ["a", "b"], "dd": "d"})
    assert e.create_node("ty", [TY], {"i": "seven", "f": 3, "b": True, "s": "y", "l": [1, 2], "nn": "n"}, graph=GT)
    conn.commit()
    yield engs
    _clear(e)
    conn.commit()
    conn.close()


def _props(node):
    return {k: v for k, v in node.items() if k not in ("labels", "p_id")}


# ---------------------------------------------------------------------------
# Fix 1: get_node_ids_by_property / get_nodes_by_property
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("graph", [None, ""], ids=["omitted", "empty"])
def test_ids_by_property_default_graph(engines, graph):
    assert sorted(engines["sql"].get_node_ids_by_property("kind", graph=graph)) == ["only-d", "shared"]


def test_ids_by_property_named_graph(engines):
    assert sorted(engines["sql"].get_node_ids_by_property("kind", graph=GA)) == ["only-a", "shared"]


@pytest.mark.parametrize("graph, val, want", [
    (None, "dflt", ["only-d", "shared"]),
    (None, "named", []),
    (GA, "named", ["only-a", "shared"]),
    (GA, "dflt", []),
])
def test_ids_by_property_and_value(engines, graph, val, want):
    assert sorted(engines["sql"].get_node_ids_by_property("kind", val=val, graph=graph)) == want


@pytest.mark.parametrize("graph, pool", [(None, {"only-d", "shared"}), (GA, {"only-a", "shared"})])
def test_ids_by_property_with_a_limit(engines, graph, pool):
    got = engines["sql"].get_node_ids_by_property("kind", limit=1, graph=graph)
    assert len(got) == 1 and set(got) <= pool


def test_nodes_by_property_default_graph(engines):
    nodes = engines["sql"].get_nodes_by_property("color", graph=None)
    assert [_props(n) for n in nodes] == [{"id": "shared", "kind": "dflt", "color": "red"}]


def test_nodes_by_property_named_graph(engines):
    nodes = engines["sql"].get_nodes_by_property("color", graph=GA)
    assert [_props(n) for n in nodes] == [{"id": "shared", "kind": "named", "color": "blue"}]


@pytest.mark.parametrize("graph, val, want", [
    (None, "blue", []),          # 9e614038: the default graph's `shared`, color red
    (GA, "blue", [{"id": "shared", "kind": "named", "color": "blue"}]),
    (GA, "red", []),
    (None, "red", [{"id": "shared", "kind": "dflt", "color": "red"}]),
])
def test_nodes_by_property_and_value(engines, graph, val, want):
    assert [_props(n) for n in engines["sql"].get_nodes_by_property("color", val=val, graph=graph)] == want


def test_nodes_by_property_key_only_each_graph_its_own(engines):
    e = engines["sql"]
    got_a = sorted((n["id"], n["kind"]) for n in e.get_nodes_by_property("kind", graph=GA))
    got_d = sorted((n["id"], n["kind"]) for n in e.get_nodes_by_property("kind"))
    assert got_a == [("only-a", "named"), ("shared", "named")]
    assert got_d == [("only-d", "dflt"), ("shared", "dflt")]


def test_a_graph_name_that_cannot_be_one_raises(engines):
    with pytest.raises(ValueError):
        engines["sql"].get_nodes_by_property("kind", graph="0")


# ---------------------------------------------------------------------------
# Fix 2: db.schema.nodeTypeProperties and get_schema_visualization
# ---------------------------------------------------------------------------


def _types(e, use):
    rows = [dict(zip(r.columns, row)) for r in [e.execute_cypher(use + CALL, {}, raise_on_error=True)]
            for row in r.rows]
    got = {r["propertyName"]: tuple(r["propertyTypes"]) for r in rows if r["nodeType"] == f":`{TY}`"}
    assert all(r["nodeLabels"] == [TY] and r["mandatory"] is False for r in rows if r["nodeType"] == f":`{TY}`")
    return got


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_node_type_properties_default_graph(engines, route):
    assert _types(engines[route], "USE GRAPH '' ") == DEFAULT_TYPES


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_node_type_properties_named_graph(engines, route):
    assert _types(engines[route], f"USE GRAPH '{GT}' ") == NAMED_TYPES


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_node_type_properties_without_use_graph_is_the_union(engines, route):
    want = {k: tuple(sorted(set(DEFAULT_TYPES.get(k, ())) | set(NAMED_TYPES.get(k, ()))))
            for k in set(DEFAULT_TYPES) | set(NAMED_TYPES)}
    assert want["i"] == ("Long", "String") and want["l"] == ("LongArray", "StringArray")
    assert _types(engines[route], "") == want


def test_visualization_reads_one_graph_per_sample_with_its_types(engines):
    """The label's properties are one sampled node's, in that node's graph: either graph's set, never a mix."""
    viz = engines["sql"].get_schema_visualization()
    [node] = [n for n in viz["nodes"] if n["name"] == TY]
    got = {p["name"]: p["type"] for p in node["properties"]}
    assert got in ({k: v[0] for k, v in DEFAULT_TYPES.items()}, {k: v[0] for k, v in NAMED_TYPES.items()}), got


# ---------------------------------------------------------------------------
# The siblings: get_node_ids_by_label / get_nodes_by_label, apoc.meta.data / apoc.meta.schema
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("graph", [None, ""], ids=["omitted", "empty"])
def test_ids_by_label_default_graph(engines, graph):
    assert sorted(engines["sql"].get_node_ids_by_label(LABEL, graph=graph)) == ["only-d", "shared"]


def test_ids_by_label_named_graph(engines):
    assert sorted(engines["sql"].get_node_ids_by_label(LABEL, graph=GA)) == ["only-a", "shared"]


@pytest.mark.parametrize("graph, want", [
    # 9e614038: ids of both graphs, read from the default graph: `shared` twice, both red, and only-a dropped
    (None, [{"id": "only-d", "kind": "dflt"}, {"id": "shared", "kind": "dflt", "color": "red"}]),
    (GA, [{"id": "only-a", "kind": "named"}, {"id": "shared", "kind": "named", "color": "blue"}]),
], ids=["default", "named"])
def test_nodes_by_label_each_graph_its_own(engines, graph, want):
    got = sorted((_props(n) for n in engines["sql"].get_nodes_by_label(LABEL, graph=graph)), key=lambda p: p["id"])
    assert got == want


def test_a_label_lookup_in_a_graph_that_cannot_be_one_raises(engines):
    with pytest.raises(ValueError):
        engines["sql"].get_nodes_by_label(LABEL, graph="0")


APOC = {"INTEGER": ("Long",), "FLOAT": ("Double",), "BOOLEAN": ("Boolean",), "STRING": ("String",)}


def _apoc_names(types):
    return {k: next((a for a, v in APOC.items() if v == t), "LIST" if t[0].endswith("Array") else None)
            for k, t in types.items()}


def _meta(e, use):
    r = e.execute_cypher(use + "CALL apoc.meta.data() YIELD label, property, type, elementType, unique, index, existence",
                         {}, raise_on_error=True)
    rows = [dict(zip(r.columns, row)) for row in r.rows]
    return {row["property"]: row["type"] for row in rows if row["label"] == TY}


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("use, want", [
    ("USE GRAPH '' ", _apoc_names(DEFAULT_TYPES)),
    (f"USE GRAPH '{GT}' ", _apoc_names(NAMED_TYPES)),
    # every graph: i (Long / String) and f (Double / Long) disagree, l is a list in both
    ("", {**_apoc_names(DEFAULT_TYPES), **_apoc_names(NAMED_TYPES), "i": "ANY", "f": "ANY"}),
], ids=["default", "named", "all-graphs"])
def test_apoc_meta_data_types_of_the_graph_in_force(engines, route, use, want):
    assert want["i"] in ("INTEGER", "STRING", "ANY") and want["l"] == "LIST"
    assert _meta(engines[route], use) == want


def test_apoc_meta_schema_reads_the_graph_in_force(engines):
    r = engines["sql"].execute_cypher(f"USE GRAPH '{GT}' CALL apoc.meta.schema() YIELD value", {}, raise_on_error=True)
    value = r.rows[0][0]
    assert {k: v["type"] for k, v in value[TY]["properties"].items()} == _apoc_names(NAMED_TYPES)
    assert LABEL not in value  # T480Lx is in the default graph and T480LxA only
