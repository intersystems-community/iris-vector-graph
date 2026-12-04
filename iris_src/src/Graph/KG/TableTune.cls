/// 4.8.0: the graph tables' statistics taken again as writes grow them.
///
/// Schema setup tunes the tables while they are empty, and the optimizer keeps planning from those statistics.
/// The ledger's per-node lookups (Graph.KG.LedgerApply SetProp, AddLabel: WHERE s = ? AND key = ?) are then
/// answered from idx_props_key and idx_labels_label, every row holding that key or label: a 1,000-node commit
/// took 5.4 s at 10,000 nodes, 22 s at 50,000 and 81 s at 200,000, and 0.42 s at each size once the tables were
/// tuned (measured on 2026.3, mac-studio, 2026-12-03).
///
/// AfterWrite runs after a write has committed (Graph.KG.Ledger.CommitAs after TCOMMIT; Python's bulk_create_nodes
/// after its commit). It reads each table's size, and tunes a table that has reached the size at which it is due:
/// FIRST rows, then FACTOR times the rows it was last tuned at. The check reads two globals a table and writes
/// nothing; a tune runs only when one is due.
///
/// A table's size is the highest row ID in its data global (the storage's DataLocation; IVG's tables number their
/// rows with $Sequence): never fewer than the rows there. A deleted row below the highest still counts, so a table
/// that churns is tuned a little early, which costs one tune. The ID counter itself is not used: $Sequence
/// reserves a range of IDs for each process, so the counter runs ahead of the rows by that range.
/// A size below half the rows a table was last tuned at (the table emptied, or dropped and made again) starts its
/// state again from FIRST.
///
/// State, one node a table: ^IVG.TableTune("t", schema, table) =
///   $ListBuild(data global, rows due at ("" never), rows last tuned at, last tuned at (UTC), seconds it took,
///              last error, rows at that error)
/// ^IVG.TableTune("cfg", "first" | "factor") override FIRST and FACTOR (a factor below 2 tunes a table once).
/// ^IVG.TableTune("lock", schema) is locked while a process tunes; another process that finds it held tunes nothing
/// and leaves the table due, so the next write that finds the lock free tunes it.
///
/// The tune is $SYSTEM.SQL.Stats.Table.GatherTableStats, what TUNE TABLE does without its SQL privilege check: TUNE
/// TABLE needs %ALTER_TABLE, an admin privilege on every table of the namespace, which ADMIN_GUIDE section 3's writing
/// role does not hold (its commits failed with SQLCODE -99). GatherTableStats needs nothing beyond what that role
/// holds, and the role can call it over the Native API itself, so tuning here gives a user no power it lacked.
/// Measured on 2026.3: the same statistics and plans as an administrator's TUNE TABLE, and the cached plans of the
/// tuned table replaced as TUNE TABLE replaces them (the ledger's SetProp lookup, warm, 24,006 global references
/// before and 8 after). Gather makes the null device current while it runs, because it writes its log to the current device.
///
/// A tune that fails leaves the commit as it was (it has committed). The failure is in the state, in the answer
/// (failed) and in messages.log, and the table is due again at twice the rows it failed at, so a tune that cannot
/// succeed is not tried on every write.
Class Graph.KG.TableTune Extends %RegisteredObject [ Final ]
{

/// The tables the ledger's lookups, its foreign-key checks and the node loaders read by subject or node id.
Parameter TABLES = "nodes,rdf_edges,rdf_labels,rdf_props,rdf_reifications";

/// A table is first tuned when its size reaches this.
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
/// "failed": [{"table", "rows", "error"}], "busy"}. Never throws. pTables (comma-separated) checks those tables
/// instead of TABLES.
ClassMethod AfterWrite(pSchema As %String = "Graph_KG", pTables As %String = "") As %String
{
    If $TLevel > 0 Quit ""
    Set tTables = $Select(pTables = "": ..#TABLES, 1: pTables)
    Set tOut = ""
    Try {
        Set tDue = ""
        For tI = 1:1:$Length(tTables, ",") {
            Set tTable = $Piece(tTables, ",", tI)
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

/// Whether pTable's size has reached the rows it is due at.
ClassMethod IsDue(pSchema As %String, pTable As %String) As %Boolean
{
    Set tState = ..State(pSchema, pTable)
    Set tLoc = $ListGet(tState, 1)
    If tLoc = "" Return 0
    Set tRows = ..Size(tLoc)
    If (tRows * 2) < +$ListGet(tState, 3) {
        // the table was emptied, or dropped and made again under the same global
        Kill ^IVG.TableTune("t", pSchema, pTable)
        Set tState = ..State(pSchema, pTable)
    }
    Set tDue = $ListGet(tState, 2)
    Return (tDue '= "") && (tRows >= tDue)
}

/// The highest row ID in data global pLoc: 0 for an empty table. One global reference.
ClassMethod Size(pLoc As %String) As %Integer
{
    Quit +$Order(@pLoc@(""), -1)
}

/// pTable's state, found (once in a process, when its data global holds nothing) when there is none.
ClassMethod State(pSchema As %String, pTable As %String) As %List
{
    Set tState = $Get(^IVG.TableTune("t", pSchema, pTable))
    If tState '= "" {
        Set tLoc = $ListGet(tState, 1)
        If (tLoc '= "") && $Data(@tLoc) Return tState
        // an empty table, one whose rows are not numbered, or one made again under another global: once a process
        If $Data(^||IVG.TableTune(pSchema, pTable)) Return tState
    }
    Set ^||IVG.TableTune(pSchema, pTable) = 1
    Set tLoc = ..DataOf(pSchema, pTable)
    If (tState '= "") && ($ListGet(tState, 1) = tLoc) Return tState
    Set tState = $ListBuild(tLoc, ..First(), 0, "", "", "", "")
    Set ^IVG.TableTune("t", pSchema, pTable) = tState
    Return tState
}

/// The global holding pSchema.pTable's rows by ID, or "" when the table is not there or IRIS does not number its rows.
ClassMethod DataOf(pSchema As %String, pTable As %String) As %String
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
    Return tStorage.DataLocation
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

/// Take pSchema.pTable's statistics (GatherTableStats) and record it in the state and in pReport.
ClassMethod TuneOne(pSchema As %String, pTable As %String, pReport As %DynamicObject)
{
    Set tState = ..State(pSchema, pTable)
    Set tLoc = $ListGet(tState, 1)
    Set tRows = ..Size(tLoc)
    Set tStart = $ZHorolog
    Set tError = ""
    Try {
        Set tSC = ..Gather(pSchema _ "." _ pTable)
        If $$$ISERR(tSC) Set tError = $SYSTEM.Status.GetErrorText(tSC)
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
    Do ..Log("GatherTableStats(" _ pSchema _ "." _ pTable _ ") at " _ tRows _ " rows failed (tried again at " _ tRetry _ " rows): " _ tError)
    Do pReport.failed.%Push({"table": (pTable), "rows": (tRows), "error": (tError)})
}

/// GatherTableStats(pQualified) with the current device the null device, and the caller's device in use again
/// after. With no log file it writes its log ("Starting statistics collection using block sampling ...") to the
/// current device, which an `iris session` user sees; with one, it left the process off the device a Native API
/// caller's connection is (the next call failed: communication timed out). Measured on 2026.3.
ClassMethod Gather(pQualified As %String) As %Status
{
    Set tIO = $IO, tNull = $Select($ZVersion(1) = 2: "//./nul", 1: "/dev/null")
    Open tNull:"W":1
    If '$Test Quit $$$ERROR($$$GeneralError, "the null device " _ tNull _ " could not be opened, so no statistics were taken")
    Use tNull
    Try {
        Set tSC = $SYSTEM.SQL.Stats.Table.GatherTableStats(pQualified)
    } Catch ex {
        Set tSC = ex.AsStatus()
    }
    Use tIO
    Close tNull
    Quit tSC
}

/// Each graph table's state as JSON: {"schema", "first", "factor", "tables": [{"table", "global", "rows", "due",
/// "tuned_rows", "tuned_at", "seconds", "error", "error_rows"}]}. pTables as AfterWrite's.
ClassMethod Status(pSchema As %String = "Graph_KG", pTables As %String = "") As %String
{
    Set tTables = $Select(pTables = "": ..#TABLES, 1: pTables)
    Set tOut = {"schema": (pSchema), "first": (..First()), "factor": (..Factor()), "tables": []}
    For tI = 1:1:$Length(tTables, ",") {
        Set tTable = $Piece(tTables, ",", tI)
        Set tState = ..State(pSchema, tTable)
        Set tLoc = $ListGet(tState, 1)
        Set tRow = {"table": (tTable), "global": (tLoc)}
        Do tRow.%Set("rows", $Select(tLoc = "": 0, 1: ..Size(tLoc)), "number")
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
