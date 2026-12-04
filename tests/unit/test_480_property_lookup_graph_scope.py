"""4.8.0: property lookups read one graph, and the schema procedure reports each property's stored type.

Found by a LlamaIndex property-graph-store adapter that keeps each index in a named graph. `get_node_ids_by_property`
scanned `rdf_props` in every graph, and `get_nodes_by_property` hydrated those ids from the default graph, so a named
graph's match came back as the default graph's node of the same id (its properties, not the match's), or was dropped
when the default graph had no such node. `CALL db.schema.nodeTypeProperties()` answered `["String"]` for every
property, and read its sample node's properties with `WHERE s = ?` in every graph.

The rule a lookup follows is `get_nodes`' and `count_nodes`': `graph` omitted, None or `""` is the default graph, and a
name that cannot be a graph raises ValueError before anything is read. The live answers, two graphs holding a node of
the same id with different properties, are in tests/e2e/test_480_property_lookup_graph_scope_e2e.py.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from iris_vector_graph.engine import IRISGraphEngine
from iris_vector_graph.prop_values import read_node_value, schema_type_name


class RowsCursor:
    """A cursor answering each statement with the rows of the first rule whose text it contains, and recording every
    (sql, params) it ran."""

    def __init__(self, rules, log):
        self.rules, self.log, self.rows = rules, log, []
        self.description = [("c",)]

    def execute(self, sql, params=None):
        self.log.append((sql, list(params or [])))
        self.rows = next((list(rows(params) if callable(rows) else rows) for text, rows in self.rules if text in sql), [])

    def fetchall(self):
        return list(self.rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def close(self):
        pass


def _engine(rules=()):
    conn = MagicMock()
    conn.iris = None
    conn._connection = conn
    eng = IRISGraphEngine(conn)
    log: list = []
    conn.cursor.side_effect = lambda *a, **k: RowsCursor(list(rules), log)
    return eng, log


def _props_rows(by_graph):
    """An rdf_props scan's answer: the subjects of the graph bound last (the statement's graph_id parameter)."""
    return lambda params: [(s,) for s in by_graph.get(params[-1], [])]


# ---------------------------------------------------------------------------
# Fix 1: get_node_ids_by_property / get_nodes_by_property take graph=
# ---------------------------------------------------------------------------

BY_GRAPH = {"": ["shared", "only-default"], "llx": ["shared", "only-llx"]}


@pytest.mark.parametrize("graph, want", [
    (None, ["shared", "only-default"]),
    ("", ["shared", "only-default"]),
    ("llx", ["shared", "only-llx"]),
], ids=["omitted", "empty", "named"])
def test_ids_by_property_read_the_graph_asked_for(graph, want):
    eng, log = _engine([("rdf_props", _props_rows(BY_GRAPH))])
    assert eng.get_node_ids_by_property("kind", graph=graph) == want
    [(sql, params)] = log
    assert "graph_id = ?" in sql
    assert params == ["kind", "" if graph is None else graph]


def test_ids_by_property_with_a_value_and_a_limit_read_one_graph():
    eng, log = _engine([("rdf_props", _props_rows(BY_GRAPH))])
    assert eng.get_node_ids_by_property("kind", val="named", limit=1, graph="llx") == ["shared", "only-llx"]
    [(sql, params)] = log
    assert "TOP 1 " in sql and "val = ?" in sql and "graph_id = ?" in sql
    assert params == ["kind", "named", "llx"]


@pytest.mark.parametrize("bad", ["0", "a\tb", 7])
def test_a_name_that_cannot_be_a_graph_raises_before_reading(bad):
    eng, log = _engine()
    with pytest.raises(ValueError):
        eng.get_node_ids_by_property("kind", graph=bad)
    with pytest.raises(ValueError):
        eng.get_nodes_by_property("kind", graph=bad)
    assert log == []


@pytest.mark.parametrize("graph", [None, "", "llx"], ids=["omitted", "empty", "named"])
def test_nodes_by_property_hydrate_from_the_graph_they_matched_in(graph):
    """Every statement the call runs, the scan and get_nodes' reads, binds the one graph."""
    gid = "" if graph is None else graph
    eng, log = _engine([
        ("rdf_props", lambda params: (
            [(s,) for s in BY_GRAPH[params[-1]]] if '"key" = ?' in log[-1][0]
            else [(s, "kind", f"{params[0] or 'default'}-{s}") for s in BY_GRAPH[params[0]]])),
        ("rdf_labels", lambda params: [(s, "T") for s in BY_GRAPH[params[0]]]),
    ])
    nodes = eng.get_nodes_by_property("kind", graph=graph)
    assert [(n["id"], n["kind"]) for n in nodes] == [(s, f"{gid or 'default'}-{s}") for s in BY_GRAPH[gid]]
    graph_params = [params[-1] if '"key" = ?' in sql else params[0] for sql, params in log]
    assert graph_params and set(graph_params) == {gid}, log


def test_nodes_by_property_with_no_match_reads_nothing_more():
    eng, log = _engine()
    assert eng.get_nodes_by_property("kind", val="none", graph="llx") == []
    assert len(log) == 1


# ---------------------------------------------------------------------------
# Fix 2: the type a schema procedure reports for a stored value
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("stored, want", [
    ("\x01N7", "Long"),                 # an int a write stored as a number (CY_TYPED's mark)
    ("\x01D2.5", "Double"),             # a float
    ("\x01N2.5", "Double"),             # a decimal with a fraction
    ("true", "Boolean"),
    ("false", "Boolean"),
    ("x", "String"),
    ("7", "String"),                    # a number's text: reads answer the string '7'
    ('["a", "b"]', "StringArray"),
    ("[1, 2]", "LongArray"),
    ("[1.5, 2.5]", "DoubleArray"),
    ("[true, false]", "BooleanArray"),
    ("[1, 2.5]", "List"),               # mixed elements: no Neo4j array type holds them
    ("[]", "List"),
    ('{"a": 1}', "Map"),
])
def test_a_stored_value_reports_the_type_a_read_answers(stored, want):
    assert schema_type_name(read_node_value(stored)) == want


def test_a_missing_value_has_no_type():
    assert schema_type_name(None) is None


# the label scan, the sample of each (graph, label) and the sample's properties, by graph
LABEL_ROWS = {None: [("", "T"), ("g1", "T")], "": [("", "T")], "g1": [("g1", "T")]}
SAMPLE = {"": ["t1"], "g1": ["t1"]}
PROPS = {
    "": [("t1", "i", "\x01N7"), ("t1", "f", "\x01D2.5"), ("t1", "b", "true"), ("t1", "s", "x"),
         ("t1", "l", '["a", "b"]')],
    "g1": [("t1", "i", "seven"), ("t1", "f", "\x01N3"), ("t1", "b", "true"), ("t1", "s", "y"), ("t1", "l", "[1, 2]")],
}


def _schema_rules():
    def labels(params):
        return LABEL_ROWS[params[0] if params else None]

    return [
        ("DISTINCT graph_id, label", labels),
        ("TOP 50 s FROM", lambda params: [(s,) for s in SAMPLE[params[0]]]),
        ("CY_TYPED(val)", lambda params: PROPS[params[0]]),
    ]


def _types(eng, query):
    r = eng.execute_cypher(query, {}, raise_on_error=True)
    assert not r.error, r.error
    rows = [dict(zip(r.columns, row)) for row in r.rows]
    return {row["propertyName"]: tuple(row["propertyTypes"]) for row in rows if row["nodeType"] == ":`T`"}


@pytest.mark.parametrize("use, want", [
    ("USE GRAPH '' ", {"i": ("Long",), "f": ("Double",), "b": ("Boolean",), "s": ("String",), "l": ("StringArray",)}),
    ("USE GRAPH 'g1' ", {"i": ("String",), "f": ("Long",), "b": ("Boolean",), "s": ("String",), "l": ("LongArray",)}),
    # without USE GRAPH, the union of each graph's own answer
    ("", {"i": ("Long", "String"), "f": ("Double", "Long"), "b": ("Boolean",), "s": ("String",),
          "l": ("LongArray", "StringArray")}),
], ids=["default", "named", "all-graphs"])
def test_node_type_properties_reports_the_sampled_types_of_the_graph_in_force(use, want):
    eng, log = _engine(_schema_rules())
    got = _types(eng, use + "CALL db.schema.nodeTypeProperties() "
                       "YIELD nodeType, nodeLabels, propertyName, propertyTypes, mandatory")
    assert got == want
    # every read after the label scan names the graph it reads, and only the graphs in force
    in_force = {"USE GRAPH '' ": {""}, "USE GRAPH 'g1' ": {"g1"}, "": {"", "g1"}}[use]
    sample_reads = [params for sql, params in log if "TOP 50 s FROM" in sql or "CY_TYPED(val)" in sql]
    assert sample_reads and {p[0] for p in sample_reads} == in_force
    assert all("graph_id = ?" in sql for sql, _ in log if "TOP 50 s FROM" in sql or "CY_TYPED(val)" in sql)


def test_node_type_properties_with_a_graph_that_cannot_be_one_raises():
    eng, _ = _engine()
    with pytest.raises(Exception, match="0"):
        eng.execute_cypher("USE GRAPH '0' CALL db.schema.nodeTypeProperties() YIELD propertyName", {},
                           raise_on_error=True)


# ---------------------------------------------------------------------------
# The siblings: get_node_ids_by_label / get_nodes_by_label take graph=; apoc.meta.data types and scopes its sample
# ---------------------------------------------------------------------------

LABELLED = {"": ["shared", "only-default"], "llx": ["shared", "only-llx"]}


@pytest.mark.parametrize("graph, want", [
    (None, ["shared", "only-default"]),
    ("", ["shared", "only-default"]),
    ("llx", ["shared", "only-llx"]),
], ids=["omitted", "empty", "named"])
def test_ids_by_label_read_the_graph_asked_for(graph, want):
    eng, log = _engine([("rdf_labels", lambda params: [(s,) for s in LABELLED[params[-1]]])])
    assert eng.get_node_ids_by_label("T", graph=graph) == want
    [(sql, params)] = log
    # both spellings of the default graph ('' and NULL), as the guard in test_graph_index_key_helper requires
    assert "COALESCE(graph_id, '') = COALESCE(?, '')" in sql
    assert params == ["T", "" if graph is None else graph]


@pytest.mark.parametrize("graph", [None, "", "llx"], ids=["omitted", "empty", "named"])
def test_nodes_by_label_hydrate_from_the_graph_they_matched_in(graph):
    gid = "" if graph is None else graph
    eng, log = _engine([
        ("rdf_labels", lambda params: (
            [(s,) for s in LABELLED[params[-1]]] if "label = ?" in log[-1][0]
            else [(s, "T") for s in LABELLED[params[0]]])),
        ("rdf_props", lambda params: [(s, "kind", f"{params[0] or 'default'}-{s}") for s in LABELLED[params[0]]]),
    ])
    nodes = eng.get_nodes_by_label("T", graph=graph)
    assert [(n["id"], n["kind"]) for n in nodes] == [(s, f"{gid or 'default'}-{s}") for s in LABELLED[gid]]
    graph_params = [params[-1] if "label = ?" in sql else params[0] for sql, params in log]
    assert graph_params and set(graph_params) == {gid}, log


@pytest.mark.parametrize("bad", ["0", "a\tb", 7])
def test_a_label_lookup_in_a_graph_that_cannot_be_one_raises_before_reading(bad):
    eng, log = _engine()
    with pytest.raises(ValueError):
        eng.get_node_ids_by_label("T", graph=bad)
    with pytest.raises(ValueError):
        eng.get_nodes_by_label("T", graph=bad)
    assert log == []


def _meta(eng, query):
    r = eng.execute_cypher(query, {}, raise_on_error=True)
    assert not r.error, r.error
    rows = [dict(zip(r.columns, row)) for row in r.rows]
    return {row["property"]: row["type"] for row in rows if row["label"] == "T"}, rows


@pytest.mark.parametrize("use, want", [
    ("USE GRAPH '' ", {"i": "INTEGER", "f": "FLOAT", "b": "BOOLEAN", "s": "STRING", "l": "LIST"}),
    ("USE GRAPH 'g1' ", {"i": "STRING", "f": "INTEGER", "b": "BOOLEAN", "s": "STRING", "l": "LIST"}),
    # without USE GRAPH, every graph: a key whose sampled values disagree is ANY
    ("", {"i": "ANY", "f": "ANY", "b": "BOOLEAN", "s": "STRING", "l": "LIST"}),
], ids=["default", "named", "all-graphs"])
def test_apoc_meta_data_reports_the_sampled_types_of_the_graph_in_force(use, want):
    rules = _schema_rules() + [("DISTINCT p FROM", lambda params: [("R",)])]
    eng, log = _engine(rules)
    got, rows = _meta(eng, use + "CALL apoc.meta.data() YIELD label, property, type, elementType, unique, index, existence")
    assert got == want
    assert [r for r in rows if r["label"] == "R"] == [
        {"label": "R", "property": None, "type": "RELATIONSHIP", "elementType": "relationship", "unique": False,
         "index": False, "existence": False}]
    in_force = {"USE GRAPH '' ": {""}, "USE GRAPH 'g1' ": {"g1"}, "": {"", "g1"}}[use]
    sample_reads = [params for sql, params in log if "TOP 50 s FROM" in sql or "CY_TYPED(val)" in sql]
    assert sample_reads and {p[0] for p in sample_reads} == in_force
    # the relationship types of the graph in force too
    [(rel_sql, rel_params)] = [(sql, params) for sql, params in log if "DISTINCT p FROM" in sql]
    assert rel_params == ([] if not use else [use.split("'")[1]])
    assert ("graph_id = ?" in rel_sql) == bool(use)


def test_apoc_meta_schema_reads_the_graph_in_force():
    rules = _schema_rules() + [("DISTINCT p FROM", lambda params: [])]
    eng, _ = _engine(rules)
    r = eng.execute_cypher("USE GRAPH 'g1' CALL apoc.meta.schema() YIELD value", {}, raise_on_error=True)
    props = r.rows[0][0]["T"]["properties"]
    assert {k: v["type"] for k, v in props.items()} == {
        "i": "STRING", "f": "INTEGER", "b": "BOOLEAN", "s": "STRING", "l": "LIST"}


@pytest.mark.parametrize("name, want", [
    ("Long", "INTEGER"), ("Double", "FLOAT"), ("Boolean", "BOOLEAN"), ("String", "STRING"), ("Map", "MAP"),
    ("StringArray", "LIST"), ("LongArray", "LIST"), ("List", "LIST"),
])
def test_the_apoc_name_of_each_type(name, want):
    from iris_vector_graph.prop_values import apoc_type_name

    assert apoc_type_name({name}) == want


def test_the_apoc_name_of_disagreeing_types_is_any():
    from iris_vector_graph.prop_values import apoc_type_name

    assert apoc_type_name({"Long", "String"}) == "ANY"
    assert apoc_type_name({"LongArray", "StringArray"}) == "LIST"  # both lists
