"""4.8.0, a measurement (opt-in: `-m perf`): can the ADMIN_GUIDE section 3 writing role, which holds no
%ALTER_TABLE, take a table's statistics from inside a class method it calls over the Native API?

Graph.KG.TableTune runs `TUNE TABLE` through %SQL.Statement, and Dynamic SQL checks SQL privileges: as the writing
role it fails with SQLCODE -99. This file tries the other routes, each in a namespace of its own whose tables have
grown past 10,000 rows while their statistics are still the empty table's (setup's):

    stats_api   $SYSTEM.SQL.Stats.Table.GatherTableStats("Graph_KG.<table>")
    embedded    &sql(TUNE TABLE Graph_KG.<table>)        (Embedded SQL checks no SQL privilege)
    nopriv      %SQL.Statement.%ExecDirectNoPriv(, "TUNE TABLE Graph_KG.<table>")
    dynamic     %SQL.Statement.%ExecDirect(, "TUNE TABLE ...")  (TableTune today; the reference failure)

For each it records whether the call succeeded, whether new statistics were taken (%ExtentMgr.TableStatsInfo: extent
size, user, time; the selectivity of `s`), the plans of the ledger's SetProp and AddLabel lookups before, after, and
after an administrator's TUNE TABLE, whether the cached plan of those lookups was replaced, and what the audit log
holds for the writing user meanwhile. It also asks whether the role could call the same APIs itself over the Native
API, without any IVG class. The probe class is loaded by the administrator into each scratch namespace and dropped
with it; nothing shipped changes. Results are printed as one JSON line a route.

Namespaces: IVG470RTP<route> on IVG_TEST_CONTAINER (port IVG_PORT), made and dropped here.
"""

from __future__ import annotations

import json
import os
import re

import pytest

from tests.e2e import reading_role460 as rr

pytestmark = [pytest.mark.e2e, pytest.mark.perf]

PORT = int(os.environ.get("IVG_PORT", "31972"))
TAG = "R480TP"
TABLES = ("nodes", "rdf_labels", "rdf_props")
CLASSES = {"nodes": "Graph.KG.nodes", "rdf_labels": "Graph.KG.rdflabels", "rdf_props": "Graph.KG.rdfprops"}
#: the ledger's lookups (Graph.KG.LedgerApply SetProp and AddLabel), with literals for EXPLAIN
LOOKUPS = {
    "SetProp": "SELECT val FROM Graph_KG.rdf_props WHERE s = 'p:5000' AND \"key\" = 'name' AND "
               "COALESCE(graph_id, '') = ''",
    "AddLabel": "SELECT 1 FROM Graph_KG.rdf_labels WHERE s = 'p:5000' AND label = 'Probe' AND "
                "COALESCE(graph_id, '') = ''",
}

PROBE = r'''
Class IVGProbe.Tune Extends %RegisteredObject
{

ClassMethod Out(pOk As %Boolean, pCode As %String, pError As %String) As %String
{
    Set tOut = {}
    Do tOut.%Set("ok", pOk, "boolean")
    Set tOut.code = pCode, tOut.error = pError, tOut.user = $Username, tOut.roles = $Roles
    Quit tOut.%ToJSON()
}

ClassMethod ViaStatsApi(pTable As %String) As %String
{
    Set tOk = 0, tCode = "", tError = ""
    Try {
        Set tSC = $SYSTEM.SQL.Stats.Table.GatherTableStats("Graph_KG." _ pTable)
        Set tOk = $$$ISOK(tSC), tCode = tOk
        If 'tOk Set tError = $SYSTEM.Status.GetErrorText(tSC)
    } Catch ex {
        Set tError = ex.DisplayString()
    }
    Quit ..Out(tOk, tCode, tError)
}

ClassMethod ViaEmbedded(pTable As %String) As %String
{
    Set tOk = 0, tCode = "", tError = ""
    Try {
        If pTable = "nodes" {
            &sql(TUNE TABLE Graph_KG.nodes)
        } ElseIf pTable = "rdf_labels" {
            &sql(TUNE TABLE Graph_KG.rdf_labels)
        } Else {
            &sql(TUNE TABLE Graph_KG.rdf_props)
        }
        Set tCode = SQLCODE, tOk = (SQLCODE = 0)
        If 'tOk Set tError = $Get(%msg)
    } Catch ex {
        Set tError = ex.DisplayString()
    }
    Quit ..Out(tOk, tCode, tError)
}

ClassMethod ViaNoPriv(pTable As %String) As %String
{
    Set tOk = 0, tCode = "", tError = ""
    Try {
        Set tRS = ##class(%SQL.Statement).%ExecDirectNoPriv(, "TUNE TABLE Graph_KG." _ pTable)
        Set tCode = tRS.%SQLCODE, tOk = (tRS.%SQLCODE = 0)
        If 'tOk Set tError = tRS.%Message
    } Catch ex {
        Set tError = ex.DisplayString()
    }
    Quit ..Out(tOk, tCode, tError)
}

ClassMethod ViaDynamic(pTable As %String) As %String
{
    Set tOk = 0, tCode = "", tError = ""
    Try {
        Set tRS = ##class(%SQL.Statement).%ExecDirect(, "TUNE TABLE Graph_KG." _ pTable)
        Set tCode = tRS.%SQLCODE, tOk = (tRS.%SQLCODE = 0)
        If 'tOk Set tError = tRS.%Message
    } Catch ex {
        Set tError = ex.DisplayString()
    }
    Quit ..Out(tOk, tCode, tError)
}

/// Global references of each lookup's second execution in this process (warm; the first may prepare): a scan of
/// the key's or label's rows reads thousands, the subject's index a handful. Measures the plan the commit would run.
ClassMethod LookupGrefs() As %String
{
    Set tOut = {}
    For tI = 1:1:2 {
        Set tR = ##class(%SQL.Statement).%ExecDirect(, "SELECT val FROM Graph_KG.rdf_props WHERE s = ? AND ""key"" = ? AND COALESCE(graph_id, '') = ''", "p:5000", "name")
        While tR.%Next() { }
    }
    Set tA = ##class(%SYSTEM.Process).GlobalReferences($J)
    Set tR = ##class(%SQL.Statement).%ExecDirect(, "SELECT val FROM Graph_KG.rdf_props WHERE s = ? AND ""key"" = ? AND COALESCE(graph_id, '') = ''", "p:5000", "name")
    While tR.%Next() { }
    Set tOut.SetProp = ##class(%SYSTEM.Process).GlobalReferences($J) - tA
    For tI = 1:1:2 {
        Set tR = ##class(%SQL.Statement).%ExecDirect(, "SELECT 1 FROM Graph_KG.rdf_labels WHERE s = ? AND label = ? AND COALESCE(graph_id, '') = ''", "p:5000", "Probe")
        While tR.%Next() { }
    }
    Set tA = ##class(%SYSTEM.Process).GlobalReferences($J)
    Set tR = ##class(%SQL.Statement).%ExecDirect(, "SELECT 1 FROM Graph_KG.rdf_labels WHERE s = ? AND label = ? AND COALESCE(graph_id, '') = ''", "p:5000", "Probe")
    While tR.%Next() { }
    Set tOut.AddLabel = ##class(%SYSTEM.Process).GlobalReferences($J) - tA
    Quit tOut.%ToJSON()
}

/// The two lookups as Graph.KG.LedgerApply runs them (Dynamic SQL, bound parameters): their cached plans.
ClassMethod Lookups() As %String
{
    Set tP = ##class(%SQL.Statement).%ExecDirect(, "SELECT val FROM Graph_KG.rdf_props WHERE s = ? AND ""key"" = ? AND COALESCE(graph_id, '') = ''", "p:5000", "name")
    Set tL = ##class(%SQL.Statement).%ExecDirect(, "SELECT 1 FROM Graph_KG.rdf_labels WHERE s = ? AND label = ? AND COALESCE(graph_id, '') = ''", "p:5000", "Probe")
    Quit tP.%SQLCODE _ "," _ tL.%SQLCODE
}

}
'''

ROUTES = {"stats_api": "ViaStatsApi", "embedded": "ViaEmbedded", "nopriv": "ViaNoPriv"}


def _msn():
    from tests.e2e import gate

    return gate._msn()


def _load_probe(native):
    from iris_vector_graph._engine.class_deploy import _error_text, _invoke, _ok

    stream = native.classMethodObject("%Stream.GlobalCharacter", "%New")
    _invoke(stream, "Write", PROBE.strip() + "\n")
    _invoke(stream, "Rewind")
    status = native.classMethodValue("%SYSTEM.OBJ", "LoadStream", stream, "ck-d")
    assert _ok(native, status), _error_text(native, status)


def _rows(conn, sql, params=()):
    cur = conn.cursor()
    try:
        cur.execute(sql, list(params))
        return [tuple(str(v) if v is not None else None for v in r) for r in cur.fetchall()]
    finally:
        cur.close()


def _stats(conn) -> dict:
    """Each table's last statistics: (extent size, user, end time) and the selectivity of `s`."""
    out = {}
    for table, cls in CLASSES.items():
        last = _rows(conn, "SELECT TOP 1 ID, ExtentSize, UserName, EndTime FROM %ExtentMgr.TableStatsInfo "
                           "WHERE TableStats = ? ORDER BY EndTime DESC", [cls])
        if not last:
            out[table] = None
            continue
        sid, size, user, end = last[0]
        sel = _rows(conn, "SELECT Selectivity FROM %ExtentMgr.FieldStatsInfo WHERE TableStatsInfo = ? AND Name = ?",
                    [sid, "s"])
        out[table] = {"extent": int(size), "user": user, "end": end, "s_selectivity": sel[0][0] if sel else None}
    return out


def _plan(conn, sql) -> dict:
    text = " ".join(r[0] or "" for r in _rows(conn, "EXPLAIN " + sql))
    maps = re.findall(r"(?:index|master) map ([\w.]+)", text)
    cost = re.findall(r"[Cc]ost[^0-9]{0,12}(\d+)", text)
    return {"maps": sorted(set(maps)), "cost": cost[0] if cost else None}


def _plans(conn) -> dict:
    return {k: _plan(conn, sql) for k, sql in LOOKUPS.items()}


def _cached(conn) -> dict:
    """The statement index's entries for each lookup as Dynamic SQL prepared it (the text holds the table and a `?`
    for `s`): plan timestamp and the maps the plan reads."""
    out = {}
    for name, table in (("SetProp", "rdf_props"), ("AddLabel", "rdf_labels")):
        rows = _rows(conn, "SELECT Statement, Timestamp, Plan FROM INFORMATION_SCHEMA.STATEMENTS "
                           "WHERE Statement [ ? ORDER BY Timestamp DESC", [table])
        hits = [r for r in rows if "COALESCE" in (r[0] or "").upper() and "?" in (r[0] or "")]
        out[name] = [{"statement": (r[0] or "")[:110], "timestamp": r[1],
                      "maps": sorted(set(re.findall(r"(?:index|master) map ([\w.]+)", r[2] or "")))}
                     for r in hits[:3]]
    return out


def _audit(user: str, since: str) -> list:
    import iris

    conn = iris.connect("localhost", PORT, "%SYS", "_SYSTEM", "SYS")
    try:
        return _rows(conn, "SELECT UTCTimeStamp, EventSource, EventType, Event, Description FROM %SYS.Audit "
                           "WHERE Username = ? AND UTCTimeStamp >= ? ORDER BY UTCTimeStamp", [user, since])
    finally:
        conn.close()


def _grow(conn, ns, n=12_000):
    """n nodes through bulk_create_nodes on an engine that knows no capabilities: the SQL path, which tunes
    nothing, so the statistics stay setup's (taken empty)."""
    from iris_vector_graph import IRISGraphEngine

    engine = IRISGraphEngine(conn, embedding_dimension=768, namespace=ns)
    for start in range(0, n, 2000):
        engine.bulk_create_nodes([{"id": f"p:{i}", "labels": ["Probe"], "properties": {"name": f"n{i}", "k": str(i)}}
                                  for i in range(start, start + 2000)])


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_route(route, capsys):
    import iris

    msn = _msn()
    ns = f"IVG470RTP{route.upper().replace('_', '')}"
    msn.drop(ns)
    msn.make(ns)
    user = None
    try:
        msn.install_ivg(ns)
        aconn = iris.connect("localhost", PORT, ns, "_SYSTEM", "SYS")
        admin = iris.createIRIS(aconn)
        _load_probe(admin)
        _grow(aconn, ns)
        rec = {"route": route, "ns": ns, "rows": {t: int(_rows(aconn, f"SELECT COUNT(*) FROM Graph_KG.{t}")[0][0])
                                                  for t in TABLES}}
        rec["stats_before"] = _stats(aconn)
        rec["plans_before"] = _plans(aconn)

        user = rr.make_reader(TAG, rr.reading_resources(database="RW", namespace=ns),
                              sql_privileges=("SELECT", "EXECUTE", "INSERT", "UPDATE", "DELETE"), namespace=ns)
        since = _rows(aconn, "SELECT CAST(GETUTCDATE() AS VARCHAR(30))")[0][0]
        wconn = rr.connect(user, rr.PASSWORD, namespace=ns)
        w = iris.createIRIS(wconn)
        rec["lookups"] = str(w.classMethodValue("IVGProbe.Tune", "Lookups"))
        rec["cached_before"] = _cached(aconn)
        rec["grefs_before"] = json.loads(str(w.classMethodValue("IVGProbe.Tune", "LookupGrefs")))

        rec["dynamic"] = {t: json.loads(str(w.classMethodValue("IVGProbe.Tune", "ViaDynamic", t))) for t in TABLES}
        rec["stats_after_dynamic"] = _stats(aconn)
        rec["result"] = {t: json.loads(str(w.classMethodValue("IVGProbe.Tune", ROUTES[route], t))) for t in TABLES}
        rec["stats_after"] = _stats(aconn)
        rec["plans_after"] = _plans(aconn)
        # the same process, the same statement text: a kept cached plan reads as many globals as before
        rec["grefs_after"] = json.loads(str(w.classMethodValue("IVGProbe.Tune", "LookupGrefs")))
        rec["cached_after"] = _cached(aconn)

        # the same API called by the role itself over the Native API, no IVG or probe class in between
        direct = {}
        try:
            sc = w.classMethodValue("%SYSTEM.SQL.Stats.Table", "GatherTableStats", "Graph_KG.nodes")
            direct["stats_api"] = {"status": str(sc)[:200],
                                   "ok": bool(admin.classMethodValue("%SYSTEM.Status", "IsOK", sc))}
        except Exception as exc:  # recorded: whether the role may call it is the question
            direct["stats_api"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        try:
            rs = w.classMethodObject("%SQL.Statement", "%ExecDirectNoPriv", None, "TUNE TABLE Graph_KG.nodes")
            direct["nopriv"] = {"sqlcode": rs.get("%SQLCODE"), "message": rs.get("%Message")}
        except Exception as exc:  # recorded, as above
            direct["nopriv"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        rec["direct_from_native"] = direct
        rec["stats_after_direct"] = _stats(aconn)
        wconn.close()

        cur = aconn.cursor()
        for t in TABLES:
            cur.execute(f"TUNE TABLE Graph_KG.{t}")
        cur.close()
        rec["stats_admin"] = _stats(aconn)
        rec["grefs_admin"] = json.loads(str(admin.classMethodValue("IVGProbe.Tune", "LookupGrefs")))
        # whether %ExecDirectNoPriv runs TUNE TABLE at all (as the administrator, who may)
        rec["nopriv_as_admin"] = json.loads(str(admin.classMethodValue("IVGProbe.Tune", "ViaNoPriv", "nodes")))
        rec["plans_admin"] = _plans(aconn)
        rec["audit"] = _audit(user, since)
        aconn.close()
        with capsys.disabled():
            print("\nPROBE " + json.dumps(rec, default=str))
        assert all(r["ok"] is False and str(r["code"]) == "-99" for r in rec["dynamic"].values()), rec["dynamic"]
        assert rec["stats_after_dynamic"] == rec["stats_before"]
    finally:
        if user is not None:
            rr.drop_reader(TAG, namespace=ns)
        msn.drop(ns)

