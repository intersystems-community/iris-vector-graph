"""Spec 266 T012c: the paths that rewrite or empty rows without a typed writer leave no stale type marker, and keep the
markers they must keep (data-model.md, "Lifecycle").

- The ``val_key`` backfill (route N22) rewrites ``val`` as it is, so every marker on the rows it touches stays.
- A graph erase and a test reset delete rows, and the delete trigger takes their markers.
- ``TRUNCATE`` skips the triggers (measured: a TRUNCATE of a table with an AFTER DELETE trigger fires it for no row);
  IVG itself never truncates a graph table, and ``Graph.KG.TypedStore.KillAll`` / ``KillGraph`` are the cleanup for
  whoever does.
- A ``BulkLoader`` insert at a key holding a stale marker (a row that went with ``%NOTRIGGER``) leaves the loaded value
  with its own marker only: an INSERT runs no trigger, so the loader kills the markers at the keys it inserted, then
  marks the values that need one (FR-002). The values loaded here need none, so no marker is left.
- After a 4.8.0 ``initialize_schema()`` (simulated here by its effect on the deploy record: another fingerprint; T009
  runs the real 4.8.0 wheel) an engine connecting to the typed namespace refuses before any read with
  ``ivg_typed_classes_not_deployed``, and ``initialize_schema()`` (exempt) redeploys and lets it go on.

Needs the scratch namespace named by ``IVG_NAMESPACE`` (the gate's RAG namespace), with this checkout's classes deployed
and ``initialize_schema()`` run.
"""

from __future__ import annotations

import json

import pytest

from iris_vector_graph.bulk_loader import BulkLoader
from iris_vector_graph.schema import GraphSchema
from iris_vector_graph.schema_name import IVGSchemaError, SchemaCursor, schema_package
from tests.e2e import ns460alt as alt
from tests.e2e.helpers import typed_markers as tm
from tests.e2e.helpers.typed_world import TypedWorld

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v266hy_"
G = "g266hy"
A, B = P + "a", P + "b"
KEY = "v266hyk"  # a key no other file uses: the backfill case clears its rows' val_key


@pytest.fixture(scope="module")
def world():
    w = TypedWorld(P)
    w.wipe()
    yield w
    w.close()


@pytest.fixture()
def w(world):
    world.wipe()
    yield world
    world.wipe()


def _index_present(w) -> bool:
    return bool(w.sql("SELECT COUNT(*) FROM INFORMATION_SCHEMA.INDEXES WHERE TABLE_SCHEMA = ? AND TABLE_NAME = "
                      "'rdf_props' AND INDEX_NAME = 'idx_props_key_valkey'", [w.schema])[0][0])


def _before_val_key(w, ids):
    """Put the namespace in the state the backfill fills: the column there but empty on these rows, and the index
    ``idx_props_key_valkey`` not created yet (setup creates it last, after the backfill)."""
    w.sql(f"DROP INDEX idx_props_key_valkey ON {w.t('rdf_props')}")
    pkg = schema_package(w.schema)
    lines = [f'Set tData = ##class(%Dictionary.CompiledStorage).%OpenId("{pkg}.rdfprops||Default").DataLocation',
             "Set tSlot = 5"]
    for rid in ids:
        lines.append(f'Set tRow = @tData@({rid}) Set $List(tRow, tSlot) = "" Set @tData@({rid}) = tRow')
    lines.append('Write "<<DONE:1:DONE>>", !')
    out = alt.session(lines)
    assert alt.marked(out, "DONE") == "1", out


def test_the_val_key_backfill_keeps_every_marker(w):
    ids = [w.prop(n, KEY, "true", g) for n, g in ((A, ""), (B, ""), (A, G))]
    for n, g in ((A, ""), (B, ""), (A, G)):
        w.call("SetProp", g, n, KEY, "S")
    try:
        _before_val_key(w, ids)
        assert w.sql(f'SELECT COUNT(*) FROM {w.t("rdf_props")} WHERE "key" = ? AND val_key IS NULL', [KEY]) == [(3,)]
        cur = SchemaCursor(w.conn.cursor(), w.schema)
        try:
            status = GraphSchema.ensure_props_value_key(cur)
        finally:
            cur.close()
        w.conn.commit()
    finally:
        if not _index_present(w):
            w.sql(f"CREATE INDEX idx_props_key_valkey ON {w.t('rdf_props')} (\"key\", val_key)")
    assert status["backfilled"] >= 3 and status["index"] == "created", status
    assert w.sql(f'SELECT COUNT(*) FROM {w.t("rdf_props")} WHERE "key" = ? AND val_key = ?', [KEY, "true"]) == [(3,)]
    assert {(n, g): tm.prop_marker(w.native, g, n, KEY) for n, g in ((A, ""), (B, ""), (A, G))} == dict.fromkeys(
        ((A, ""), (B, ""), (A, G)), "S")


def test_a_graph_erase_takes_that_graphs_markers(w):
    for g in ("", G):
        w.node(A, g)
        w.node(B, g)
        w.prop(A, "flag", "true", g)
        w.edge(A, "R", B, json.dumps({"s": "0.95"}), g)
        w.call("SetProp", g, A, "flag", "S")
        w.call("SetQualJson", g, A, "R", B, 0, '{"s":"S"}')
    w.engine.erase_graph(G)
    assert tm.prop_markers_for(w.native, G, A) == {}
    assert tm.qual_markers_for(w.native, G, A) == {}
    assert tm.prop_marker(w.native, "", A, "flag") == "S"
    assert tm.qual_marker(w.native, "", A, "R", B, 0) == [("s", "S")]


def test_a_test_reset_takes_the_markers_of_the_rows_it_deletes(w):
    """The tests' resets delete rows by SQL (tests/conftest.py, World.reset); the delete trigger takes each marker."""
    w.node(A)
    w.node(B)
    w.prop(A, "flag", "true")
    w.edge(A, "R", B, json.dumps({"s": "0.95"}))
    w.call("SetProp", "", A, "flag", "S")
    w.call("SetQualJson", "", A, "R", B, 0, '{"s":"S"}')
    w.wipe()
    assert tm.prop_marker(w.native, "", A, "flag") is None
    assert tm.qual_marker(w.native, "", A, "R", B, 0) is None


def test_truncate_skips_the_triggers_and_killall_is_the_cleanup(w):
    """On a scratch table with the same AFTER DELETE trigger body (a TRUNCATE of rdf_props would empty the namespace
    other files share). IVG has no TRUNCATE path; whoever empties a graph table that way clears the markers with
    KillGraph or KillAll."""
    t = f"{w.schema}.v266hy_trunc"
    w.sql(f"CREATE TABLE {t} (graph_id VARCHAR(64), s VARCHAR(256), k VARCHAR(128))")
    try:
        w.sql(f"CREATE TRIGGER v266hy_trunc_del AFTER DELETE ON {t} FOR EACH ROW_AND_OBJECT LANGUAGE OBJECTSCRIPT "
              "{ Do ##class(Graph.KG.TypedStore).AfterDeleteProp({graph_id*O},{s*O},{k*O}) }")
        for n in (A, B):
            w.sql(f"INSERT INTO {t} (graph_id, s, k) VALUES (?, ?, 'flag')", [G, n])
            w.call("SetProp", G, n, "flag", "S")
        w.sql(f"DELETE FROM {t} WHERE s = ?", [A])
        assert tm.prop_marker(w.native, G, A, "flag") is None  # a row delete fires it
        w.sql(f"TRUNCATE TABLE {t}")
        assert w.sql(f"SELECT COUNT(*) FROM {t}") == [(0,)]
        assert tm.prop_marker(w.native, G, B, "flag") == "S"  # TRUNCATE did not
        w.call("KillGraph", G)
        assert tm.prop_marker(w.native, G, B, "flag") is None
    finally:
        w.sql(f"DROP TABLE {t}")


@pytest.mark.parametrize("graph", ["", G], ids=["default", "named"])
def test_a_bulk_load_at_a_stale_marker_leaves_the_value_unmarked(w, graph):
    w.call("SetProp", graph, A, "flag", "S")  # a marker whose row went without the trigger
    w.call("SetProp", graph, A, "other", "S")  # a key the load does not write keeps its (stale) marker
    w.call("SetQualJson", graph, A, "R", B, 0, '{"s":"S"}')
    loader = BulkLoader(w.conn, schema=w.schema, graph=graph or None)
    # spec 266 FR-002: BulkLoader is a typed writer, so a value 4.8.0 reads as another kind ("true", "0.95") gets the
    # S marker whatever the stale one was; plain strings need no marker, so a marker left here can only be the stale one
    loader.load_nodes([(A, {"flag": "plain"}), (B, {})], label_attr=None)
    loader.load_edges([(A, "R", B, {"s": "plain"})])
    rebuilt = loader.rebuild_all_indices()
    assert all(rebuilt.values()), rebuilt
    assert w.sql(f'SELECT val FROM {w.t("rdf_props")} WHERE s = ? AND "key" = ? AND COALESCE(graph_id, \'\') = ?',
                 [A, "flag", graph]) == [("plain",)]
    assert tm.prop_marker(w.native, graph, A, "flag") is None
    assert tm.qual_marker(w.native, graph, A, "R", B, 0) is None
    assert tm.prop_marker(w.native, graph, A, "other") == "S"


@pytest.mark.parametrize("graph", ["", G], ids=["default", "named"])
def test_a_bulk_load_at_a_stale_marker_of_another_kind_reads_as_the_string_it_loaded(w, graph):
    """A value 4.8.0 reads as another kind ("true", "0.95") over a stale marker of yet another kind (I, F): it reads as
    the string loaded (FR-002), with the load's own S marker, not the stale one."""
    w.call("SetProp", graph, A, "flag", "I")
    w.call("SetQualJson", graph, A, "R", B, 0, '{"s":"F","t":"I"}')
    loader = BulkLoader(w.conn, schema=w.schema, graph=graph or None)
    loader.load_nodes([(A, {"flag": "true"}), (B, {})], label_attr=None)
    loader.load_edges([(A, "R", B, {"s": "0.95"})])
    rebuilt = loader.rebuild_all_indices()
    assert all(rebuilt.values()), rebuilt
    assert w.engine.get_node(A, graph=graph or None)["flag"] == "true"
    use = f"USE GRAPH '{graph}' " if graph else ""
    rows = w.engine.execute_cypher(use + "MATCH (a {node_id: $a})-[r:R]->(b) RETURN r.s", {"a": A},
                                   raise_on_error=True).rows
    assert [list(r) for r in rows] == [["0.95"]]
    assert tm.prop_marker(w.native, graph, A, "flag") == "S"
    assert tm.qual_marker(w.native, graph, A, "R", B, 0) == [("s", "S")]


def test_an_engine_on_a_typed_namespace_under_other_classes_refuses_before_any_read(w):
    saved = w.native.get("^IVG.Deploy", "fingerprint")
    w.node(A)
    w.native.set("4.8.0-classes", "^IVG.Deploy", "fingerprint")
    try:
        eng = alt.engine(alt.connect())
        with pytest.raises(IVGSchemaError, match=r"^ivg_typed_classes_not_deployed: run initialize_schema\(\)"):
            eng.get_node(A)
        with pytest.raises(IVGSchemaError, match="ivg_typed_classes_not_deployed"):
            eng.execute_cypher("MATCH (n) RETURN count(n)")
        status = eng.initialize_schema()  # exempt: it redeploys this release's classes and turns typed storage on
        assert status["typed_storage"]["on"] is True, status["typed_storage"]
        assert str(w.native.get("^IVG.Typed", "fingerprint")) == str(w.native.get("^IVG.Deploy", "fingerprint"))
        assert eng.get_node(A) is not None
    finally:
        if str(w.native.get("^IVG.Deploy", "fingerprint")) == "4.8.0-classes":
            w.native.set(saved, "^IVG.Deploy", "fingerprint")
