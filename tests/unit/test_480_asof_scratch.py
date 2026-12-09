"""Spec 265 story 3 (IVG 4.8.0): a reconstruction as the rows of the four scratch tables. No IRIS.

`state_rows` turns a GraphState into the rows the live tables would hold for it. The expected rows are written by hand
from the state each case builds. The unreadable items are present as a marker value (a property or qualifier value, a
label), never absent and never an empty string; a node or relationship that could not be read at all is a bare row.
"""

import json
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.ledger import asof_scratch as S
from iris_vector_graph.ledger.errors import AsOfUnsupportedError
from iris_vector_graph.ledger.replay import GraphState, NodeState, StmtState
from iris_vector_graph.ledger.state_root import UNREADABLE

M = S.MARKER


def _state():
    st = GraphState()
    st.nodes["a"] = NodeState({"Person", "Admin"}, {"name": "Ann", "empty": "", "long": "x" * 300})
    st.nodes["b"] = NodeState(set(), {"name": UNREADABLE})
    st.nodes["c"] = NodeState(unreadable=True)
    st.nodes["d"] = NodeState(set(), {}, labels_unreadable=True)
    st.graph_nodes[("g1", "a")] = NodeState({"Person"}, {"k": "v"})
    st.statements["s1"] = StmtState(
        "a", "KNOWS", "b", None, {"w": "1", "f": "0.5", "flag": "true", "t": "text", "n": "007x"}
    )
    st.statements["s2"] = StmtState("a", "KNOWS", "d", "g1", {"w": UNREADABLE})
    st.unreadable_rels[("b", "KNOWS", "a", None)] = StmtState("b", "KNOWS", "a", None, unreadable=True)
    st.implied_endpoints.update({("g1", "a"), ("g1", "d")})
    return st


def test_every_node_is_a_row_in_its_own_graph_and_an_implied_endpoint_gets_one():
    rows = S.state_rows(_state())
    assert sorted(rows["nodes"]) == [("a", ""), ("a", "g1"), ("b", ""), ("c", ""), ("d", ""), ("d", "g1")]


def test_labels_are_rows_and_an_unreadable_label_set_is_the_marker_label():
    rows = S.state_rows(_state())
    assert sorted(rows["rdf_labels"]) == sorted(
        [("", "a", "Admin"), ("", "a", "Person"), ("", "d", M), ("g1", "a", "Person")]
    )


def test_properties_keep_the_empty_string_and_an_unreadable_one_is_the_marker():
    rows = {(g, s, k): v for g, s, k, v, _vk, _m in S.state_rows(_state())["rdf_props"]}
    assert rows[("", "a", "name")] == "Ann"
    assert rows[("", "a", "empty")] == ""  # an empty string is a value, and is not the marker
    assert rows[("", "b", "name")] == M
    assert rows[("g1", "a", "k")] == "v"
    assert not [k for k in rows if k[1] == "c"]  # a node that could not be read holds nothing


def test_the_value_key_is_the_first_128_characters():
    props = {(g, s, k): vk for g, s, k, _v, vk, _m in S.state_rows(_state())["rdf_props"]}
    assert props[("", "a", "long")] == "x" * 128
    assert props[("", "a", "name")] == "Ann"


def test_a_relationship_is_a_row_with_its_qualifiers_typed_by_their_text():
    edges = {(g, s, p, o): json.loads(q) for g, s, p, o, q, _ek, _qm in S.state_rows(_state())["rdf_edges"] if q}
    assert edges[("", "a", "KNOWS", "b")] == {"w": 1, "f": 0.5, "flag": True, "t": "text", "n": "007x"}
    assert edges[("g1", "a", "KNOWS", "d")] == {"w": M}


def test_a_relationship_that_could_not_be_read_is_a_row_with_no_qualifiers():
    rows = [r for r in S.state_rows(_state())["rdf_edges"] if r[1:4] == ("b", "KNOWS", "a")]
    assert len(rows) == 1 and rows[0][4] in (None, "{}")


def test_each_edge_row_has_ekey_zero_because_a_state_holds_one_edge_per_tuple():
    assert {r[5] for r in S.state_rows(_state())["rdf_edges"]} == {0}


def test_the_marker_is_what_replace_marker_turns_back_into_the_unreadable_value():
    assert S.replace_marker(M) is UNREADABLE
    assert S.replace_marker([1, M, {"k": M, "j": "x"}, ("t", M)]) == [
        1,
        UNREADABLE,
        {"k": UNREADABLE, "j": "x"},
        ["t", UNREADABLE],
    ]
    assert S.replace_marker("fine") == "fine" and S.replace_marker(None) is None and S.replace_marker(3) == 3


def test_a_cell_holding_the_marker_anywhere_is_found():
    assert S.contains_marker(M) and S.contains_marker(["a", {"k": f"x{M}y"}])
    assert S.contains_marker(json.dumps({"v": M}))
    assert not S.contains_marker(["a", {"k": "b"}, None, 4]) and not S.contains_marker("")


# --------------------------------------------------------------------------- #
# the tables
# --------------------------------------------------------------------------- #


def _conn(existing_tables):
    conn = MagicMock()
    cur = MagicMock()
    conn.cursor.return_value = cur
    seen = []

    def execute(sql, params=None):
        seen.append((" ".join(sql.split()), params))
        cur.fetchone.return_value = (existing_tables,)
        cur.fetchall.return_value = [(existing_tables,)]

    cur.execute.side_effect = execute
    return conn, cur, seen


def test_the_tables_are_left_alone_when_they_are_all_there():
    conn, cur, seen = _conn(existing_tables=4)
    S.AsOfScratch(conn).ensure()
    assert not [s for s, _ in seen if s.upper().startswith("CREATE")]


def test_the_tables_are_made_when_they_are_not_there_as_global_temporary_tables_in_the_scratch_schema():
    conn, cur, seen = _conn(existing_tables=0)
    S.AsOfScratch(conn).ensure()
    ddl = [s for s, _ in seen if s.upper().startswith("CREATE")]
    assert any(d.startswith("CREATE SCHEMA") and S.SCHEMA in d for d in ddl)
    for t in ("nodes", "rdf_labels", "rdf_props", "rdf_edges"):
        assert any(f"CREATE GLOBAL TEMPORARY TABLE {S.SCHEMA}.{t}(" in d for d in ddl), t


def test_tables_an_earlier_release_made_get_the_marker_columns(monkeypatch):
    """Spec 266: IVGASOF1 tables a 4.8.0 read made have no marker columns. ensure adds them (it writes: ALTER TABLE)
    and makes nothing else; a 4.8.0 client's inserts name their columns, so the added ones are no change to it."""
    conn = MagicMock()
    cur = MagicMock()
    conn.cursor.return_value = cur
    seen = []

    def execute(sql, params=None):
        text = " ".join(sql.split())
        seen.append(text)
        if " OR (" in text:
            cur.fetchone.return_value = (2,)  # nodes and rdf_labels are as they were; the two marker columns are not
        elif "COLUMN_NAME" in text:
            cur.fetchone.return_value = (0,)
        else:
            cur.fetchone.return_value = (1,)

    cur.execute.side_effect = execute
    S.AsOfScratch(conn).ensure()
    assert not [s for s in seen if s.upper().startswith("CREATE")]
    alters = [s for s in seen if s.upper().startswith("ALTER")]
    assert alters == [f"ALTER TABLE {S.SCHEMA}.rdf_props ADD COLUMN vmark VARCHAR(1)",
                      f"ALTER TABLE {S.SCHEMA}.rdf_edges ADD COLUMN qmarks VARCHAR(4000)"]


def test_new_tables_have_the_marker_columns():
    assert "vmark VARCHAR(1)" in S._DDL["rdf_props"] and "qmarks VARCHAR(4000)" in S._DDL["rdf_edges"]


def test_a_failure_to_make_them_says_so_and_what_to_do():
    conn, cur, seen = _conn(existing_tables=0)
    cur.fetchone.return_value = (0,)
    cur.execute.side_effect = [None, RuntimeError("no CREATE TABLE privilege")] + [None] * 20
    with pytest.raises(AsOfUnsupportedError, match="privilege.*prepare_as_of"):
        S.AsOfScratch(conn).ensure()


def test_loading_clears_first_inserts_every_row_in_batches_and_counts_them():
    conn, cur, seen = _conn(existing_tables=4)
    sc = S.AsOfScratch(conn, batch=2)
    n = sc.load(_state())
    deletes = [s for s, _ in seen if s.startswith("DELETE FROM")]
    assert len(deletes) == 4 and all(S.SCHEMA in d for d in deletes)
    inserted = sum(len(c.args[1]) for c in cur.executemany.call_args_list)
    rows = S.state_rows(_state())
    assert inserted == sum(len(v) for v in rows.values()) == n
    assert all(len(c.args[1]) <= 2 for c in cur.executemany.call_args_list)
    assert conn.commit.call_count == 0  # a read does not commit anything


def test_clear_deletes_the_rows_of_all_four_tables():
    conn, cur, seen = _conn(existing_tables=4)
    S.AsOfScratch(conn).clear()
    assert len([s for s, _ in seen if s.startswith("DELETE FROM")]) == 4
