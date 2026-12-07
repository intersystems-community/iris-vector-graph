"""Spec 266 T008: a typed UPDATE's staged marker lands with its row, and never outlives a statement that fails or a
transaction that is rolled back.

A typed UPDATE stages each row's marker from the statement's SET expression (``Graph.KG.TypedStore.StageProp`` /
``StageQual``, per row, before the row is filed); the AFTER UPDATE trigger kills the old marker and moves the staged
one into place when the row's new bytes are the staged ones (data-model.md, "Lifecycle"). Inside a transaction, which
is where IRIS runs every statement in its default commit mode, the stage is a journaled node, so a statement that
fails takes its stage back with its row; a rollback takes back the marker the trigger set.

The cases stage through scratch SQL functions this file creates in the IVG Schema and drops at the end (the typed
writers' own functions are spec 266 T015's): the stage is the writing process's, so it has to be written by the
statement on the writer's connection, not through the Native API (another server process).

Needs the scratch namespace named by ``IVG_NAMESPACE`` (the gate's RAG namespace), with this checkout's classes deployed
and ``initialize_schema()`` run.
"""

from __future__ import annotations

import json

import pytest

from tests.e2e import ns460alt as alt
from tests.e2e.helpers import typed_markers as tm
from tests.e2e.helpers.typed_world import TypedWorld

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v266sg_"
G = "g266sg"
GRAPHS = pytest.mark.parametrize("graph", ["", G], ids=["default", "named"])
A, B, C = P + "a", P + "b", P + "c"

#: name -> body. Each returns its value argument, so it composes inside a SET.
FUNCTIONS = {
    "V266_STAGE_PROP": (
        "(g VARCHAR(256), s VARCHAR(256), k VARCHAR(256), kind VARCHAR(1), v VARCHAR(32000)) RETURNS VARCHAR(32000)",
        "{ Do ##class(Graph.KG.TypedStore).StageProp(g, s, k, kind, v) Quit v }",
    ),
    "V266_STAGE_QUAL": (
        "(g VARCHAR(256), s VARCHAR(256), p VARCHAR(256), o VARCHAR(256), e INTEGER, ov VARCHAR(4000), "
        "q VARCHAR(32000)) RETURNS VARCHAR(32000)",
        "{ Do ##class(Graph.KG.TypedStore).StageQual(g, s, p, o, e, ov, q) Quit q }",
    ),
    "V266_STAGED": ("() RETURNS INTEGER", "{ Quit ##class(Graph.KG.TypedStore).Staged() }"),
    "V266_FLUSH": ("() RETURNS INTEGER", "{ Quit ##class(Graph.KG.TypedStore).Flush() }"),
    "V266_TLEVEL": ("() RETURNS INTEGER", "{ Quit $TLevel }"),
}


@pytest.fixture(scope="module")
def world():
    w = TypedWorld(P)
    for name, (sig, body) in FUNCTIONS.items():
        w.sql(f"CREATE OR REPLACE FUNCTION {w.schema}.{name}{sig} LANGUAGE OBJECTSCRIPT {body}")
    w.wipe()
    yield w
    try:
        for name in FUNCTIONS:
            w.sql(f"DROP FUNCTION {w.schema}.{name}")
    finally:
        w.close()


@pytest.fixture()
def w(world):
    world.wipe()
    world.sql(f"SELECT {world.schema}.V266_FLUSH()")
    yield world
    world.conn.rollback()
    world.sql(f"SELECT {world.schema}.V266_FLUSH()")
    world.wipe()


@pytest.fixture()
def txn(w):
    """The connection with autocommit off, so a statement's work waits for commit() or rollback()."""
    w.conn.setAutoCommit(False)
    try:
        yield w
    finally:
        w.conn.rollback()
        w.conn.setAutoCommit(True)


def staged(w) -> int:
    return int(w.sql(f"SELECT {w.schema}.V266_STAGED()", commit=False)[0][0])


_WHERE = "WHERE s = ? AND \"key\" = 'flag' AND COALESCE(graph_id, '') = ?"


def _typed_set(w, val, extra="", params=None, where=_WHERE, commit=True):
    """UPDATE ... SET val = <val, staged as a string> for the rows `where` names."""
    sql = (f"UPDATE {w.t('rdf_props')} SET val = {w.schema}.V266_STAGE_PROP(graph_id, s, \"key\", 'S', ?){extra} "
           f"{where}")
    return w.sql(sql, [val, *(params or [])], commit=commit)


@GRAPHS
def test_a_staged_node_marker_lands_after_the_statement(w, graph):
    w.prop(A, "flag", "x", graph)
    _typed_set(w, "true", params=[A, graph])
    assert tm.prop_marker(w.native, graph, A, "flag") == "S"
    assert w.sql(f'SELECT val FROM {w.t("rdf_props")} ' + _WHERE, [A, graph]) == [("true",)]
    assert staged(w) == 0  # the trigger took the stage


@GRAPHS
def test_identical_bytes_still_land(w, graph):
    """'true' over the boolean's bytes 'true': the filer writes nothing, the trigger still fires and takes the stage."""
    w.prop(A, "flag", "true", graph)
    _typed_set(w, "true", params=[A, graph])
    assert tm.prop_marker(w.native, graph, A, "flag") == "S"
    assert staged(w) == 0


def test_every_row_of_a_many_row_update_gets_its_own(w):
    for n in (A, B, C):
        w.prop(n, "flag", "x")
    _typed_set(w, "[1, 2]", where="WHERE s %STARTSWITH ? AND \"key\" = 'flag'", params=[P])
    assert {n: tm.prop_marker(w.native, "", n, "flag") for n in (A, B, C)} == dict.fromkeys((A, B, C), "S")
    assert staged(w) == 0


def test_the_stage_is_inside_the_statements_transaction(w):
    """In the default commit mode IRIS runs a DML statement in a transaction; the stage is then the journaled one."""
    w.prop(A, "flag", "x")
    rows = w.sql(f"UPDATE {w.t('rdf_props')} SET val = {w.schema}.V266_STAGE_PROP(graph_id, s, \"key\", 'S', "
                 f"CAST({w.schema}.V266_TLEVEL() AS VARCHAR(10))) " + _WHERE, [A, ""])
    assert rows == []
    (level,) = w.sql(f'SELECT val FROM {w.t("rdf_props")} ' + _WHERE, [A, ""])[0]
    assert int(level) >= 1


@GRAPHS
def test_a_failed_statement_leaves_no_marker_and_no_stage(w, graph):
    """The SET stages, then the filer refuses the row (it moves onto a key another row holds, SQLCODE -120): the
    statement's rollback takes the stage back, so no later write of the same bytes in this process picks it up."""
    w.prop(A, "flag", "x", graph)
    w.prop(B, "flag", "x", graph)
    code, text = w.refused(
        f"UPDATE {w.t('rdf_props')} SET val = {w.schema}.V266_STAGE_PROP(graph_id, s, \"key\", 'S', 'true'), s = ? "
        + _WHERE, [B, A, graph])
    assert code == -120, text
    assert tm.prop_marker(w.native, graph, A, "flag") is None
    assert tm.prop_marker(w.native, graph, B, "flag") is None
    assert staged(w) == 0
    # an older write of the same bytes on the same connection: no stage left to land
    w.sql(f"UPDATE {w.t('rdf_props')} SET val = 'true' " + _WHERE, [A, graph])
    assert tm.prop_marker(w.native, graph, A, "flag") is None


@GRAPHS
def test_a_rolled_back_transaction_takes_the_marker_back(txn, graph):
    w = txn
    w.prop(A, "flag", "x", graph)
    _typed_set(w, "true", params=[A, graph], commit=False)
    w.conn.rollback()
    assert tm.prop_marker(w.native, graph, A, "flag") is None
    assert w.sql(f'SELECT val FROM {w.t("rdf_props")} ' + _WHERE, [A, graph]) == [("x",)]
    assert staged(w) == 0


def test_a_failed_statement_inside_a_caller_transaction_keeps_the_earlier_work(txn):
    """A statement's failure rolls back that statement only: the marker an earlier statement of the same transaction
    landed stays, and commits with it."""
    w = txn
    w.prop(A, "flag", "x")
    w.prop(B, "flag", "x")
    _typed_set(w, "true", params=[B, ""], commit=False)
    with pytest.raises(Exception, match="-120"):
        w.sql(f"UPDATE {w.t('rdf_props')} SET val = {w.schema}.V266_STAGE_PROP(graph_id, s, \"key\", 'S', 'y'), s = ? "
              + _WHERE, [B, A, ""], commit=False)
    w.conn.commit()
    assert tm.prop_marker(w.native, "", B, "flag") == "S"
    assert tm.prop_marker(w.native, "", A, "flag") is None
    assert staged(w) == 0


def test_a_stage_for_other_bytes_never_lands(w):
    """A stage whose bytes are not the row's new val (a stage left by a statement that ran with no transaction, in
    commit mode NONE) is taken away by the next write of the row and does not mark it."""
    w.prop(A, "flag", "x")
    w.sql(f"SELECT {w.schema}.V266_STAGE_PROP('', ?, 'flag', 'S', 'true')", [A])
    w.sql(f"UPDATE {w.t('rdf_props')} SET val = 'false' " + _WHERE, [A, ""])
    assert tm.prop_marker(w.native, "", A, "flag") is None
    assert staged(w) == 0


def test_flush_kills_every_stage_of_the_process(w):
    w.sql(f"SELECT {w.schema}.V266_STAGE_PROP('', ?, 'flag', 'S', 'true')", [A], commit=False)
    assert staged(w) == 1
    w.sql(f"SELECT {w.schema}.V266_FLUSH()", commit=False)
    assert staged(w) == 0


# --------------------------------------------------------------------------- rdf_edges

_EWHERE = "WHERE s = ? AND p = 'R' AND o_id = ? AND COALESCE(graph_id, '') = ?"


def _edge(w, graph, quals):
    for n in (A, B, C):
        w.node(n, graph)
    w.edge(A, "R", B, quals, graph)


def _typed_qset(w, overrides, quals, extra="", params=(), commit=True):
    sql = (f"UPDATE {w.t('rdf_edges')} SET qualifiers = {w.schema}.V266_STAGE_QUAL(graph_id, s, p, o_id, ekey, ?, ?)"
           f"{extra} " + _EWHERE)
    return w.sql(sql, [overrides, quals, *params], commit=commit)


@GRAPHS
def test_a_staged_relationship_marker_lands_with_the_whole_rows_overrides(w, graph):
    _edge(w, graph, json.dumps({"w": 1, "s": "x"}))
    new = '{"w":1.0,"s":"0.95","n":"NAN"}'
    _typed_qset(w, '{"s":"S","n":"F"}', new, params=[A, B, graph])
    assert tm.qual_marker(w.native, graph, A, "R", B, 0) == [("n", "F"), ("s", "S")]
    assert w.sql(f"SELECT qualifiers FROM {w.t('rdf_edges')} " + _EWHERE, [A, B, graph]) == [(new,)]
    assert staged(w) == 0


@GRAPHS
def test_a_failed_edge_statement_leaves_no_marker_and_no_stage(w, graph):
    _edge(w, graph, json.dumps({"s": "x"}))
    w.edge(A, "R", C, json.dumps({"s": "x"}), graph)
    code, text = w.refused(
        f"UPDATE {w.t('rdf_edges')} SET qualifiers = {w.schema}.V266_STAGE_QUAL(graph_id, s, p, o_id, ekey, "
        "'{\"s\":\"S\"}', '{\"s\":\"true\"}'), o_id = ? " + _EWHERE, [C, A, B, graph])
    assert code == -120, text
    assert tm.qual_marker(w.native, graph, A, "R", B, 0) is None
    assert tm.qual_marker(w.native, graph, A, "R", C, 0) is None
    assert staged(w) == 0


@GRAPHS
def test_a_rolled_back_edge_write_takes_the_marker_back(txn, graph):
    w = txn
    _edge(w, graph, json.dumps({"s": "x"}))
    _typed_qset(w, '{"s":"S"}', '{"s":"true"}', params=[A, B, graph], commit=False)
    w.conn.rollback()
    assert tm.qual_marker(w.native, graph, A, "R", B, 0) is None
    assert staged(w) == 0
