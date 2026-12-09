"""Spec 266 [SECURITY]: the typed SQL functions check the caller's SQL privileges before they read or write a marker.

The markers (^IVG.PropType, ^IVG.QualType) and the rdf_props data global are globals, which IRIS checks against the
database resource only (4.6.0 R280, R289). So each typed reader calls Graph.KG.SqlPrivilege.RequireSelect with the
table its global stands for (rdf_props for a node value, rdf_edges for a relationship's) before it reads, and each
typed writer RequireWrite on the table whose rows the marker describes before it writes. A caller holding EXECUTE and
no SELECT is refused with SQLCODE -99 naming the table; a caller holding SELECT only is refused a write naming the
privilege; a caller holding what the write needs gets the answer worked out by hand below, and the marker.

The row readers find rdf_props' layout in the class dictionary, which a user without %All may not query through SQL
(measured 2026-12-06: SQLCODE -99 on %Dictionary.CompiledClass), so the layout comes from %SYSTEM.SQL.Schema and the
compiled storage object: a SELECT holder's process reads the data global, not one SQL statement per value.

The namespace is `IVG_NAMESPACE` (the gate's RAG group: IVG set up with schema_prefix="RAG"). Users and roles are
instance-wide, named `<namespace>_R266P_*`, and dropped at the end, as are the rows and markers.
"""

from __future__ import annotations

import json

import pytest

from tests.e2e import ns460alt as alt
from tests.e2e.readers460 import PASSWORD  # the throwaway principals' password, shared with 4.6.0's tests

NS = alt.NS
PREFIX = f"{NS}_R266P"
#: What a role needs to connect over SQL and the Native API with no SQL privilege of its own.
CONNECT = "%Service_SQL:U,%DB_%DEFAULT:RW,%DB_IRISLIB:R,%DB_IRISSYS:R,%Native_ClassExecution:U"
WHO = ("EXEC", "SEL", "WR")
A, B = "v266pa", "v266pb"
NUL, MARK = "\x00", "\x01"
QUALS = '{"s":"0.95","w":1.0}'
READERS = ("CY_TYPED_ID", "CY_SORT_ID", "CY_TYPED_T", "CY_PKIND_T", "CY_PROPS_MAP_T", "CY_RPROP_T", "CY_RPJSON_T",
           "CY_RPROPS_MAP_T")
WRITERS = ("CY_SET_PROP_T", "CY_SET_QUAL_T", "CY_STAGE_PROP_T", "CY_STAGE_QUAL_T", "Prop_SetT")

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]


def _names(who):
    return f"{PREFIX}_{who}_ROLE", f"{PREFIX}_{who}_USER"


def _sys(lines):
    from tests.helpers.iris_lines import session

    return session(lines, "%SYS", allow_sys=True, timeout=120)


def _drop_principals():
    lines = []
    for who in WHO:
        role, user = _names(who)
        lines.append(f'if ##class(Security.Users).Exists("{user}") do ##class(Security.Users).Delete("{user}")')
        lines.append(f'if ##class(Security.Roles).Exists("{role}") do ##class(Security.Roles).Delete("{role}")')
    _sys(lines)


def _make_principals():
    _drop_principals()
    lines = []
    for who in WHO:
        role, user = _names(who)
        lines.append(f'set sc=##class(Security.Roles).Create("{role}","spec 266","{CONNECT}") write "SC=",sc,!')
        lines.append(f'set sc=##class(Security.Users).Create("{user}","{role}","{PASSWORD}","spec 266","{NS}") '
                     'write "SC=",sc,!')
    out = _sys(lines)
    assert out.count("SC=1") == 2 * len(WHO), out


def _answer(conn, sql, params=()):
    cur = conn.cursor()
    try:
        cur.execute(sql, list(params))
        rows = cur.fetchall() if sql.lstrip().upper().startswith("SELECT") else []
        conn.commit()
        return "ok", rows[0][0] if rows else None
    except Exception as exc:  # the refusal is the answer under test
        conn.rollback()
        return "error", str(exc)
    finally:
        cur.close()


@pytest.fixture(scope="module")
def world():
    import iris

    conn = alt.connect()
    native = iris.createIRIS(conn)
    schema = native.get("^IVG.Deploy", "schema") or "Graph_KG"
    cur = conn.cursor()
    for n in (A, B):
        cur.execute(f"DELETE FROM {schema}.rdf_edges WHERE s = ?", [n])
        cur.execute(f"DELETE FROM {schema}.rdf_props WHERE s = ?", [n])
        cur.execute(f"DELETE FROM {schema}.nodes WHERE node_id = ?", [n])
        cur.execute(f"INSERT INTO {schema}.nodes (node_id, graph_id) VALUES (?, '')", [n])
    for key, val in (("s_true", "true"), ("b_true", "true"), ("w_key", "plain"), ("u_key", "true")):
        cur.execute(f'INSERT INTO {schema}.rdf_props (graph_id, s, "key", val) VALUES (\'\', ?, ?, ?)', [A, key, val])
    cur.execute(f"INSERT INTO {schema}.rdf_edges (graph_id, s, p, o_id, qualifiers) VALUES ('', ?, 'R', ?, ?)",
                [A, B, QUALS])
    conn.commit()
    native.kill("^IVG.PropType", NUL, A)
    native.kill("^IVG.QualType", NUL, A)
    native.set("S", "^IVG.PropType", NUL, A, "s_true")
    from iris import IRISList

    marks = IRISList()
    for item in ("s", "S"):
        marks.add(item)
    native.set(marks.getBuffer(), "^IVG.QualType", NUL, A, "R", B, NUL)
    cur.execute(f'SELECT "key", %ID FROM {schema}.rdf_props WHERE s = ?', [A])
    ids = dict(cur.fetchall())
    _make_principals()
    roles = {who: _names(who)[0] for who in WHO}
    for fn in READERS + WRITERS:
        cur.execute(f"GRANT EXECUTE ON {schema}.{fn} TO {', '.join(roles.values())}")
    for table in ("nodes", "rdf_props", "rdf_edges"):
        cur.execute(f"GRANT SELECT ON {schema}.{table} TO {roles['SEL']}, {roles['WR']}")
        cur.execute(f"GRANT INSERT, UPDATE ON {schema}.{table} TO {roles['WR']}")
    conn.commit()
    sid = ids["s_true"]
    reads = {
        "CY_TYPED_ID": (f"SELECT {schema}.CY_TYPED_ID({sid})", "rdf_props", MARK + "Strue"),
        "CY_SORT_ID": (f"SELECT {schema}.CY_SORT_ID({sid})", "rdf_props", "ltrue"),
        "CY_TYPED_T": (f"SELECT {schema}.CY_TYPED_T('true', '', '{A}', 's_true')", "rdf_props", MARK + "Strue"),
        "CY_PKIND_T": (f"SELECT {schema}.CY_PKIND_T('', '{A}', 's_true')", "rdf_props", "S"),
        "CY_PROPS_MAP_T": (f"SELECT {schema}.CY_PROPS_MAP_T('{A}', '{schema}.rdf_props', '')", "rdf_props",
                           {"s_true": "true", "b_true": True, "w_key": "plain", "u_key": True}),
        "CY_RPROP_T": (f"SELECT {schema}.CY_RPROP_T('{QUALS}', '', '{A}', 'R', '{B}', NULL, 's')", "rdf_edges",
                       MARK + "S0.95"),
        "CY_RPJSON_T": (f"SELECT {schema}.CY_RPJSON_T('{QUALS}', '', '{A}', 'R', '{B}', NULL, 's')", "rdf_edges",
                        '"0.95"'),
        "CY_RPROPS_MAP_T": (f"SELECT {schema}.CY_RPROPS_MAP_T('{QUALS}', '', '{A}', 'R', '{B}', NULL)", "rdf_edges",
                            {"s": "0.95", "w": 1.0}),
    }
    answers = {}
    layouts = {}
    for who in WHO:
        uconn = iris.connect("localhost", alt.PORT, NS, _names(who)[1], PASSWORD)
        try:
            for fn, (sql, _t, _want) in reads.items():
                answers[who, fn] = _answer(uconn, sql)
            # the layout the user's own process finds (the Native API runs in that process)
            layouts[who] = str(iris.createIRIS(uconn).classMethodValue(
                "Graph.KG.Cypher.TypedProps", "RowLayoutText", f"{schema}.rdf_props"))
        finally:
            uconn.close()
    yield {"schema": schema, "conn": conn, "native": native, "ids": ids, "reads": reads, "answers": answers,
           "layouts": layouts, "roles": roles}
    try:
        _drop_principals()
    finally:
        native.kill("^IVG.PropType", NUL, A)
        native.kill("^IVG.QualType", NUL, A)
        for n in (A, B):
            cur.execute(f"DELETE FROM {schema}.rdf_edges WHERE s = ?", [n])
            cur.execute(f"DELETE FROM {schema}.rdf_props WHERE s = ?", [n])
            cur.execute(f"DELETE FROM {schema}.nodes WHERE node_id = ?", [n])
        conn.commit()
        conn.close()


def _value(raw):
    return json.loads(raw) if isinstance(raw, str) and raw[:1] == "{" else raw


@pytest.mark.parametrize("fn", READERS)
def test_execute_without_select_is_refused_naming_the_table(world, fn):
    kind, text = world["answers"]["EXEC", fn]
    table = f"{world['schema']}.{world['reads'][fn][1]}"
    assert kind == "error", (fn, text)
    assert "SQLCODE" in text and "-99" in text and f"User {_names('EXEC')[1]} lacks SELECT on {table}" in text, text


@pytest.mark.parametrize("who", ["SEL", "WR"])
@pytest.mark.parametrize("fn", READERS)
def test_a_select_holder_reads_the_typed_value(world, fn, who):
    kind, raw = world["answers"][who, fn]
    assert kind == "ok", (fn, raw)
    assert _value(raw) == world["reads"][fn][2], (fn, raw)


def test_a_select_holders_process_reads_the_data_global(world):
    """RowLayout for a user without %All: the data global and the four slots, not the SQL fallback ("" first)."""
    for who in ("SEL", "WR"):
        loc, *slots = world["layouts"][who].split("|")
        assert loc.startswith("^") and slots == ["1", "2", "3", "4"], (who, world["layouts"][who])


def _user(who):
    import iris

    return iris.connect("localhost", alt.PORT, NS, _names(who)[1], PASSWORD)


def _writes(w):
    s = w["schema"]
    return {
        "CY_SET_PROP_T": (f"SELECT {s}.CY_SET_PROP_T('', '{A}', 'w_key', 'S')", "rdf_props", "INSERT"),
        "CY_SET_QUAL_T": (f"SELECT {s}.CY_SET_QUAL_T('', '{A}', 'R', '{B}', NULL, '{{\"w\":\"F\"}}')", "rdf_edges",
                          "INSERT"),
        "CY_STAGE_PROP_T": (f"SELECT {s}.CY_STAGE_PROP_T('', '{A}', 'w_key', 'S', 'x')", "rdf_props", "UPDATE"),
        "CY_STAGE_QUAL_T": (f"SELECT {s}.CY_STAGE_QUAL_T('', '{A}', 'R', '{B}', NULL, '{{\"w\":\"F\"}}', '{QUALS}')",
                            "rdf_edges", "UPDATE"),
        "Prop_SetT": (f"SELECT {s}.Prop_SetT({w['ids']['u_key']}, 'true', 'true', 'S')", "rdf_props", "UPDATE"),
    }


@pytest.mark.parametrize("fn", WRITERS)
def test_execute_without_select_is_refused_a_write(world, fn):
    sql, table, _priv = _writes(world)[fn]
    conn = _user("EXEC")
    try:
        kind, text = _answer(conn, sql)
    finally:
        conn.close()
    assert kind == "error" and f"lacks SELECT on {world['schema']}.{table}" in text, (fn, text)


@pytest.mark.parametrize("fn", WRITERS)
def test_a_select_only_user_is_refused_a_write_naming_the_privilege(world, fn):
    sql, table, priv = _writes(world)[fn]
    before = (world["native"].get("^IVG.PropType", NUL, A, "w_key"), world["native"].get("^IVG.PropType", NUL, A, "u_key"),
              world["native"].get("^IVG.QualType", NUL, A, "R", B, NUL))
    conn = _user("SEL")
    try:
        kind, text = _answer(conn, sql)
    finally:
        conn.close()
    assert kind == "error" and f"lacks {priv} on {world['schema']}.{table}" in text, (fn, text)
    after = (world["native"].get("^IVG.PropType", NUL, A, "w_key"), world["native"].get("^IVG.PropType", NUL, A, "u_key"),
             world["native"].get("^IVG.QualType", NUL, A, "R", B, NUL))
    assert after == before


def test_a_writer_sets_the_node_marker(world):
    conn = _user("WR")
    try:
        assert _answer(conn, _writes(world)["CY_SET_PROP_T"][0]) == ("ok", "S")
    finally:
        conn.close()
    assert world["native"].get("^IVG.PropType", NUL, A, "w_key") == "S"
    world["native"].kill("^IVG.PropType", NUL, A, "w_key")


def test_a_writer_sets_the_marker_of_its_own_update(world):
    """Prop_SetT in the SET of the writer's UPDATE: the staged marker lands with the row (the AFTER UPDATE trigger)."""
    s = world["schema"]
    conn = _user("WR")
    try:
        got = _answer(conn, f"UPDATE {s}.rdf_props SET val = {s}.Prop_SetT(%ID, val, 'false', 'S') WHERE %ID = ?",
                      [world["ids"]["u_key"]])
    finally:
        conn.close()
    assert got[0] == "ok", got
    assert world["native"].get("^IVG.PropType", NUL, A, "u_key") == "S"


def test_a_revoke_takes_effect_on_a_live_connection_within_a_second(world):
    """A typed reader keeps a pass of its check for the process for 1 second (legacy.typed_select_check): after a
    REVOKE, the same live connection's next typed read 1.5 s later is refused naming the table, as a plain SELECT is
    refused at once (IRIS checks a prepared statement again on each execute)."""
    import time

    s, role = world["schema"], world["roles"]["SEL"]
    sql = world["reads"]["CY_TYPED_ID"][0]
    conn = _user("SEL")
    admin = world["conn"].cursor()
    try:
        assert _answer(conn, sql) == ("ok", MARK + "Strue")
        admin.execute(f"REVOKE SELECT ON {s}.rdf_props FROM {role}")
        world["conn"].commit()
        time.sleep(1.5)
        kind, text = _answer(conn, sql)
        assert kind == "error" and f"User {_names('SEL')[1]} lacks SELECT on {s}.rdf_props" in text, text
    finally:
        admin.execute(f"GRANT SELECT ON {s}.rdf_props TO {role}")
        world["conn"].commit()
        conn.close()
    conn = _user("SEL")
    try:
        assert _answer(conn, sql) == ("ok", MARK + "Strue")  # the grant back: the next test reads as before
    finally:
        conn.close()
