"""Spec 266 T021 (US1): every node writer of inventory 1a (N1-N24) stores a string that spells another kind with the
marker "S" and its bytes unchanged, and writes when only the kind changes (FR-003). N25 writes nothing.

Each case writes every string kind of T002 (tests/fixtures/typed_values.py, the ``str_*`` cases) as one property of a
node, ``p_<case id>``, and reads back what is stored: the bytes by plain SQL, and the marker from the global itself
(tests/e2e/helpers/typed_markers.py). The expected marker is ``typed_kinds.node_marker``'s (data-model.md: a node
string gets "S" exactly when 4.8.0 would read its bytes as another kind or value, or it begins with ``$Char(1)``), and
the expected bytes ``typed_kinds.node_stored``'s.

FR-003 takes two forms. A writer that replaces a value (``store_node``, ``Prop_SetT``) writes the same text as another
kind over the old one: ``True`` over ``'true'`` drops the marker, ``'true'`` over ``True`` sets it, ``30`` over ``'30'``
stores the integer. A writer that only inserts kills any marker already at a key it inserts (contracts/storage.md,
Lifecycle), so a boolean ``true`` written where a stale "S" marker sits reads as the boolean.

The writers other tasks make typed (Cypher, the ledger, restore) are strict xfails naming their task; the ledger and
restore cases do not run here, because they change state the other files of the namespace share.

Needs the scratch namespace named by ``IVG_NAMESPACE`` (the gate's RAG namespace), with this checkout's classes deployed
and ``initialize_schema()`` run.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from iris_vector_graph import typed_kinds
from tests.e2e import ns460alt as alt
from tests.e2e.helpers import typed_markers as tm
from tests.e2e.helpers.typed_world import TypedWorld
from tests.fixtures.typed_values import CASES

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v266w_"
G = "g266w"
GRAPHS = pytest.mark.parametrize("graph", ["", G], ids=["default", "named"])
#: The string kinds of T002, as properties of one node.
STRINGS = {f"p_{c.id}": c.value for c in CASES if c.id.startswith("str_")}
#: The strings a node id can be (an id row's value is the id): no empty or control-character id.
ID_STRINGS = {k: v for k, v in STRINGS.items() if v and v[0] not in "\x00\x01"}
#: Where a writer's own files go (never /tmp)
SCRATCH = Path.home() / ".cache" / "ivg-bench" / "spec-266" / "us1-writers"

T027 = pytest.mark.xfail(strict=True, reason="T027: Cypher node writes call the typed names and stage markers")
LEDGER = pytest.mark.xfail(strict=True, run=False, reason="US4 T050/T051 test the ledger's writers; T054 types them "
                                                          "(not run here: the ledger changes the shared namespace)")


def expected(values: dict) -> dict:
    """{key: (stored bytes as the driver reads them, marker)} a typed writer leaves for string values. IRIS stores ''
    and the one-character "\\x00" both as $Char(0), which the driver reads as ''; the marker tells them apart."""
    return {k: (_read(typed_kinds.node_stored("string", v)), typed_kinds.node_marker("string", v))
            for k, v in values.items()}


def _read(stored_bytes):
    return "" if stored_bytes == "\x00" else stored_bytes


def stored(w, s: str, keys, graph: str = "") -> dict:
    """{key: (bytes, marker)} of node `s`'s properties `keys` in `graph`."""
    rows = dict(w.sql(f'SELECT "key", val FROM {w.t("rdf_props")} WHERE s = ? AND COALESCE(graph_id, \'\') = ?',
                      [s, graph]))
    return {k: (rows.get(k, "<no row>"), tm.prop_marker(w.native, graph, s, k)) for k in keys}


def stale(w, graph: str, s: str, key: str = "p_bool") -> None:
    """A marker a row that went without its trigger left at (graph, s, key)."""
    w.call("SetProp", graph, s, key, "S")
    assert tm.prop_marker(w.native, graph, s, key) == "S"


def boolean_wins(w, graph: str, s: str, key: str = "p_bool") -> None:
    """A boolean true was written at a key that held a stale "S": it is stored 'true' with no marker."""
    assert stored(w, s, [key], graph) == {key: ("true", None)}


@pytest.fixture(scope="module")
def world():
    w = TypedWorld(P)
    _wipe_ids(w)
    w.wipe()
    yield w
    _wipe_ids(w)
    w.close()


@pytest.fixture()
def w(world):
    _wipe_ids(world)  # first: an edge between a T002 id and a prefixed node holds the prefixed node's row
    world.wipe()
    yield world
    _wipe_ids(world)
    world.wipe()


@pytest.fixture(scope="module")
def loader_engine(world):
    """An engine whose capabilities send bulk_create_nodes and bulk_ingest_edges to the classes (as setup's do)."""
    from iris_vector_graph import IRISGraphEngine
    from iris_vector_graph.capabilities import IRISCapabilities

    conn = alt.connect()
    eng = IRISGraphEngine(conn, namespace=alt.NS, schema_prefix=world.schema, embedding_dimension=alt.DIM)
    eng.capabilities = IRISCapabilities(objectscript_deployed=True)
    yield eng
    conn.close()


def _wipe_ids(w) -> None:
    """The nodes whose id is a T002 string (N5), in both graphs, and the prefix's reifications (N7)."""
    w.sql(f"DELETE FROM {w.t('rdf_reifications')} WHERE reifier_id LIKE ?", [P + "%"])
    ids = list(ID_STRINGS.values())
    marks = ", ".join("?" for _ in ids)
    for table, col in (("rdf_edges", "s"), ("rdf_edges", "o_id"), ("rdf_props", "s"), ("rdf_labels", "s"),
                       ("nodes", "node_id")):
        w.sql(f"DELETE FROM {w.t(table)} WHERE {col} IN ({marks}) AND graph_id IN ('', ?)", [*ids, G])
    for g in ("", G):
        for nid in ids:
            w.call("KillProp", g, nid, "id")


# --------------------------------------------------------------------------- the parity of the two marker rules


def test_the_objectscript_rule_marks_what_the_python_rule_marks(w):
    """Graph.KG.TypedStore.NodeMarker (the ObjectScript writers' rule, for an id) answers typed_kinds.node_marker."""
    for key, v in STRINGS.items():
        assert w.call("NodeMarker", v) == (typed_kinds.node_marker("string", v) or ""), key


# --------------------------------------------------------------------------- N1 create_node


@GRAPHS
def test_n1_create_node(w, graph):
    a = P + "a"
    assert w.engine.create_node(a, labels=["V266W"], properties=STRINGS, graph=graph or None)
    assert stored(w, a, STRINGS, graph) == expected(STRINGS)


@GRAPHS
def test_n1_create_node_kills_a_stale_marker_at_a_key_it_writes(w, graph):
    a = P + "a"
    stale(w, graph, a)
    assert w.engine.create_node(a, properties={"p_bool": True}, graph=graph or None)
    boolean_wins(w, graph, a)


# --------------------------------------------------------------------------- N2 store_node


@GRAPHS
def test_n2_store_node(w, graph):
    a = P + "a"
    assert w.engine.store_node(a, properties=STRINGS, graph=graph or None)
    assert stored(w, a, STRINGS, graph) == expected(STRINGS)


@GRAPHS
def test_n2_store_node_writes_when_only_the_kind_changes(w, graph):
    a = P + "a"
    g = graph or None
    w.engine.store_node(a, properties={"p": "true", "n": "30"}, graph=g)
    assert stored(w, a, ["p", "n"], graph) == {"p": ("true", "S"), "n": ("30", None)}
    w.engine.store_node(a, properties={"p": True, "n": 30}, graph=g)
    # the integer is stored as an IRIS integer, which the driver reads as 30 and CY_TYPED marks as a number
    assert stored(w, a, ["p", "n"], graph) == {"p": ("true", None), "n": (30, None)}
    rows = w.sql(f'SELECT {w.schema}.CY_TYPED(val) FROM {w.t("rdf_props")} WHERE s = ? AND "key" = ? '
                 "AND COALESCE(graph_id, '') = ?", [a, "n", graph])
    assert rows == [("\x01N30",)], rows
    w.engine.store_node(a, properties={"p": "true"}, graph=g)
    assert stored(w, a, ["p"], graph) == {"p": ("true", "S")}


# --------------------------------------------------------------------------- N3 bulk_create_nodes, the server path


def _no_fallback(caplog):
    assert not [r for r in caplog.records if "falling back to SQL path" in r.getMessage()], "the server route failed"


def test_n3_bulk_create_nodes_server_path(w, loader_engine, caplog):
    a = P + "a"
    with caplog.at_level(logging.WARNING):
        assert loader_engine.bulk_create_nodes([{"id": a, "labels": ["V266W"], "properties": STRINGS}]) == [a]
    _no_fallback(caplog)
    assert stored(w, a, STRINGS) == expected(STRINGS)


def test_n3_server_path_kills_a_stale_marker_at_a_key_it_writes(w, loader_engine, caplog):
    a = P + "a"
    stale(w, "", a)
    with caplog.at_level(logging.WARNING):
        loader_engine.bulk_create_nodes([{"id": a, "properties": {"p_bool": True}}])
    _no_fallback(caplog)
    boolean_wins(w, "", a)


# --------------------------------------------------------------------------- N4 bulk_create_nodes, the SQL path


@GRAPHS
def test_n4_bulk_create_nodes_sql_path(w, graph):
    a = P + "a"
    assert not w.engine._known_capabilities.objectscript_deployed  # a fresh engine takes the SQL path
    node = {"id": a, "labels": ["V266W"], "properties": STRINGS, **({"graph": graph} if graph else {})}
    assert w.engine.bulk_create_nodes([node]) == [a]
    assert stored(w, a, STRINGS, graph) == expected(STRINGS)


@GRAPHS
def test_n4_sql_path_kills_a_stale_marker_at_a_key_it_writes(w, graph):
    a = P + "a"
    stale(w, graph, a)
    w.engine.bulk_create_nodes([{"id": a, "properties": {"p_bool": True}, **({"graph": graph} if graph else {})}])
    boolean_wins(w, graph, a)


# --------------------------------------------------------------------------- N5 the endpoint id row


@GRAPHS
def test_n5_create_edge_endpoint_id_rows(w, graph):
    ids = list(ID_STRINGS.values())
    for s, o in zip(ids, ids[1:] + ids[:1]):
        w.engine.create_edge(s, "V266W_R", o, graph=graph or None)
    got = {k: stored(w, v, ["id"], graph)["id"] for k, v in ID_STRINGS.items()}
    assert got == expected(ID_STRINGS)


def test_n5_bulk_ingest_edges_server_path_endpoint_id_rows(w, loader_engine, caplog):
    """Graph.KG.EdgeScan.RegisterDefaultNode writes the id row of an endpoint the server loader creates."""
    ids = list(ID_STRINGS.values())
    with caplog.at_level(logging.WARNING):
        loader_engine.bulk_ingest_edges([(s, o, "V266W_R") for s, o in zip(ids, ids[1:] + ids[:1])])
    assert not [r for r in caplog.records if "falling back" in r.getMessage()], "the server route failed"
    got = {k: stored(w, v, ["id"])["id"] for k, v in ID_STRINGS.items()}
    assert got == expected(ID_STRINGS)


def test_n5_an_endpoint_id_row_kills_a_stale_marker(w):
    nid = ID_STRINGS["p_str_0_95"]  # an id 4.8.0 reads as itself: its row carries no marker
    stale(w, "", nid, "id")
    w.engine.create_edge(nid, "V266W_R", P + "o")
    assert stored(w, nid, ["id"]) == {"id": (nid, None)}


# --------------------------------------------------------------------------- N6 BulkLoader.load_nodes


@GRAPHS
def test_n6_bulk_loader_load_nodes(w, graph):
    from iris_vector_graph.bulk_loader import BulkLoader

    a = P + "a"
    loader = BulkLoader(w.conn, schema=w.schema, graph=graph or None)
    loader.load_nodes([(a, dict(STRINGS))], label_attr=None)
    loader.rebuild_all_indices()  # the load is %NOINDEX: an indexed read (and the wipe) sees its rows after this
    assert stored(w, a, STRINGS, graph) == expected(STRINGS)


@GRAPHS
def test_n6_bulk_loader_kills_a_stale_marker_at_a_key_it_writes(w, graph):
    from iris_vector_graph.bulk_loader import BulkLoader

    a = P + "a"
    stale(w, graph, a)
    loader = BulkLoader(w.conn, schema=w.schema, graph=graph or None)
    loader.load_nodes([(a, {"p_bool": True})], label_attr=None)
    loader.rebuild_all_indices()
    boolean_wins(w, graph, a)


# --------------------------------------------------------------------------- N7 reify_edge


def _edge_id(w, s, o) -> int:
    w.engine.create_edge(s, "V266W_R", o)
    rows = w.sql(f"SELECT edge_id FROM {w.t('rdf_edges')} WHERE s = ? AND p = 'V266W_R' AND o_id = ?", [s, o])
    assert len(rows) == 1, rows
    return int(rows[0][0])


def test_n7_reify_edge(w):
    r = P + "reif"
    assert w.engine.reify_edge(_edge_id(w, P + "a", P + "b"), reifier_id=r, props=STRINGS) == r
    assert stored(w, r, STRINGS) == expected(STRINGS)


def test_n7_reify_edge_kills_a_stale_marker_at_a_key_it_writes(w):
    r = P + "reif"
    stale(w, "", r)
    w.engine.reify_edge(_edge_id(w, P + "a", P + "b"), reifier_id=r, props={"p_bool": True})
    boolean_wins(w, "", r)


# --------------------------------------------------------------------------- N8 load_networkx


def test_n8_load_networkx(w):
    nx = pytest.importorskip("networkx", reason="networkx is in the dev extra")
    a = P + "a"
    g = nx.DiGraph()
    g.add_node(a, **STRINGS)
    w.engine.load_networkx(g, label_attr=None, auto_sync=False)
    assert stored(w, a, STRINGS) == expected(STRINGS)


# --------------------------------------------------------------------------- N9 import_rdf


#: import_rdf keeps a predicate's local name as the key (what follows '#'), and a subject IRI whole as the node id
RDF_NS = "http://example.org/v266w#"
RDF_SUBJECT = "urn:" + P + "a"


@GRAPHS
def test_n9_import_rdf(w, graph):
    SCRATCH.mkdir(parents=True, exist_ok=True)
    path = SCRATCH / f"n9-{graph or 'default'}.nt"
    a = RDF_SUBJECT
    # written by hand: rdflib's serializer leaves control characters raw, which its parser refuses. A JSON string is
    # an N-Triples literal for these values (\uXXXX, \" and \\ escapes).
    lines = [f"<{a}> <{RDF_NS}{k}> {json.dumps(v)} ." for k, v in STRINGS.items()]
    lines.append(f'<{a}> <{RDF_NS}p_bool> "true"^^<http://www.w3.org/2001/XMLSchema#boolean> .')
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        w.engine.import_rdf(str(path), format="nt", graph=graph or None)
    finally:
        path.unlink()
    try:
        assert stored(w, a, STRINGS, graph) == expected(STRINGS)
        assert stored(w, a, ["p_bool"], graph) == {"p_bool": ("true", None)}  # xsd:boolean is the boolean
    finally:
        _wipe_subject(w, a)


def _wipe_subject(w, s: str) -> None:
    """Node `s`'s rows and markers in both graphs (an id outside the prefix the wipe takes)."""
    for table, col in (("rdf_edges", "s"), ("rdf_props", "s"), ("rdf_labels", "s"), ("nodes", "node_id")):
        w.sql(f"DELETE FROM {w.t(table)} WHERE {col} = ?", [s])
    for g in ("", G):
        for k in (*STRINGS, "p_bool", "id"):
            w.call("KillProp", g, s, k)


# --------------------------------------------------------------------------- N10 import_graph_ndjson


@GRAPHS
def test_n10_import_graph_ndjson(w, graph):
    SCRATCH.mkdir(parents=True, exist_ok=True)
    path = SCRATCH / f"n10-{graph or 'default'}.ndjson"
    a = P + "a"
    path.write_text(json.dumps({"kind": "node", "id": a, "labels": ["V266W"], "properties": STRINGS}) + "\n",
                    encoding="utf-8")
    try:
        w.engine.import_graph_ndjson(str(path), graph=graph or None)
    finally:
        path.unlink()
    assert stored(w, a, STRINGS, graph) == expected(STRINGS)


# --------------------------------------------------------------------------- N11 restore_snapshot


@pytest.mark.xfail(strict=True, run=False, reason="T055 (export version 3) and T067 set markers from the file's kind "
                                                  "(not run here: a restore replaces the shared namespace's graph)")
def test_n11_restore_snapshot(w):
    raise AssertionError("not typed yet")


# --------------------------------------------------------------------------- N12 IRISGraphStore.write_nodes


def test_n12_store_write_nodes(w):
    a = P + "a"
    w.engine._store.write_nodes([{"id": a, "labels": ["V266W"], "properties": STRINGS}])
    assert stored(w, a, STRINGS) == expected(STRINGS)


def test_n12_store_write_nodes_kills_a_stale_marker_at_a_key_it_writes(w):
    a = P + "a"
    stale(w, "", a)
    w.engine._store.write_nodes([{"id": a, "properties": {"p_bool": True}}])
    boolean_wins(w, "", a)


# --------------------------------------------------------------------------- N13-N15 the ledger


@LEDGER
def test_n13_ledger_apply(w):
    raise AssertionError("not typed yet")


@LEDGER
def test_n14_ledger_post_commit_properties(w):
    raise AssertionError("not typed yet")


@LEDGER
def test_n15_ledger_as_of_scratch_namespace(w):
    raise AssertionError("not typed yet")


# --------------------------------------------------------------------------- N16-N19 Cypher


def _cypher(w, query, params=None):
    out = w.engine.execute_cypher(query, params or {})
    err = getattr(out, "error", None) or (out.get("error") if isinstance(out, dict) else None)
    assert not err, err
    return out


@T027
@GRAPHS
def test_n16_cypher_create(w, graph):
    a = P + "a"
    _cypher(w, "CREATE (n:V266W {id: $id}) SET n += $props", {"id": a, "props": STRINGS})
    assert stored(w, a, STRINGS, graph) == expected(STRINGS)


@T027
def test_n17_cypher_set(w):
    a = P + "a"
    w.engine.create_node(a, labels=["V266W"])
    _cypher(w, "MATCH (n:V266W {id: $id}) SET n.p_str_true = $v", {"id": a, "v": "true"})
    assert stored(w, a, ["p_str_true"]) == {"p_str_true": ("true", "S")}


@T027
def test_n18_cypher_merge_on_create(w):
    a = P + "a"
    _cypher(w, "MERGE (n:V266W {id: $id}) ON CREATE SET n.p_str_true = $v", {"id": a, "v": "true"})
    assert stored(w, a, ["p_str_true"]) == {"p_str_true": ("true", "S")}


@T027
def test_n19_cypher_foreach_set(w):
    a = P + "a"
    w.engine.create_node(a, labels=["V266W"])
    _cypher(w, "MATCH (n:V266W {id: $id}) FOREACH (x IN [1] | SET n.p_str_true = $v)", {"id": a, "v": "true"})
    assert stored(w, a, ["p_str_true"]) == {"p_str_true": ("true", "S")}


# --------------------------------------------------------------------------- N20 Prop_SetT


@GRAPHS
def test_n20_prop_set_t_writes_when_only_the_kind_changes(w, graph):
    """The typed twin of Prop_Set (route N20): the marker lands with the row, and goes when the kind changes back."""
    a = P + "a"
    rid = w.prop(a, "p", "x", graph)
    upd = f"UPDATE {w.t('rdf_props')} SET val = {w.schema}.Prop_SetT(%ID, val, ?, ?) WHERE %ID = ?"
    w.sql(upd, ["true", "S", rid])
    assert stored(w, a, ["p"], graph) == {"p": ("true", "S")}
    w.sql(upd, ["true", "", rid])
    assert stored(w, a, ["p"], graph) == {"p": ("true", None)}


# --------------------------------------------------------------------------- N22-N24


def test_n22_val_key_backfill_keeps_the_marker(w):
    """Route N22 rewrites val as it is with %NOTRIGGER (T012c covers the backfill itself)."""
    from iris_vector_graph.schema import GraphSchema
    from iris_vector_graph.schema_name import SchemaCursor

    a = P + "a"
    w.engine.create_node(a, properties={"p": "true"})
    cur = SchemaCursor(w.conn.cursor(), w.schema)
    try:
        GraphSchema.ensure_props_value_key(cur)
    finally:
        cur.close()
    w.conn.commit()
    assert stored(w, a, ["p"]) == {"p": ("true", "S")}


@pytest.mark.xfail(strict=True, reason="route N23: a graph move kills the marker (AFTER UPDATE) and sets none at the new "
                                       "key; no spec 266 task moves it yet")
def test_n23_a_graph_move_keeps_the_marker(w):
    a = P + "a"
    w.engine.create_node(a, properties={"p": "true"})
    w.sql(f"UPDATE {w.t('rdf_props')} SET graph_id = ? WHERE s = ? AND \"key\" = 'p'", [G, a])
    assert stored(w, a, ["p"], G) == {"p": ("true", "S")}


def test_n24_a_delete_takes_the_marker(w):
    a, b = P + "a", P + "b"
    w.engine.create_node(a, properties={"p": "true"})
    w.engine.create_node(b, properties={"p": "true"})
    assert tm.prop_marker(w.native, "", a, "p") == tm.prop_marker(w.native, "", b, "p") == "S"
    w.sql(f"DELETE FROM {w.t('rdf_props')} WHERE s = ? AND \"key\" = 'p'", [a])  # REMOVE, SET = null
    w.engine.delete_node(b)
    assert tm.prop_marker(w.native, "", a, "p") is None
    assert tm.prop_marker(w.native, "", b, "p") is None


# --------------------------------------------------------------------------- N25 the native plans


def test_n25_a_native_plan_read_writes_nothing(w):
    """Graph.KG.Cypher.Gen / Exec plans only read: a read through them leaves the rows and the markers as they were."""
    a = P + "a"
    w.call("SetProp", "", a, "p", "S")
    w.prop(a, "p", "true")
    before = (w.sql(f"SELECT %ID, val FROM {w.t('rdf_props')} WHERE s = ?", [a]), tm.prop_markers_for(w.native, "", a))
    w.engine.execute_cypher("MATCH (n {id: $id}) RETURN n.p", {"id": a})
    w.engine.execute_cypher("MATCH (n) WHERE n.p = 'true' RETURN count(n)")
    after = (w.sql(f"SELECT %ID, val FROM {w.t('rdf_props')} WHERE s = ?", [a]), tm.prop_markers_for(w.native, "", a))
    assert after == before
