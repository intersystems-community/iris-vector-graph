"""Spec 266 B4: BulkLoader kills and sets type markers through SQL, never through the Native API.

A loader user that holds SQL privileges only (SELECT and INSERT on the tables) loaded on 4.8.0. The Native API needs
%Native_GlobalAccess / %Native_ClassExecution, which such a user lacks (<PROTECT>), so the loader calls the IVG
Schema's procedures Kill_Stale_Markers and Set_Markers on its own cursor, once per chunk of keys. Each procedure
checks the caller's write privilege on the table its markers describe (Graph.KG.SqlProcs).

The kill runs before the INSERT, at keys whose rows are not there yet, and records the table's row-id floor; the set
runs after it, on the rows above the floor, and a last ``Set_Markers(store, graph, '')`` drops the floor. So the
procedures need only INSERT for the rows this load inserted.
"""

import json
import math
from unittest.mock import MagicMock

import pytest

from iris_vector_graph import bulk_loader as bl


def _no_native(conn):
    raise AssertionError("the loader reached for the Native API")


def _proc_calls(cur, name):
    out = []
    for c in cur.execute.call_args_list:
        sql = c.args[0]
        if f".{name}(" in sql:
            out.append((sql, list(c.args[1])))
    return out


@pytest.fixture
def loader(monkeypatch):
    monkeypatch.setattr("iris_vector_graph.host.host_for", _no_native)
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.fetchall.return_value = []
    cur.fetchone.return_value = (0,)
    ld = bl.BulkLoader(conn, schema="RAG")
    ld.inserted = []  # the INSERT statements, in order with the procedure calls (cur.execute)

    def batched(c, sql, params, label="", **k):
        c.execute(f"-- executemany {label}: {sql}", [])
        ld.inserted.append(label)
        return len(params)

    ld._executemany_batched = batched
    ld._register_endpoints = lambda c, e: 0
    ld._may_skip_triggers = lambda c: False
    return ld, cur


def test_an_edge_load_kills_and_sets_markers_through_the_schemas_procedures(loader):
    ld, cur = loader
    ld.load_edges([("a", "R", "b", {"p": "0.95"}), ("c", "R", "d", {"p": math.inf}), ("e", "R", "f", {"p": 2})])

    (kill_sql, kill_args), = _proc_calls(cur, "Kill_Stale_Markers")
    assert kill_sql == "SELECT RAG.Kill_Stale_Markers(?, ?, ?)"
    assert kill_args[:2] == ["edges", ""]
    assert json.loads(kill_args[2]) == [["a", "R", "b", 0], ["c", "R", "d", 0], ["e", "R", "f", 0]]

    (set_sql, set_args), (_, done_args) = _proc_calls(cur, "Set_Markers")
    assert set_sql == "SELECT RAG.Set_Markers(?, ?, ?)"
    assert set_args[:2] == ["edges", ""]
    assert json.loads(set_args[2]) == [["a", "R", "b", 0, {"p": "S"}], ["c", "R", "d", 0, {"p": "F"}]]
    assert done_args == ["edges", "", ""]


def test_a_node_load_kills_and_sets_markers_through_the_schemas_procedures(loader):
    ld, cur = loader
    ld.load_nodes([("n1", {"namespace": "L", "w": math.nan, "t": "true", "k": 3})])

    (_, kill_args), = _proc_calls(cur, "Kill_Stale_Markers")
    assert kill_args[:2] == ["props", ""]
    assert sorted(json.loads(kill_args[2])) == sorted([["n1", "id"], ["n1", "w"], ["n1", "t"], ["n1", "k"]])

    (_, set_args), (_, done_args) = _proc_calls(cur, "Set_Markers")
    assert set_args[:2] == ["props", ""]
    assert sorted(json.loads(set_args[2])) == [["n1", "t", "S"], ["n1", "w", "F"]]
    assert done_args == ["props", "", ""]


def test_a_load_with_nothing_to_mark_sets_no_marker(loader):
    ld, cur = loader
    ld.load_edges([("a", "R", "b", {"name": "hello", "w": 2})])  # no leaf another kind reads differently
    assert len(_proc_calls(cur, "Kill_Stale_Markers")) == 1
    assert [args for _, args in _proc_calls(cur, "Set_Markers")] == [["edges", "", ""]]  # the floor dropped only


def test_one_procedure_call_per_chunk_not_per_row(loader):
    ld, cur = loader
    n = 2 * bl.BulkLoader.MARKER_KILL_CHUNK + 1
    ld.load_edges([(f"s{i}", "R", f"o{i}", {"p": "true"}) for i in range(n)])
    assert len(_proc_calls(cur, "Kill_Stale_Markers")) == 3
    assert len(_proc_calls(cur, "Set_Markers")) == 3 + 1


@pytest.mark.parametrize("load", ["edges", "nodes"])
def test_the_kill_runs_before_the_insert_and_the_set_after_it(loader, load):
    ld, cur = loader
    if load == "edges":
        ld.load_edges([("a", "R", "b", {"p": "0.95"})])
        label = "Edges"
    else:
        ld.load_nodes([("n1", {"namespace": "L", "t": "true"})])
        label = "Props"
    order = [str(c.args[0]) for c in cur.execute.call_args_list]
    insert = next(i for i, sql in enumerate(order) if sql.startswith(f"-- executemany {label}"))
    kills = [i for i, sql in enumerate(order) if ".Kill_Stale_Markers(" in sql]
    sets = [i for i, sql in enumerate(order) if ".Set_Markers(" in sql]
    assert kills and max(kills) < insert < min(sets), order
    assert cur.execute.call_args_list[sets[-1]].args[1][2] == ""  # the last call drops the floor


def test_a_refused_procedure_call_fails_the_load(loader):
    ld, cur = loader

    def execute(sql, params=None):
        if ".Kill_Stale_Markers(" in sql:
            raise RuntimeError("[SQLCODE: <-99>] User LOADER lacks INSERT on RAG.rdf_edges")

    cur.execute.side_effect = execute
    with pytest.raises(Exception, match="lacks INSERT on RAG.rdf_edges"):
        ld.load_edges([("a", "R", "b", {"since": "2020"})])


def test_setup_grants_execute_on_the_two_marker_procedures_to_public_and_nothing_else():
    from iris_vector_graph.schema import GraphSchema

    cur = MagicMock()
    out = GraphSchema.grant_marker_procedures(cur)
    sent = [c.args[0] for c in cur.execute.call_args_list]
    assert sent == ["GRANT EXECUTE ON Graph_KG.Kill_Stale_Markers TO _PUBLIC",
                    "GRANT EXECUTE ON Graph_KG.Set_Markers TO _PUBLIC"]
    assert out == {"Kill_Stale_Markers": "granted", "Set_Markers": "granted"}


def test_a_refused_grant_is_reported_not_swallowed():
    from iris_vector_graph.schema import GraphSchema

    cur = MagicMock()
    cur.execute.side_effect = RuntimeError("[SQLCODE: <-99>] privilege violation")
    out = GraphSchema.grant_marker_procedures(cur)
    assert out["Kill_Stale_Markers"].startswith("failed: ") and "privilege violation" in out["Kill_Stale_Markers"]
