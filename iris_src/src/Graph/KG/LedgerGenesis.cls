/// Spec 213 — genesis capture and adoption (R8).
///
/// Capture(): scans the canonical tables in a deterministic order and emits mutation
/// records describing the whole structural graph, assigning a statement identity to
/// every relationship. Runs inside Graph.KG.Ledger.Enable's transaction.
///
/// Adopt(): writes records for a client-computed divergence WITHOUT touching the
/// canonical tables (the mutations already happened as unrecorded writes). Assigns
/// statement identities to adopted live relationships and closes statements whose
/// rows disappeared. Runs inside Graph.KG.Ledger.Commit's transaction (kind=adoption).
Class Graph.KG.LedgerGenesis Extends %RegisteredObject
{

ClassMethod Capture(pSeq As %Integer, pSchema As %String, ByRef pRecords, ByRef pFirst As %String, ByRef pLast As %String) As %String
{
    Set pRecords = $Get(pRecords, 0)
    // Every scan below is the statement verify() sends (replay.canonical_selects): no ORDER BY, and the rows are put
    // in order here (Scan). An ORDER BY on an index's leading columns is read through that index, and a row inserted
    // %NOINDEX (BulkLoader.load_edges) is in none of them: the genesis did not record a bulk-loaded edge while
    // verify() read it from the data and called it an unrecorded write on an untouched ledger (4.7.3).
    // nodes, labels and properties are per graph (4.7.2): a named graph's record names its graph, the default
    // graph's has none. Before 4.7.2 every record had none, so a node only a named graph held was recorded as
    // the default graph's, and verify() read the tables the same way and called them equal.
    // nodes: ordered by node_id, graph_id
    Set tErr = ..Scan("SELECT node_id, graph_id FROM " _ pSchema _ ".nodes", $ListBuild(1, 2), "node")
    If tErr '= "" {
        Kill ^||IVG.GenesisScan
        Return tErr
    }
    Set tRef = $Query(^||IVG.GenesisScan(""))
    While tRef '= "" {
        Set tRow = @tRef
        Set tRef = $Query(@tRef)
        Do ##class(Graph.KG.LedgerApply).Rec(.pRecords, "create_node", "node", $ListGet(tRow, 1), "", "N", "S", ..GraphOf($ListGet(tRow, 2)), "genesis")
    }
    // labels: ordered by s, label, graph_id
    Set tErr = ..Scan("SELECT s, label, graph_id FROM " _ pSchema _ ".rdf_labels", $ListBuild(1, 2, 3), "label")
    If tErr '= "" {
        Kill ^||IVG.GenesisScan
        Return tErr
    }
    Set tRef = $Query(^||IVG.GenesisScan(""))
    While tRef '= "" {
        Set tRow = @tRef
        Set tRef = $Query(@tRef)
        Do ##class(Graph.KG.LedgerApply).Rec(.pRecords, "add_label", "node", $ListGet(tRow, 1), $ListGet(tRow, 2), "N", "S", ..GraphOf($ListGet(tRow, 3)), "genesis")
    }
    // properties (reserved names excluded, FR-014b): ordered by s, key, graph_id (columns 1, 2, 4)
    Set tErr = ..Scan("SELECT s, ""key"", val, graph_id FROM " _ pSchema _ ".rdf_props", $ListBuild(1, 2, 4), "prop")
    If tErr '= "" {
        Kill ^||IVG.GenesisScan
        Return tErr
    }
    Set tRef = $Query(^||IVG.GenesisScan(""))
    While tRef '= "" {
        Set tRow = @tRef
        Set tRef = $Query(@tRef)
        Set tKey = $ListGet(tRow, 2)
        If ##class(Graph.KG.LedgerApply).IsReserved(tKey) Continue
        Do ##class(Graph.KG.LedgerApply).Rec(.pRecords, "set_prop", "node", $ListGet(tRow, 1), tKey, "N", "S" _ $ListGet(tRow, 3), ..GraphOf($ListGet(tRow, 4)), "genesis")
    }
    // relationships: ordered by s, p, o_id, graph_id
    Set tErr = ..Scan("SELECT s, p, o_id, graph_id, qualifiers FROM " _ pSchema _ ".rdf_edges", $ListBuild(1, 2, 3, 4), "edge")
    If tErr '= "" {
        Kill ^||IVG.GenesisScan
        Return tErr
    }
    Set tRef = $Query(^||IVG.GenesisScan(""))
    While tRef '= "" {
        Set tRow = @tRef
        Set tRef = $Query(@tRef)
        // A temporal edge's marked row (ADR-0009) is derived from the temporal store, not a governed
        // statement; verify's canonical read (replay.read_canonical) leaves it out, so the genesis does too
        // (4.6.0 R094: verify right after enable reported it as an unrecorded write).
        If ..TemporalMarked($ListGet(tRow, 5)) Continue
        Set tS = $ListGet(tRow, 1), tP = $ListGet(tRow, 2), tO = $ListGet(tRow, 3), tG = $ListGet(tRow, 4)
        Set tQuals = ##class(Graph.KG.LedgerApply).ParseQuals($ListGet(tRow, 5))
        Set tStmt = ##class(Graph.KG.LedgerApply).AllocStmt(pSeq, tS, tP, tO, tG, .pFirst, .pLast)
        // parallel statements (a tuple held by several rows) are told apart by their rows, bound below
        Set tM("x" _ tS, "x" _ tP, "x" _ tO, "x" _ tG, $Increment(tM)) = $ListBuild(tStmt, $ListGet(tRow, 5))
        Do ##class(Graph.KG.LedgerApply).Rec(.pRecords, "create_rel", "rel", tStmt, "", "N", "S" _ ##class(Graph.KG.LedgerApply).TupleJson(tS, tP, tO, tG), tG, "genesis")
        Kill tKeys
        Set tIter = tQuals.%GetIterator()
        While tIter.%GetNext(.tK, .tV) { Set tKeys(tK) = "" _ tV }
        Set tK = ""
        For {
            Set tK = $Order(tKeys(tK))
            Quit:tK=""
            Do ##class(Graph.KG.LedgerApply).Rec(.pRecords, "set_qual", "rel", tStmt, tK, "N", "S" _ tKeys(tK), tG, "genesis")
        }
    }
    Kill ^||IVG.GenesisScan
    Do ..BindParallel(pSchema, .tM)
    Return ""
}

/// A tuple that several rows hold has several statements, and the tuple does not say which row is which: bind each
/// statement to its row (slot 7 of its ("stmt") row, Graph.KG.LedgerApply.RowOfStmt) by the qualifiers it was
/// recorded with. Two rows with the same qualifiers are interchangeable, so either binding is right. A row an index
/// does not hold (%NOINDEX) is not found here and its statement keeps no row: it falls back to the tuple's first row.
/// pM(s, p, o, graph, n) = $LB(stmtId, raw qualifiers), keys prefixed "x".
ClassMethod BindParallel(pSchema As %String, ByRef pM) [ Private ]
{
    Set tA = ""
    For {
        Set tA = $Order(pM(tA))
        Quit:tA=""
        Set tB = ""
        For {
            Set tB = $Order(pM(tA, tB))
            Quit:tB=""
            Set tC = ""
            For {
                Set tC = $Order(pM(tA, tB, tC))
                Quit:tC=""
                Set tD = ""
                For {
                    Set tD = $Order(pM(tA, tB, tC, tD))
                    Quit:tD=""
                    Set tFirst = $Order(pM(tA, tB, tC, tD, ""))
                    If $Order(pM(tA, tB, tC, tD, tFirst)) = "" Continue
                    Set tS = $Extract(tA, 2, *), tP = $Extract(tB, 2, *), tO = $Extract(tC, 2, *)
                    Set tG = ..GraphOf($Extract(tD, 2, *))
                    If tG = "" {
                        Set tRS = ##class(Graph.KG.LedgerApply).Run("SELECT %ID, qualifiers FROM " _ pSchema _ ".rdf_edges WHERE s = ? AND p = ? AND o_id = ? AND COALESCE(graph_id, '') = ''", tS, tP, tO)
                    } Else {
                        Set tRS = ##class(Graph.KG.LedgerApply).Run("SELECT %ID, qualifiers FROM " _ pSchema _ ".rdf_edges WHERE s = ? AND p = ? AND o_id = ? AND graph_id = ?", tS, tP, tO, tG)
                    }
                    If tRS.%SQLCODE < 0 Continue
                    Kill tUsed
                    While tRS.%Next() {
                        Set tRowId = tRS.%GetData(1), tQ = tRS.%GetData(2)
                        Set tN = ""
                        For {
                            Set tN = $Order(pM(tA, tB, tC, tD, tN), 1, tEntry)
                            Quit:tN=""
                            If $Data(tUsed(tN)) || ($ListGet(tEntry, 2) '= tQ) Continue
                            Set tUsed(tN) = 1
                            Set tStmtRow = ^IVG.Ledger("stmt", $ListGet(tEntry, 1))
                            Set $List(tStmtRow, 7) = tRowId
                            Set ^IVG.Ledger("stmt", $ListGet(tEntry, 1)) = tStmtRow
                            Quit
                        }
                    }
                }
            }
        }
    }
}

/// Read every row of pSql into ^||IVG.GenesisScan, ordered by the columns pKeys names (column numbers in the select
/// list, 2 to 4 of them). The statement carries no ORDER BY, so the rows are the ones verify() reads whatever indexes
/// hold them. Each key is prefixed so that a number-like id sorts as the text SQL sorts it (not as a numeric
/// subscript) and an empty value is a legal subscript; the last subscript is the row's position, so two rows with one
/// key (one relationship under two ekeys) are both kept. Answers "" or an error response; the caller walks the global
/// with $Query and kills it.
ClassMethod Scan(pSql As %String, pKeys As %List, pWhat As %String) As %String [ Private ]
{
    Kill ^||IVG.GenesisScan
    Set tRS = ##class(Graph.KG.LedgerApply).Run(pSql)
    If tRS.%SQLCODE < 0 Return ##class(Graph.KG.Ledger).Err("inconsistent", "genesis " _ pWhat _ " scan failed: " _ tRS.%Message)
    Set tCols = tRS.%ResultColumnCount
    Set tN = 0
    While tRS.%Next() {
        Set tN = tN + 1
        Set tRow = ""
        For tI = 1:1:tCols { Set tRow = tRow _ $ListBuild(tRS.%GetData(tI)) }
        Set tK1 = "x" _ $ListGet(tRow, $ListGet(pKeys, 1)), tK2 = "x" _ $ListGet(tRow, $ListGet(pKeys, 2))
        If $ListLength(pKeys) = 2 {
            Set ^||IVG.GenesisScan(tK1, tK2, tN) = tRow
        } Else {
            Set tK3 = "x" _ $ListGet(tRow, $ListGet(pKeys, 3))
            If $ListLength(pKeys) = 3 {
                Set ^||IVG.GenesisScan(tK1, tK2, tK3, tN) = tRow
            } Else {
                Set ^||IVG.GenesisScan(tK1, tK2, tK3, "x" _ $ListGet(tRow, $ListGet(pKeys, 4)), tN) = tRow
            }
        }
    }
    If tRS.%SQLCODE < 0 Return ##class(Graph.KG.Ledger).Err("inconsistent", "genesis " _ pWhat _ " scan failed: " _ tRS.%Message)
    Return ""
}

/// A row's graph as a record names it: "" for the default graph, which SQL spells '' and IRIS may store as
/// $Char(0) (replay._graph_key reads every spelling as the default graph).
ClassMethod GraphOf(pGraphId As %String) As %String [ Private ]
{
    Return $Translate(pGraphId, $Char(0), "")
}

/// 1 when a row's qualifiers carry the JSON boolean marker {"temporal": true}: the same test
/// replay.read_canonical applies (a qualifier temporal of 1 or "true" is an ordinary qualifier).
/// Qualifiers that are not a JSON object are not marked.
ClassMethod TemporalMarked(pRaw As %String) As %Boolean [ Private ]
{
    If (pRaw = "") || (pRaw = $Char(0)) Return 0
    Try {
        Set tObj = {}.%FromJSON(pRaw)
        If '$IsObject(tObj) || ('tObj.%IsA("%DynamicObject")) Return 0
        Return (tObj.%GetTypeOf("temporal") = "boolean") && tObj.%Get("temporal")
    } Catch {
        // not JSON: an ordinary (unmarked) qualifier text, as ParseQuals treats it
        Return 0
    }
}

/// pItems: array of record-shaped objects
///   {"op","entity_kind","entity_id","attr","prior","new","graph"}
/// For create_rel the entity_id is ignored and "new" must be the tuple JSON; the server
/// assigns the identity. For delete_rel the entity_id is the statement identity to close.
ClassMethod Adopt(pItems As %DynamicArray, pSeq As %Integer, pSchema As %String, ByRef pRecords, ByRef pFirst As %String, ByRef pLast As %String) As %String
{
    Set pRecords = $Get(pRecords, 0)
    If '$IsObject(pItems) Return ##class(Graph.KG.Ledger).Err("failed_op", "adoption payload must be an array", "", 0)
    Kill tStmtByTuple
    For tI = 0:1:(pItems.%Size() - 1) {
        Set tItem = pItems.%Get(tI)
        If '$IsObject(tItem) Return ##class(Graph.KG.Ledger).Err("failed_op", "adoption item is not an object", "", tI)
        Set tOp = ##class(Graph.KG.Ledger).MetaGet(tItem, "op", "")
        Set tKind = ##class(Graph.KG.Ledger).MetaGet(tItem, "entity_kind", "")
        Set tId = ##class(Graph.KG.Ledger).MetaGet(tItem, "entity_id", "")
        Set tAttr = ##class(Graph.KG.Ledger).MetaGet(tItem, "attr", "")
        Set tG = ##class(Graph.KG.Ledger).MetaGet(tItem, "graph", "")
        Set tPrior = $Select(tItem.%IsDefined("prior") && (tItem.%GetTypeOf("prior") '= "null"): "S" _ tItem.%Get("prior"), 1: "N")
        Set tNew = $Select(tItem.%IsDefined("new") && (tItem.%GetTypeOf("new") '= "null"): "S" _ tItem.%Get("new"), 1: "N")
        // spec 265: the difference resolves an item the ledger holds as unreadable (a live value where it says it
        // could not be read): the record says so, and the item is no longer unreadable
        Set tResolves = tItem.%IsDefined("prior_unreadable") && tItem.%Get("prior_unreadable")
        Set tFlags = "adoption" _ $Select(tResolves: ",prior_unreadable", 1: "")
        If tOp = "create_rel" {
            Set tT = {}.%FromJSON($Extract(tNew, 2, *))
            Set tS = ##class(Graph.KG.Ledger).MetaGet(tT, "s", ""), tP = ##class(Graph.KG.Ledger).MetaGet(tT, "p", "")
            Set tO = ##class(Graph.KG.Ledger).MetaGet(tT, "o", ""), tTG = ##class(Graph.KG.Ledger).MetaGet(tT, "graph", "")
            Set tStmt = $Get(^IVG.Ledger("tuple", tS, tP, tO, ##class(Graph.KG.Ledger).GKey(tTG)), "")
            If tStmt = "" Set tStmt = ##class(Graph.KG.LedgerApply).AllocStmt(pSeq, tS, tP, tO, tTG, .pFirst, .pLast)
            Set tStmtByTuple(tS, tP, tO, ##class(Graph.KG.Ledger).GKey(tTG)) = tStmt
            If tResolves Do ##class(Graph.KG.LedgerApply).KillRelUnread(tS, tP, tO, tTG)
            Do ##class(Graph.KG.LedgerApply).Rec(.pRecords, "create_rel", "rel", tStmt, "", "N", tNew, tTG, tFlags)
            Continue
        }
        If tOp = "delete_rel" {
            Set tRow = $Get(^IVG.Ledger("stmt", tId), "")
            If tRow '= "" {
                Kill ^IVG.Ledger("tuple", $ListGet(tRow, 1), $ListGet(tRow, 2), $ListGet(tRow, 3), ##class(Graph.KG.Ledger).GKey($ListGet(tRow, 4)))
                Set ^IVG.Ledger("stmt", tId) = $ListBuild($ListGet(tRow, 1), $ListGet(tRow, 2), $ListGet(tRow, 3), $ListGet(tRow, 4), $ListGet(tRow, 5), pSeq)
            }
            Do ##class(Graph.KG.LedgerApply).Rec(.pRecords, "delete_rel", "rel", tId, "", tPrior, "N", tG, tFlags)
            Continue
        }
        If (tKind = "rel") && ((tOp = "set_qual") || (tOp = "remove_qual")) {
            // entity_id may be a statement id or a tuple JSON for a relationship adopted in this pass
            If $Extract(tId) = "{" {
                Set tT = {}.%FromJSON(tId)
                Set tS = ##class(Graph.KG.Ledger).MetaGet(tT, "s", ""), tP = ##class(Graph.KG.Ledger).MetaGet(tT, "p", "")
                Set tO = ##class(Graph.KG.Ledger).MetaGet(tT, "o", ""), tTG = ##class(Graph.KG.Ledger).MetaGet(tT, "graph", "")
                Set tId = $Get(tStmtByTuple(tS, tP, tO, ##class(Graph.KG.Ledger).GKey(tTG)), $Get(^IVG.Ledger("tuple", tS, tP, tO, ##class(Graph.KG.Ledger).GKey(tTG)), ""))
                If tId = "" Return ##class(Graph.KG.Ledger).Err("failed_op", "adoption qualifier change names an unknown relationship", "", tI)
            }
        }
        If tResolves {
            If tKind = "node" {
                If tOp = "create_node" { Do ##class(Graph.KG.LedgerApply).KillNodeUnread(tId) }
                ElseIf tOp = "add_label" { Do ##class(Graph.KG.LedgerApply).KillNodeUnread(tId, "labels") }
                ElseIf tOp = "set_prop" { Do ##class(Graph.KG.LedgerApply).KillNodeUnread(tId, "p:" _ tAttr) }
            } ElseIf (tKind = "rel") && (tOp = "set_qual") {
                Set tRow = $Get(^IVG.Ledger("stmt", tId), "")
                If tRow '= "" Do ##class(Graph.KG.LedgerApply).KillRelUnread($ListGet(tRow, 1), $ListGet(tRow, 2), $ListGet(tRow, 3), $ListGet(tRow, 4), "q:" _ tAttr)
            }
        }
        Do ##class(Graph.KG.LedgerApply).Rec(.pRecords, tOp, tKind, tId, tAttr, tPrior, tNew, tG, tFlags)
    }
    Return ""
}

}
