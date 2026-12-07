"""Spec 266 T007: the AFTER UPDATE and AFTER DELETE triggers on ``rdf_props`` and ``rdf_edges`` kill a row's type
marker on every write an older IVG (or any SQL caller) can make, and ``%NOTRIGGER`` alone keeps it.

A marker says "this value's kind differs from what its bytes read as" (data-model.md). An older IVG writes the bytes
and no marker, so any statement that touches the row has to take the marker away, or the value would read as a kind
its writer never gave it. Each case marks a row through ``Graph.KG.TypedStore`` (as a 4.9.0 typed write does), runs one
older-style statement on it, and reads the globals back (tests/e2e/helpers/typed_markers.py). Rows of the default graph
(``''``) are keyed at ``$Char(0)``; a NULL ``graph_id`` or ``ekey`` reaches the trigger bodies only on a scratch table
with nullable columns (the graph tables' are NOT NULL and indexed), and is keyed there too, with no ``<SUBSCRIPT>``.
On ``rdf_edges`` the cases run with the spec 252 functional index declared and not, beside item 11's BEFORE trigger.

Needs the scratch namespace named by ``IVG_NAMESPACE`` (the gate's RAG namespace), with this checkout's classes deployed
and ``initialize_schema()`` run (it declares the triggers).
"""

from __future__ import annotations

import json

import pytest

from iris_vector_graph.bulk_loader import BulkLoader
from iris_vector_graph.schema import GraphSchema
from iris_vector_graph.schema_name import SchemaCursor
from tests.e2e import ns460alt as alt
from tests.e2e.helpers import typed_markers as tm
from tests.e2e.helpers.typed_world import TypedWorld

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v266tr_"
G = "g266tr"
GRAPHS = pytest.mark.parametrize("graph", ["", G], ids=["default", "named"])
A, B = P + "a", P + "b"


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


def test_the_four_triggers_are_declared_beside_item_11s(w):
    rows = w.sql(
        "SELECT parent, SqlName, Event FROM %Dictionary.CompiledTrigger WHERE parent IN (?, ?) AND SqlName IS NOT NULL",
        [f"{_package(w)}.rdfprops", f"{_package(w)}.rdfedges"],
    )
    found = {(p.rsplit(".", 1)[1], n, e) for p, n, e in rows}
    assert {
        ("rdfprops", "ivg_typed_props_upd", "UPDATE"),
        ("rdfprops", "ivg_typed_props_del", "DELETE"),
        ("rdfedges", "ivg_typed_edges_upd", "UPDATE"),
        ("rdfedges", "ivg_typed_edges_del", "DELETE"),
        ("rdfedges", "ekey_outside_multigraph", "INSERT/UPDATE"),
    } <= found, found


def test_declaring_them_again_changes_nothing(w):
    cur = SchemaCursor(w.conn.cursor(), w.schema)
    try:
        status = GraphSchema.ensure_typed_triggers(cur)
    finally:
        cur.close()
    assert status == {
        "ivg_typed_props_upd": "present",
        "ivg_typed_props_del": "present",
        "ivg_typed_edges_upd": "present",
        "ivg_typed_edges_del": "present",
    }


def _package(w):
    from iris_vector_graph.schema_name import schema_package

    return schema_package(w.schema)


# --------------------------------------------------------------------------- rdf_props

#: route -> the statement an older IVG or a SQL caller runs on the marked row (val 'true'); {t} the table, {s} the
#: schema. Each one's parameters are [s, graph].
_WHERE = "WHERE s = ? AND \"key\" = 'flag' AND COALESCE(graph_id, '') = ?"
PROP_KILLS = {
    "identical-text": "UPDATE {t} SET val = 'true' " + _WHERE,
    "other-text": "UPDATE {t} SET val = 'false' " + _WHERE,
    "nocheck": "UPDATE %NOCHECK {t} SET val = 'true' " + _WHERE,
    "noindex": "UPDATE %NOINDEX {t} SET val = 'true' " + _WHERE,
    "nolock": "UPDATE %NOLOCK {t} SET val = 'true' " + _WHERE,
    "nojourn": "UPDATE %NOJOURN {t} SET val = 'true' " + _WHERE,
    "prop-set": "UPDATE {t} SET val = {s}.Prop_Set(%ID, val, 'true') " + _WHERE,  # 4.8.0's Cypher SET
    "key-only": "UPDATE {t} SET \"key\" = 'flag' " + _WHERE,
    "delete": "DELETE FROM {t} " + _WHERE,
}


def _mark_prop(w, graph, s=A, key="flag", kind="S"):
    w.call("SetProp", graph, s, key, kind)
    assert tm.prop_marker(w.native, graph, s, key) == kind


@GRAPHS
@pytest.mark.parametrize("route", list(PROP_KILLS))
def test_a_node_marker_is_killed_by_every_statement_on_its_row(w, graph, route):
    w.prop(A, "flag", "true", graph)
    _mark_prop(w, graph)
    w.sql(PROP_KILLS[route].format(t=w.t("rdf_props"), s=w.schema), [A, graph])
    assert tm.prop_marker(w.native, graph, A, "flag") is None


@GRAPHS
def test_the_same_text_as_another_kind_kills_it(w, graph):
    """30 bound as an integer over the string '30' (4.7.0 row 35: the filer writes nothing, the trigger still fires)."""
    w.prop(A, "flag", "30", graph)
    _mark_prop(w, graph)
    w.sql(f"UPDATE {w.t('rdf_props')} SET val = ? " + _WHERE, [30, A, graph])
    assert tm.prop_marker(w.native, graph, A, "flag") is None


@GRAPHS
def test_an_object_save_kills_it(w, graph):
    rid = w.prop(A, "flag", "true", graph)
    _mark_prop(w, graph)
    out = alt.session([
        f'Set o = ##class({_package(w)}.rdfprops).%OpenId({rid}) If $IsObject(o) {{ Set o.val = "false" '
        'Set sc = o.%Save() Write "<<SAVE:", sc, ":SAVE>>", ! }',
    ])
    assert alt.marked(out, "SAVE") == "1", out
    assert tm.prop_marker(w.native, graph, A, "flag") is None


def test_an_object_save_that_changes_nothing_files_nothing_and_keeps_it(w):
    """Setting a property to the value it holds leaves the object unmodified (measured: %IsModified() stays 0), so
    %Save files nothing and fires no trigger. The bytes the marker describes are the row's bytes still."""
    rid = w.prop(A, "flag", "true")
    _mark_prop(w, "")
    out = alt.session([
        f'Set o = ##class({_package(w)}.rdfprops).%OpenId({rid}) If $IsObject(o) {{ Set o.val = "true" '
        'Set sc = o.%Save() Write "<<SAVE:", sc, ":", o.%IsModified(), ":SAVE>>", ! }',
    ])
    assert alt.marked(out, "SAVE") == "1:0", out
    assert tm.prop_marker(w.native, "", A, "flag") == "S"
    assert w.sql(f'SELECT val FROM {w.t("rdf_props")} WHERE %ID = ?', [rid]) == [("true",)]


@GRAPHS
def test_another_rows_write_leaves_the_marker(w, graph):
    w.prop(A, "flag", "true", graph)
    w.prop(A, "other", "x", graph)
    w.prop(B, "flag", "true", graph)
    _mark_prop(w, graph)
    w.sql(f"UPDATE {w.t('rdf_props')} SET val = 'y' WHERE s = ? AND \"key\" = 'other'", [A])
    w.sql(f"UPDATE {w.t('rdf_props')} SET val = 'false' WHERE s = ? AND \"key\" = 'flag'", [B])
    other = "" if graph else G
    w.prop(A, "flag", "true", other)
    w.sql(f"UPDATE {w.t('rdf_props')} SET val = 'false' " + _WHERE, [A, other])
    assert tm.prop_marker(w.native, graph, A, "flag") == "S"


@GRAPHS
@pytest.mark.parametrize("stmt", ["UPDATE %NOTRIGGER {t} SET val = 'false' ", "DELETE %NOTRIGGER FROM {t} "])
def test_notrigger_alone_keeps_it(w, graph, stmt):
    w.prop(A, "flag", "true", graph)
    _mark_prop(w, graph)
    w.sql((stmt + _WHERE).format(t=w.t("rdf_props")), [A, graph])
    assert tm.prop_marker(w.native, graph, A, "flag") == "S"


def test_a_rekey_kills_the_old_keys_marker_and_any_stale_one_at_the_new_key(w):
    w.prop(A, "flag", "true")
    _mark_prop(w, "")
    _mark_prop(w, "", s=B)  # stale: no row at (B, flag)
    w.sql(f"UPDATE {w.t('rdf_props')} SET s = ? WHERE s = ? AND \"key\" = 'flag'", [B, A])
    assert tm.prop_marker(w.native, "", A, "flag") is None
    assert tm.prop_marker(w.native, "", B, "flag") is None


def _scratch_table(w, name, columns, table, events):
    """A scratch table with nullable key columns, carrying the production trigger bodies of `table` for `events`
    (GraphSchema.TYPED_TRIGGERS, renamed). The graph tables' key columns are NOT NULL with indexes on them, so a NULL
    key cannot be written or found there by SQL (a row inserted %NOINDEX is in no index, the bitmap extent included,
    and every UPDATE and DELETE answers SQLCODE 100 for it); the scratch table is how the trigger bodies meet one."""
    t = f"{w.schema}.{name}"
    w.sql(f"CREATE TABLE {t} ({columns})")
    for trig, _cls, ddl in GraphSchema.TYPED_TRIGGERS:
        if not trig.startswith(f"ivg_typed_{table}_") or not trig.endswith(events):
            continue
        body = ddl.replace(f"CREATE TRIGGER {trig}", f"CREATE TRIGGER {name}_{trig[-3:]}")
        body = body.replace(f"ON Graph_KG.rdf_{table}", f"ON {t}")
        w.sql(body)
    return t


def test_a_null_graph_id_is_keyed_at_char0(w):
    """A NULL graph_id reaches the trigger body as "", and the marker it kills is the default graph's $Char(0) one."""
    t = _scratch_table(w, "v266tr_nullp", 'graph_id VARCHAR(64), s VARCHAR(256), "key" VARCHAR(128), '
                       "val VARCHAR(4000)", "props", ("upd", "del"))
    try:
        w.sql(f'INSERT INTO {t} (graph_id, s, "key", val) VALUES (NULL, ?, ?, ?)', [A, "flag", "true"])
        assert w.sql(f"SELECT graph_id FROM {t} WHERE s = ?", [A]) == [(None,)]
        _mark_prop(w, None)
        w.sql(f"UPDATE {t} SET val = 'false' WHERE s = ?", [A])
        assert tm.prop_marker(w.native, None, A, "flag") is None
        _mark_prop(w, None)
        w.sql(f"DELETE FROM {t} WHERE s = ?", [A])
        assert tm.prop_marker(w.native, None, A, "flag") is None
    finally:
        w.sql(f"DROP TABLE {t}")


# --------------------------------------------------------------------------- rdf_edges

_EWHERE = "WHERE s = ? AND p = 'R' AND o_id = ? AND COALESCE(graph_id, '') = ?"
EDGE_KILLS = {
    "identical-text": "UPDATE {t} SET qualifiers = qualifiers " + _EWHERE,
    "other-text": "UPDATE {t} SET qualifiers = '{{\"weight\":2.5,\"s\":\"x\"}}' " + _EWHERE,
    "nocheck": "UPDATE %NOCHECK {t} SET qualifiers = qualifiers " + _EWHERE,
    "noindex": "UPDATE %NOINDEX {t} SET qualifiers = qualifiers " + _EWHERE,
    "nolock": "UPDATE %NOLOCK {t} SET qualifiers = qualifiers " + _EWHERE,
    "nojourn": "UPDATE %NOJOURN {t} SET qualifiers = qualifiers " + _EWHERE,
    # 4.8.0's Cypher SET r.k through IVGJSONSET (another leaf than the marked one)
    "ivgjsonset": "UPDATE {t} SET qualifiers = {s}.CypherFn_IVGJSONSET(qualifiers, 'other', 'v', 'string') " + _EWHERE,
    "delete": "DELETE FROM {t} " + _EWHERE,
}
QUALS = json.dumps({"weight": 1.0, "s": "0.95"})


def _indexed(w):
    return str(w.native.classMethodValue("Graph.KG.Adjacency", "Indexed")) == "1"


def _set_indexed(w, on):
    if on and not _indexed(w):
        cur = SchemaCursor(w.conn.cursor(), w.schema)
        try:
            GraphSchema.ensure_adjacency_index(cur)
        finally:
            cur.close()
        w.conn.commit()
    elif not on and _indexed(w):
        w.sql(f"DROP INDEX {w.schema}.rdf_edges.idx_edges_adj")
    assert _indexed(w) is on
    w.engine._adjacency_indexed_cached = None


@pytest.fixture(params=[True, False], ids=["adjacency-index", "no-adjacency-index"])
def ew(w, request):
    _set_indexed(w, request.param)
    try:
        yield w
    finally:
        w.wipe()
        _set_indexed(w, True)


def _edge(w, graph, quals=QUALS):
    for n in (A, B):
        w.node(n, graph)
    w.edge(A, "R", B, quals, graph)
    w.call("SetQualJson", graph, A, "R", B, 0, '{"s":"S"}')
    assert tm.qual_marker(w.native, graph, A, "R", B, 0) == [("s", "S")]


@GRAPHS
@pytest.mark.parametrize("route", list(EDGE_KILLS))
def test_a_relationship_marker_is_killed_by_every_statement_on_its_row(ew, graph, route):
    _edge(ew, graph)
    ew.sql(EDGE_KILLS[route].format(t=ew.t("rdf_edges"), s=ew.schema), [A, B, graph])
    assert tm.qual_marker(ew.native, graph, A, "R", B, 0) is None


@GRAPHS
def test_an_edge_object_save_kills_it(ew, graph):
    _edge(ew, graph)
    rid = ew.sql(f"SELECT edge_id FROM {ew.t('rdf_edges')} " + _EWHERE, [A, B, graph])[0][0]
    out = alt.session([
        f"Set o = ##class({_package(ew)}.rdfedges).%OpenId({rid}) If $IsObject(o) {{ Set o.qualifiers = o.qualifiers "
        'Set sc = o.%Save() Write "<<SAVE:", sc, ":SAVE>>", ! }',
    ])
    assert alt.marked(out, "SAVE") == "1", out
    assert tm.qual_marker(ew.native, graph, A, "R", B, 0) is None


@GRAPHS
@pytest.mark.parametrize("stmt", ["UPDATE %NOTRIGGER {t} SET qualifiers = qualifiers ", "DELETE %NOTRIGGER FROM {t} "])
def test_notrigger_alone_keeps_an_edge_marker(ew, graph, stmt):
    _edge(ew, graph)
    ew.sql((stmt + _EWHERE).format(t=ew.t("rdf_edges")), [A, B, graph])
    assert tm.qual_marker(ew.native, graph, A, "R", B, 0) == [("s", "S")]
    if stmt.startswith("DELETE"):
        # the row went without the index callback: rebuild, so the wipe's DELETE (through the indexes) is exact
        rebuilt = BulkLoader(ew.conn, schema=ew.schema).rebuild_all_indices()
        assert all(rebuilt.values()), rebuilt


def test_item_11s_refusal_leaves_the_marker_and_the_row(ew):
    """The BEFORE trigger refuses an ekey other than 0 outside multigraph mode; the statement fails, so the AFTER trigger
    never runs and the marker stays with the unchanged row."""
    _edge(ew, "")
    code, text = ew.refused(f"UPDATE {ew.t('rdf_edges')} SET ekey = 1 " + _EWHERE, [A, B, ""])
    assert code == -132, text
    assert tm.qual_marker(ew.native, "", A, "R", B, 0) == [("s", "S")]
    assert ew.sql(f"SELECT ekey, qualifiers FROM {ew.t('rdf_edges')} " + _EWHERE, [A, B, ""]) == [(0, QUALS)]


@GRAPHS
def test_the_adjacency_index_still_follows_the_row(w, graph):
    """With both triggers and the functional index on rdf_edges, an UPDATE of the weight reaches ^KG("out")."""
    _set_indexed(w, True)
    _edge(w, graph)
    gk = w.native.classMethodValue("Graph.KG.GraphKey", "ForIndex", graph)
    w.sql(f"UPDATE {w.t('rdf_edges')} SET qualifiers = ? " + _EWHERE, [json.dumps({"weight": 2.5}), A, B, graph])
    assert float(w.native.get("^KG", "out", gk, A, "R", B)) == 2.5
    assert tm.qual_marker(w.native, graph, A, "R", B, 0) is None


def test_a_rekeyed_edge_takes_no_marker_with_it(ew):
    _edge(ew, "")
    ew.call("SetQualJson", "", A, "R", A, 0, '{"s":"S"}')  # stale: no row at (A, R, A)
    ew.sql(f"UPDATE {ew.t('rdf_edges')} SET o_id = ? " + _EWHERE, [A, A, B, ""])
    assert tm.qual_marker(ew.native, "", A, "R", B, 0) is None
    assert tm.qual_marker(ew.native, "", A, "R", A, 0) is None


def test_a_null_ekey_and_graph_is_keyed_at_char0(w):
    """NULL graph_id and ekey reach the trigger bodies as "", and the marker they kill is keyed at $Char(0) in each."""
    t = _scratch_table(w, "v266tr_nulle", "graph_id VARCHAR(64), s VARCHAR(256), p VARCHAR(128), o_id VARCHAR(256), "
                       "ekey INTEGER, qualifiers VARCHAR(4000)", "edges", ("upd", "del"))
    try:
        w.sql(f"INSERT INTO {t} (graph_id, s, p, o_id, qualifiers, ekey) VALUES (NULL, ?, 'R', ?, ?, NULL)",
              [A, B, QUALS])
        w.call("SetQualJson", None, A, "R", B, None, '{"s":"S"}')
        assert int(w.native.isDefined(tm.QUAL, tm.NUL, A, "R", B, tm.NUL)) % 10 == 1
        w.sql(f"UPDATE {t} SET qualifiers = qualifiers WHERE s = ?", [A])
        assert int(w.native.isDefined(tm.QUAL, tm.NUL, A, "R", B, tm.NUL)) % 10 == 0
        w.call("SetQualJson", None, A, "R", B, None, '{"s":"S"}')
        w.sql(f"DELETE FROM {t} WHERE s = ?", [A])
        assert int(w.native.isDefined(tm.QUAL, tm.NUL, A, "R", B, tm.NUL)) % 10 == 0
    finally:
        w.sql(f"DROP TABLE {t}")
