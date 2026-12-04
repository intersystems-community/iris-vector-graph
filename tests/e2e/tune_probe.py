"""The probe class the 4.8.0 table-statistics measurements load into a scratch namespace (tests only, dropped with
the namespace): a route to take a table's statistics, by name, and the warm global references of the ledger's two
lookups (Graph.KG.LedgerApply SetProp and AddLabel) as a commit's process runs them.

Used by tests/e2e/test_480_tune_privilege_probe_e2e.py and tests/e2e/test_480_retune_growth_e2e.py.
"""

from __future__ import annotations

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


def load_probe(native):
    from iris_vector_graph._engine.class_deploy import _error_text, _invoke, _ok

    stream = native.classMethodObject("%Stream.GlobalCharacter", "%New")
    _invoke(stream, "Write", PROBE.strip() + "\n")
    _invoke(stream, "Rewind")
    status = native.classMethodValue("%SYSTEM.OBJ", "LoadStream", stream, "ck-d")
    assert _ok(native, status), _error_text(native, status)
