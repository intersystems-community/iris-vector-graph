/// 4.8.0: the graph tables' statistics taken again as writes grow them.
///
/// Schema setup tunes the tables while they are empty, and the optimizer keeps planning from those statistics.
/// The ledger's per-node lookups (Graph.KG.LedgerApply SetProp, AddLabel: WHERE s = ? AND key = ?) are then
/// answered from idx_props_key and idx_labels_label, every row holding that key or label: a 1,000-node commit
/// took 5.4 s at 10,000 nodes, 22 s at 50,000 and 81 s at 200,000, and 0.42 s at each size once the tables were
/// tuned (measured on 2026.3, mac-studio, 2026-12-03).
///
/// AfterWrite runs after a write has committed (Graph.KG.Ledger.CommitAs after TCOMMIT; Python's bulk_create_nodes
/// after its commit). It reads each table's row counter, and tunes a table whose counter has reached the size at
/// which it is due: FIRST rows, then FACTOR times the rows it was last tuned at. The check reads two globals a table
/// and writes nothing; a tune runs only when one is due.
///
/// The row counter is the table's ID counter (the storage's IdLocation, $Sequence for an IVG table): the number of
/// rows ever inserted, never fewer than the rows there. A deleted row still counts, so a table that churns is tuned
/// a little early, which costs one TUNE TABLE.
///
/// State, one node a table: ^IVG.TableTune("t", schema, table) =
///   $ListBuild(counter global, rows due at ("" never), rows last tuned at, last tuned at (UTC), seconds it took,
///              last error, rows at that error)
/// ^IVG.TableTune("cfg", "first" | "factor") override FIRST and FACTOR (a factor below 2 tunes a table once).
/// ^IVG.TableTune("lock", schema) is locked while a process tunes; another process that finds it held tunes nothing
/// and leaves the table due, so the next write that finds the lock free tunes it.
///
/// A tune that fails leaves the commit as it was (it has committed). The failure is in the state, in the answer
/// (failed) and in messages.log, and the table is due again at twice the rows it failed at, so a tune that cannot
/// succeed (a user without %ALTER on the table) is not tried on every write.
Class Graph.KG.TableTune Extends %RegisteredObject [ Final ]
{

/// The tables the ledger's lookups, its foreign-key checks and the node loaders read by subject or node id.
Parameter TABLES = "nodes,rdf_edges,rdf_labels,rdf_props,rdf_reifications";

/// A table is first tuned when its row counter reaches this.
Parameter FIRST = 10000;

/// Then each time it reaches FACTOR times the rows it was last tuned at.
Parameter FACTOR = 10;

ClassMethod First() As %Integer
{
    Quit +$Get(^IVG.TableTune("cfg", "first"), ..#FIRST)
}

ClassMethod Factor() As %Integer
{
    Quit +$Get(^IVG.TableTune("cfg", "factor"), ..#FACTOR)
}

/// The rows at which a table tuned at pRows is due again: "" (never) when the factor is below 2.
ClassMethod NextDue(pRows As %Integer) As %String
{
    Set tFactor = ..Factor()
    If tFactor < 2 Quit ""
    Set tNext = pRows * tFactor
    If tNext < ..First() Set tNext = ..First()
    Quit tNext
}

/// Tune each graph table of pSchema that is due. Answers "" when none was due (or a transaction is open: a tune
/// waits for a write outside one), else JSON {"schema", "tuned": [{"table", "rows", "seconds"}],
/// "failed": [{"table", "rows", "error"}], "busy"}. Never throws.
ClassMethod AfterWrite(pSchema As %String = "Graph_KG") As %String
{
    If $TLevel > 0 Quit ""
    Set tOut = ""
    Try {
        Set tDue = ""
        For tI = 1:1:$Length(..#TABLES, ",") {
            Set tTable = $Piece(..#TABLES, ",", tI)
            If ..IsDue(pSchema, tTable) Set tDue = tDue _ $ListBuild(tTable)
        }
        If tDue '= "" Set tOut = ..TuneDue(pSchema, tDue)
    } Catch ex {
        Set tError = ex.DisplayString()
        Do ..Log("the check of " _ pSchema _ "'s tables failed: " _ tError)
        Set tReport = {"schema": (pSchema), "tuned": [], "failed": [], "busy": false}
        Do tReport.failed.%Push({"table": "", "rows": 0, "error": (tError)})
        Set tOut = tReport.%ToJSON()
    }
    Quit tOut
}

/// Whether pTable's row counter has reached the rows it is due at.
ClassMethod IsDue(pSchema As %String, pTable As %String) As %Boolean
{
    Set tState = ..State(pSchema, pTable)
    Set tLoc = $ListGet(tState, 1)
    If tLoc = "" Return 0
    Set tRows = +$Get(@tLoc)
    If tRows < +$ListGet(tState, 3) {
        // the counter went back: the table was dropped and made again under the same global
        Kill ^IVG.TableTune("t", pSchema, pTable)
        Set tState = ..State(pSchema, pTable)
    }
    Set tDue = $ListGet(tState, 2)
    Return (tDue '= "") && (tRows >= tDue)
}

/// pTable's state, found (once in a process, when its counter global holds nothing) when there is none.
ClassMethod State(pSchema As %String, pTable As %String) As %List
{
    Set tState = $Get(^IVG.TableTune("t", pSchema, pTable))
    If tState '= "" {
        Set tLoc = $ListGet(tState, 1)
        If (tLoc '= "") && $Data(@tLoc) Return tState
        // an empty table, one with no counter, or one made again under another global: asked once a process
        If $Data(^||IVG.TableTune(pSchema, pTable)) Return tState
    }
    Set ^||IVG.TableTune(pSchema, pTable) = 1
    Set tLoc = ..CounterOf(pSchema, pTable)
    If (tState '= "") && ($ListGet(tState, 1) = tLoc) Return tState
    Set tState = $ListBuild(tLoc, ..First(), 0, "", "", "", "")
    Set ^IVG.TableTune("t", pSchema, pTable) = tState
    Return tState
}

/// The global holding pSchema.pTable's ID counter, or "" when the table is not there or its IDs are not counted.
ClassMethod CounterOf(pSchema As %String, pTable As %String) As %String
{
    Set tMeta = ""
    If '$SYSTEM.SQL.Schema.TableExists(pSchema _ "." _ pTable, .tMeta) Return ""
    Set tClass = $ListGet(tMeta, 3)
    If tClass = "" Return ""
    Set tDef = ##class(%Dictionary.CompiledClass).%OpenId(tClass, 0)
    If '$IsObject(tDef) Return ""
    Set tStorage = ##class(%Dictionary.CompiledStorage).%OpenId(tClass _ "||" _ tDef.StorageStrategy, 0)
    If '$IsObject(tStorage) Return ""
    If $ListFind($ListBuild("sequence", "increment"), $ZConvert(tStorage.IdFunction, "L")) = 0 Return ""
    Return tStorage.IdLocation
}

/// Tune the tables of pDue ($List) still due once this process holds the schema's lock.
ClassMethod TuneDue(pSchema As %String, pDue As %List) As %String
{
    Set tReport = {"schema": (pSchema), "tuned": [], "failed": [], "busy": false}
    Lock +^IVG.TableTune("lock", pSchema):0
    If '$Test {
        Do tReport.%Set("busy", 1, "boolean")
        Return tReport.%ToJSON()
    }
    Try {
        Set tPtr = 0
        While $ListNext(pDue, tPtr, tTable) {
            // another process may have tuned it between the check and the lock
            If '..IsDue(pSchema, tTable) Continue
            Do ..TuneOne(pSchema, tTable, tReport)
        }
    } Catch ex {
        Set tError = ex.DisplayString()
        Do ..Log("tuning " _ pSchema _ "'s tables failed: " _ tError)
        Do tReport.failed.%Push({"table": "", "rows": 0, "error": (tError)})
    }
    Lock -^IVG.TableTune("lock", pSchema)
    Return tReport.%ToJSON()
}

/// TUNE TABLE pSchema.pTable and record it in the state and in pReport.
ClassMethod TuneOne(pSchema As %String, pTable As %String, pReport As %DynamicObject)
{
    Set tState = ..State(pSchema, pTable)
    Set tLoc = $ListGet(tState, 1)
    Set tRows = +$Get(@tLoc)
    Set tStart = $ZHorolog
    Set tError = ""
    Try {
        Set tRS = ##class(%SQL.Statement).%ExecDirect(, "TUNE TABLE " _ pSchema _ "." _ pTable)
        If tRS.%SQLCODE < 0 Set tError = "SQLCODE " _ tRS.%SQLCODE _ ": " _ tRS.%Message
    } Catch ex {
        Set tError = ex.DisplayString()
    }
    Set tSeconds = $FNumber($ZHorolog - tStart, "", 3)
    If tError = "" {
        Set $List(tState, 2, 5) = $ListBuild(..NextDue(tRows), tRows, $ZDateTime($ZTimeStamp, 3, 1, 3), tSeconds)
        Set ^IVG.TableTune("t", pSchema, pTable) = tState
        Do pReport.tuned.%Push({"table": (pTable), "rows": (tRows), "seconds": (+tSeconds)})
        Quit
    }
    Set tRetry = tRows * 2
    If tRetry < ..First() Set tRetry = ..First()
    Set $List(tState, 2) = tRetry
    Set $List(tState, 6, 7) = $ListBuild(tError, tRows)
    Set ^IVG.TableTune("t", pSchema, pTable) = tState
    Do ..Log("TUNE TABLE " _ pSchema _ "." _ pTable _ " at " _ tRows _ " rows failed (tried again at " _ tRetry _ " rows): " _ tError)
    Do pReport.failed.%Push({"table": (pTable), "rows": (tRows), "error": (tError)})
}

/// Each graph table's state as JSON: {"schema", "first", "factor", "tables": [{"table", "counter", "rows", "due",
/// "tuned_rows", "tuned_at", "seconds", "error", "error_rows"}]}.
ClassMethod Status(pSchema As %String = "Graph_KG") As %String
{
    Set tOut = {"schema": (pSchema), "first": (..First()), "factor": (..Factor()), "tables": []}
    For tI = 1:1:$Length(..#TABLES, ",") {
        Set tTable = $Piece(..#TABLES, ",", tI)
        Set tState = ..State(pSchema, tTable)
        Set tLoc = $ListGet(tState, 1)
        Set tRow = {"table": (tTable), "counter": (tLoc)}
        Do tRow.%Set("rows", $Select(tLoc = "": 0, 1: +$Get(@tLoc)), "number")
        Set tDue = $ListGet(tState, 2)
        Do tRow.%Set("due", tDue, $Select(tDue = "": "null", 1: "number"))
        Do tRow.%Set("tuned_rows", +$ListGet(tState, 3), "number")
        Do tRow.%Set("tuned_at", $ListGet(tState, 4))
        Do tRow.%Set("seconds", +$ListGet(tState, 5), "number")
        Do tRow.%Set("error", $ListGet(tState, 6))
        Do tRow.%Set("error_rows", +$ListGet(tState, 7), "number")
        Do tOut.tables.%Push(tRow)
    }
    Quit tOut.%ToJSON()
}

/// Forget pSchema's state (tests, and an operator who wants every table checked again from FIRST).
ClassMethod Reset(pSchema As %String = "Graph_KG") As %Status
{
    Kill ^IVG.TableTune("t", pSchema)
    Kill ^||IVG.TableTune(pSchema)
    Quit $$$OK
}

/// A warning in messages.log. A process that may not write there (WriteToConsoleLog refused) still has the state
/// and the answer, which say the same; the refusal is not let out of a commit that has committed.
ClassMethod Log(pText As %String)
{
    Try {
        Do ##class(%SYS.System).WriteToConsoleLog("IVG Graph.KG.TableTune: " _ pText, 0, 1)
    } Catch ex {
        Try {
            Set ^IVG.TableTune("logfail") = $ListBuild($ZDateTime($ZTimeStamp, 3, 1, 3), ex.DisplayString(), pText)
        } Catch {
            // nowhere left to write: the caller's answer (failed) is the record
        }
    }
}

}
