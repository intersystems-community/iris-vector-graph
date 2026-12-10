"""Spec 266 B4: a BulkLoader user holding SQL privileges only loads typed values, as it loaded on 4.8.0.

The loader kills and sets a load's type markers through the IVG Schema's procedures Kill_Stale_Markers and Set_Markers
(Graph.KG.SqlProcs), not the Native API, which needs %Native_GlobalAccess (``<PROTECT>`` for such a user). Setup grants
EXECUTE on both to _PUBLIC, so the users here hold no grant 4.8.0's loader did not need; each procedure checks the
caller's INSERT on the table its markers describe before it touches one. INSERT reaches only the rows the caller's own
load inserted: Kill_Stale_Markers kills a marker only where its row is absent, and records the table's row-id floor;
Set_Markers then needs UPDATE for every key whose row is not above that floor. So an INSERT-only user cannot change how
a row it did not load reads.

Answers are worked out by hand: a relationship string that spells another kind ("2020", "true") reads as the string
it was loaded as, a node NaN as a float NaN and a node "true" as the string.

Needs the scratch namespace named by ``IVG_NAMESPACE`` (IVG470*), with this checkout's classes deployed.
"""

from __future__ import annotations

import json
import math

import pytest

from iris_vector_graph.bulk_loader import BulkLoader
from tests.e2e import ns460alt as alt
from tests.e2e import readers460
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472b4_"  # the world's reset removes ids that start v472
LABEL = "V472B4"
REL = "B4REL"


def _make_user(tag, schema, grants):
    """A user whose role holds the database resource and %Service_SQL, and on the IVG Schema exactly ``grants``
    (``(privileges, table)`` pairs); no EXECUTE, no %Native_* resource."""
    readers460.drop(tag)
    role, user = readers460.names(tag)
    out = alt.session([
        f'set sc=##class(Security.Roles).Create("{role}","4.9.0 B4 loader test",'
        f'"{readers460._database_resource()}:RW,%Service_SQL:U,%DB_IRISSYS:R")',
        'write "<<ROLE:",$system.Status.GetErrorText(sc),":ROLE>>",!',
        f'set sc=##class(Security.Users).Create("{user}","{role}","{readers460.PASSWORD}","4.9.0 B4 test","{alt.NS}")',
        'write "<<USER:",$system.Status.GetErrorText(sc),":USER>>",!'], namespace="%SYS", allow_sys=True)
    assert alt.marked(out, "ROLE") == "" and alt.marked(out, "USER") == "", out
    sql = [f"GRANT %NOINDEX, %NOCHECK TO {role}"] + [f"GRANT {privs} ON {schema}.{t} TO {role}" for privs, t in grants]
    out = alt.session([f'set rs=##class(%SQL.Statement).%ExecDirect(,"{g}") write "<<G:",rs.%SQLCODE,":G>>",!'
                       for g in sql])
    assert out.count("<<G:0:G>>") == len(sql), out
    return user


@pytest.fixture()
def b4(world):  # noqa: F811  (the imported fixture)
    world.reset()
    made = []

    def user(tag, grants):
        made.append(tag)
        return _make_user(tag, world.schema, grants)

    def connect(name):
        import iris

        return iris.connect("localhost", alt.PORT, alt.NS, name, readers460.PASSWORD)

    try:
        yield world, user, connect
    finally:
        for tag in made:
            readers460.drop(tag)
        world.reset()


def _rebuild(w):
    rebuilt = BulkLoader(w.conn, schema=w.schema).rebuild_all_indices()
    assert all(rebuilt.values()), rebuilt


def _one(w, cypher):
    res = w.engine.execute_cypher(cypher)
    assert not getattr(res, "error", None), res.error
    return res.rows


def _qual_marker(w, s, o):
    """The edge row's marker, "" for none (the Native API answers an empty string as None)."""
    return str(w.native.classMethodValue("Graph.KG.TypedStore", "GetQual", "", s, REL, o, 0) or "")


def test_a_sql_only_loader_loads_relationship_strings_that_spell_another_kind(b4):
    w, user, connect = b4
    name = user("B4E", [("SELECT, INSERT", "rdf_edges"), ("SELECT, INSERT", "nodes")])
    conn = connect(name)
    try:
        stats = BulkLoader(conn, schema=w.schema).load_edges(
            [(P + "a", REL, P + "b", {"since": "2020"}), (P + "a", REL, P + "c", {"flag": "true"})])
    finally:
        conn.close()
    assert (stats["edges"], stats["skipped"]) == (2, 0)
    _rebuild(w)
    rows = _one(w, f"MATCH (a {{node_id: '{P}a'}})-[r:{REL}]->(b) RETURN b.node_id, r.since, r.flag ORDER BY b.node_id")
    assert [list(r) for r in rows] == [[P + "b", "2020", None], [P + "c", None, "true"]]
    assert all(isinstance(r[1] or r[2], str) for r in rows)


def test_a_sql_only_loader_loads_a_node_nan_and_a_node_string_true(b4):
    w, user, connect = b4
    name = user("B4N", [("SELECT, INSERT", t) for t in ("nodes", "rdf_labels", "rdf_props")])
    conn = connect(name)
    try:
        stats = BulkLoader(conn, schema=w.schema).load_nodes([(P + "n", {"namespace": LABEL, "w": math.nan,
                                                                            "t": "true"})])
    finally:
        conn.close()
    assert stats["nodes"] == 1
    _rebuild(w)
    (w_val, t_val), = _one(w, f"MATCH (n {{node_id: '{P}n'}}) RETURN n.w, n.t")
    assert isinstance(w_val, float) and math.isnan(w_val), w_val
    assert t_val == "true" and isinstance(t_val, str), t_val


def test_a_select_only_user_is_refused_the_procedure_and_no_marker_changes(b4):
    w, user, connect = b4
    w.engine.create_node(P + "a")
    w.engine.create_node(P + "b")
    assert w.engine.create_edge(P + "a", REL, P + "b", qualifiers={"since": "2020"}) is True
    before = _qual_marker(w, P + "a", P + "b")
    assert before, "create_edge marks the string that spells a number"
    name = user("B4S", [("SELECT", "rdf_edges")])
    conn = connect(name)
    try:
        cur = conn.cursor()
        for proc, rows in (("Kill_Stale_Markers", [[P + "a", REL, P + "b", 0]]),
                           ("Set_Markers", [[P + "a", REL, P + "b", 0, {"since": "F"}]])):
            with pytest.raises(Exception, match=r"lacks INSERT on"):
                cur.execute(f"SELECT {w.schema}.{proc}(?, ?, ?)", ["edges", "", json.dumps(rows)])
                cur.fetchone()
    finally:
        conn.close()
    assert _qual_marker(w, P + "a", P + "b") == before


def test_a_loader_without_insert_is_refused_with_the_privilege_named_and_writes_nothing(b4):
    w, user, connect = b4
    name = user("B4R", [("SELECT", "rdf_edges"), ("SELECT, INSERT", "nodes")])
    conn = connect(name)
    try:
        with pytest.raises(Exception, match=r"(?i)insert"):
            BulkLoader(conn, schema=w.schema).load_edges([(P + "a", REL, P + "b", {"since": "2020"})])
    finally:
        conn.close()
    assert w.sql(f"SELECT COUNT(*) FROM %IGNOREINDEX * {w.schema}.rdf_edges WHERE s = ?", [P + "a"]) == [(0,)]


def _call(conn, w, proc, store, rows):
    cur = conn.cursor()
    try:
        cur.execute(f"SELECT {w.schema}.{proc}(?, ?, ?)", [store, "", json.dumps(rows)])
        return cur.fetchone()[0]
    finally:
        cur.close()


def _prop_marker(w, s, key):
    """The node value's marker letter, "" for none (the Native API answers an empty string as None)."""
    return str(w.native.classMethodValue("Graph.KG.TypedStore", "GetProp", "", s, key) or "")


def _live_rows(w):
    """An edge whose "2020" carries marker S and a node whose "true" carries S, written by the engine (_SYSTEM)."""
    a, b = P + "a", P + "b"
    w.engine.create_node(a, properties={"t": "true"})
    w.engine.create_node(b)
    assert w.engine.create_edge(a, REL, b, qualifiers={"since": "2020"}) is True
    assert _prop_marker(w, a, "t") == "S" and _qual_marker(w, a, b), "the engine marks both strings"
    return a, b


def _readings(w, a):
    (t_val, since), = _one(w, f"MATCH (n {{node_id: '{a}'}})-[r:{REL}]->() RETURN n.t, r.since")
    return t_val, since


def test_an_insert_only_user_cannot_change_how_a_row_it_did_not_load_reads(b4):
    w, user, connect = b4
    a, b = _live_rows(w)
    before = (_prop_marker(w, a, "t"), _qual_marker(w, a, b))
    assert _readings(w, a) == ("true", "2020")
    name = user("B4I", [("SELECT, INSERT", "rdf_edges"), ("SELECT, INSERT", "rdf_props")])
    conn = connect(name)
    try:
        # a Kill first gives the caller its floor; the rows are older than it
        assert _call(conn, w, "Kill_Stale_Markers", "edges", [[a, REL, b, 0]]) == 0
        assert _call(conn, w, "Kill_Stale_Markers", "props", [[a, "t"]]) == 0
        for store, rows in (("edges", [[a, REL, b, 0, None]]), ("props", [[a, "t", ""]])):
            with pytest.raises(Exception, match=r"lacks UPDATE on"):
                _call(conn, w, "Set_Markers", store, rows)
    finally:
        conn.close()
    assert (_prop_marker(w, a, "t"), _qual_marker(w, a, b)) == before
    assert _readings(w, a) == ("true", "2020")


def test_kill_stale_markers_leaves_a_live_rows_marker(b4):
    w, _user, _connect = b4
    a, b = _live_rows(w)
    before = (_prop_marker(w, a, "t"), _qual_marker(w, a, b))
    assert _call(w.conn, w, "Kill_Stale_Markers", "edges", [[a, REL, b, 0]]) == 0
    assert _call(w.conn, w, "Kill_Stale_Markers", "props", [[a, "t"]]) == 0
    assert (_prop_marker(w, a, "t"), _qual_marker(w, a, b)) == before
    assert _readings(w, a) == ("true", "2020")


def test_a_user_with_update_can_change_an_existing_marker(b4):
    w, user, connect = b4
    a, b = _live_rows(w)
    name = user("B4U", [("SELECT, INSERT, UPDATE", "rdf_edges"), ("SELECT, INSERT, UPDATE", "rdf_props")])
    conn = connect(name)
    try:
        assert _call(conn, w, "Set_Markers", "edges", [[a, REL, b, 0, None]]) == 0
        assert _call(conn, w, "Set_Markers", "props", [[a, "t", ""]]) == 0
    finally:
        conn.close()
    assert (_prop_marker(w, a, "t"), _qual_marker(w, a, b)) == ("", "")
    t_val, since = _readings(w, a)
    assert t_val is True and since == 2020, (t_val, since)  # unmarked, each reads as 4.8.0 read its text


@pytest.mark.parametrize("empty", ["", None], ids=["sql_empty_string", "sql_null"])
def test_set_markers_with_no_json_drops_the_floor_and_answers_zero(b4, empty):
    """BulkLoader ends each marker step with Set_Markers(store, graph, ''). SQL hands the procedure '' as $Char(0)
    and NULL as "": both drop the floor and set nothing, so the next call on the connection needs UPDATE again."""
    w, _user, _connect = b4
    a, b = _live_rows(w)
    before = (_prop_marker(w, a, "t"), _qual_marker(w, a, b))
    for store in ("edges", "props"):
        rows = w.sql(f"SELECT {w.schema}.Set_Markers(?, ?, ?)", [store, "", empty])
        assert [int(r[0]) for r in rows] == [0], (store, rows)
    assert (_prop_marker(w, a, "t"), _qual_marker(w, a, b)) == before
    assert _readings(w, a) == ("true", "2020")
