/// Spec 213 — applies changeset operations inside Graph.KG.Ledger.Commit's transaction (R7).
///
/// One method per operation kind. Each: resolves references, captures prior values, applies
/// SQL through dynamic statements against the caller's schema, maintains adjacency via
/// Graph.KG.EdgeScan, and appends mutation records. Any failure returns an error string
/// (reason); ApplyAll wraps it into a CommitError JSON carrying the 0-based op index.
/// Record layout: $LB(op, entityKind, entityId, attr, priorEnc, newEnc, graph, flags)
/// with "N" = null and "S"_value = string.
Class Graph.KG.LedgerApply Extends %RegisteredObject
{

/// The WHERE term that holds a node statement to the default graph, where the ledger keeps nodes (4.6.0 R290, as R281
/// for post-commit properties): every node operation's label, property, vector and node-row statement carries it.
/// A literal, never a parameter: an empty string bound to one arrives as SQL NULL.
Parameter DEFAULTGRAPH = "COALESCE(graph_id, '') = ''";

/// Apply every op in pOps for revision pSeq. Returns "" on success, else CommitError JSON.
ClassMethod ApplyAll(pOps As %DynamicArray, pSeq As %Integer, pSchema As %String, ByRef pRecords, ByRef pStmtIds As %DynamicObject, ByRef pFirst As %String, ByRef pLast As %String) As %String
{
    If '$IsObject(pStmtIds) Set pStmtIds = {}
    Kill tCtx
    Set tCtx("seq") = pSeq, tCtx("schema") = pSchema
    Set tN = pOps.%Size()
    For tI = 0:1:(tN - 1) {
        Set tOp = pOps.%Get(tI)
        If '$IsObject(tOp) Return ##class(Graph.KG.Ledger).Err("failed_op", "operation is not an object", "", tI)
        Set tKind = ##class(Graph.KG.Ledger).MetaGet(tOp, "op", "")
        Set tCtx("opIndex") = tI
        Set tReason = ""
        If tKind = "create_node"      { Set tReason = ..OpCreateNode(tOp, .tCtx, .pRecords, 0) }
        ElseIf tKind = "upsert_node"  { Set tReason = ..OpCreateNode(tOp, .tCtx, .pRecords, 1) }
        ElseIf tKind = "delete_node"  { Set tReason = ..OpDeleteNode(tOp, .tCtx, .pRecords, .pFirst, .pLast) }
        ElseIf tKind = "add_label"    { Set tReason = ..OpAddLabel(tOp, .tCtx, .pRecords) }
        ElseIf tKind = "remove_label" { Set tReason = ..OpRemoveLabel(tOp, .tCtx, .pRecords) }
        ElseIf tKind = "set_prop"     { Set tReason = ..OpSetProp(tOp, .tCtx, .pRecords) }
        ElseIf tKind = "remove_prop"  { Set tReason = ..OpRemoveProp(tOp, .tCtx, .pRecords) }
        ElseIf tKind = "create_rel"   { Set tReason = ..OpCreateRel(tOp, .tCtx, .pRecords, .pStmtIds, .pFirst, .pLast, 0) }
        ElseIf tKind = "upsert_rel"   { Set tReason = ..OpCreateRel(tOp, .tCtx, .pRecords, .pStmtIds, .pFirst, .pLast, 1) }
        ElseIf tKind = "delete_rel"   { Set tReason = ..OpDeleteRel(tOp, .tCtx, .pRecords, .pFirst, .pLast) }
        ElseIf tKind = "set_qual"     { Set tReason = ..OpQual(tOp, .tCtx, .pRecords, .pFirst, .pLast, "set") }
        ElseIf tKind = "replace_quals" { Set tReason = ..OpQual(tOp, .tCtx, .pRecords, .pFirst, .pLast, "replace") }
        ElseIf tKind = "remove_qual"  { Set tReason = ..OpQual(tOp, .tCtx, .pRecords, .pFirst, .pLast, "remove") }
        ElseIf tKind = "create_temporal_edge" { Set tReason = ..OpCreateTemporalEdge(tOp, .tCtx, .pRecords) }
        ElseIf tKind = "mark_unreadable" { Set tReason = ..OpMarkUnreadable(tOp, .tCtx, .pRecords, .pFirst, .pLast) }
        Else { Set tReason = "unknown_operation: " _ tKind }
        If tReason '= "" Return ##class(Graph.KG.Ledger).Err("failed_op", tReason, "", tI)
    }
    Return ""
}

/// ---------------------------------------------------------------- primitives

ClassMethod Enc(pValue As %String) As %String
{
    Return "S" _ pValue
}

ClassMethod EncNull() As %String
{
    Return "N"
}

ClassMethod Rec(ByRef pRecords, pOp As %String, pKind As %String, pId As %String, pAttr As %String, pPrior As %String, pNew As %String, pGraph As %String = "", pFlags As %String = "")
{
    Set pRecords = $Get(pRecords, 0) + 1
    Set pRecords(pRecords) = $ListBuild(pOp, pKind, pId, pAttr, pPrior, pNew, pGraph, pFlags)
}

ClassMethod IsReserved(pKey As %String) As %Boolean
{
    Return (pKey = "id") || (pKey = "__graph")
}

/// Run dynamic SQL; returns the result set. Caller checks %SQLCODE.
ClassMethod Run(pSql As %String, pArgs... As %String) As %SQL.StatementResult
{
    Return ##class(%SQL.Statement).%ExecDirect(, pSql, pArgs...)
}

ClassMethod NodeExists(pSchema As %String, pId As %String) As %Boolean
{
    Set tRS = ..Run("SELECT 1 FROM " _ pSchema _ ".nodes WHERE node_id = ?", pId)
    If tRS.%SQLCODE < 0 Return 0
    Return tRS.%Next()
}

/// Register a relationship's endpoint in the relationship's own graph.
///
/// Spec 227 re-keyed nodes on (graph_id, node_id), so rdf_edges' foreign keys are
/// composite — (graph_id, s) and (graph_id, o_id). A changeset upserts its nodes
/// without a graph, which lands them in the default graph, and then creates the
/// relationship in a named one: the insert below is SQLCODE -121 and the whole
/// commit is refused with "insert relationship failed". NodeExists stays graph-blind
/// on purpose — the ledger's node_not_found means the node is unknown, not that it
/// is unknown *here* — so the row the constraint wants is written here instead.
///
/// -119 (already registered) is the state this wants, so it is not an error.
ClassMethod EnsureEndpoint(pSchema As %String, pId As %String, pGraph As %String) As %String
{
    If pId = "" Return ""
    // The default graph is spelled with a literal, never a parameter: an empty
    // string bound to a parameter arrives as SQL NULL, and graph_id is NOT NULL, so
    // the default-graph endpoint came back as "'graph_id' is a required field".
    If pGraph = "" {
        Set tRS = ..Run("INSERT INTO " _ pSchema _ ".nodes (node_id, graph_id) SELECT ?, '' WHERE NOT EXISTS (SELECT 1 FROM " _ pSchema _ ".nodes WHERE node_id = ? AND COALESCE(graph_id, '') = '')", pId, pId)
    } Else {
        Set tRS = ..Run("INSERT INTO " _ pSchema _ ".nodes (node_id, graph_id) SELECT ?, ? WHERE NOT EXISTS (SELECT 1 FROM " _ pSchema _ ".nodes WHERE node_id = ? AND COALESCE(graph_id, '') = ?)", pId, pGraph, pId, pGraph)
    }
    If (tRS.%SQLCODE < 0) && (tRS.%SQLCODE '= -119) Return "register endpoint '" _ pId _ "' failed: " _ tRS.%Message
    Return ""
}

ClassMethod TupleJson(pS As %String, pP As %String, pO As %String, pGraph As %String) As %String
{
    Set tObj = {}
    If pGraph = "" { Do tObj.%Set("graph", "", "null") } Else { Do tObj.%Set("graph", pGraph) }
    Do tObj.%Set("o", pO)
    Do tObj.%Set("p", pP)
    Do tObj.%Set("s", pS)
    Return tObj.%ToJSON()
}

/// Parse a qualifiers column value into a %DynamicObject of string values.
ClassMethod ParseQuals(pRaw As %String) As %DynamicObject
{
    Set tOut = {}
    If pRaw = "" Return tOut
    Try {
        Set tIn = {}.%FromJSON(pRaw)
        Set tIter = tIn.%GetIterator()
        While tIter.%GetNext(.tK, .tV) {
            Set tType = tIn.%GetTypeOf(tK)
            If tType = "null" Continue
            If tType = "boolean" { Do tOut.%Set(tK, $Select(tV: "true", 1: "false")) }
            ElseIf (tType = "object") || (tType = "array") { Do tOut.%Set(tK, tV.%ToJSON()) }
            Else { Do tOut.%Set(tK, "" _ tV) }
        }
    } Catch {
        Set tOut = {}
    }
    Return tOut
}

/// Find a live edge by tuple. Returns edgeId ("" when absent); pQuals gets the parsed qualifiers.
ClassMethod FindEdge(pSchema As %String, pS As %String, pP As %String, pO As %String, pGraph As %String, ByRef pQuals As %DynamicObject, ByRef pRows As %Integer) As %String
{
    Set pQuals = {}, pRows = 0
    If pGraph = "" {
        Set tRS = ..Run("SELECT %ID, qualifiers FROM " _ pSchema _ ".rdf_edges WHERE s = ? AND p = ? AND o_id = ? AND COALESCE(graph_id, '') = ''", pS, pP, pO)
    } Else {
        Set tRS = ..Run("SELECT %ID, qualifiers FROM " _ pSchema _ ".rdf_edges WHERE s = ? AND p = ? AND o_id = ? AND graph_id = ?", pS, pP, pO, pGraph)
    }
    If tRS.%SQLCODE < 0 Return ""
    If 'tRS.%Next() Return ""
    Set tId = tRS.%GetData(1)
    Set pQuals = ..ParseQuals(tRS.%GetData(2))
    // parallel statements (spec 234, 265 FR-009) share a tuple: a second row says the tuple does not name one row
    Set pRows = 1
    If tRS.%Next() Set pRows = 2
    Return tId
}

/// The reason a relationship named by its tuple cannot be told from its parallel statements, or "".
ClassMethod AmbiguousTuple(pS As %String, pP As %String, pO As %String, pRows As %Integer) As %String
{
    If pRows < 2 Return ""
    Return "ambiguous_relationship: " _ pS _ " -[" _ pP _ "]-> " _ pO _ " holds several statements; name one with stmt_id"
}

/// The row a statement stands for: the one it was bound to when it was recorded (slot 7 of its ("stmt") row), when
/// that row is still there and holds the statement's tuple; otherwise the first row of the tuple, as before a
/// statement was bound to a row. Several statements may share a tuple, and the tuple alone then names the wrong one.
ClassMethod RowOfStmt(pSchema As %String, pRow As %List, ByRef pQuals As %DynamicObject) As %String
{
    Set tEdgeId = $ListGet(pRow, 7, "")
    If tEdgeId '= "" {
        Set tRS = ..Run("SELECT s, p, o_id, graph_id, qualifiers FROM " _ pSchema _ ".rdf_edges WHERE %ID = ?", tEdgeId)
        If (tRS.%SQLCODE >= 0) && tRS.%Next() {
            If (tRS.%GetData(1) = $ListGet(pRow, 1)) && (tRS.%GetData(2) = $ListGet(pRow, 2)) && (tRS.%GetData(3) = $ListGet(pRow, 3)) && ($Translate(tRS.%GetData(4), $Char(0), "") = $Translate($ListGet(pRow, 4), $Char(0), "")) {
                Set pQuals = ..ParseQuals(tRS.%GetData(5))
                Return tEdgeId
            }
        }
    }
    Return ..FindEdge(pSchema, $ListGet(pRow, 1), $ListGet(pRow, 2), $ListGet(pRow, 3), $ListGet(pRow, 4), .pQuals)
}

/// The live statement bound to a row: the tuple index's, when it is bound to this row (or to none); else the live
/// statement of the tuple whose slot 7 names the row, or "". A walk of ("stmt"), taken only when a tuple holds
/// several statements.
ClassMethod StmtOfRow(pEdgeId As %String, pS As %String, pP As %String, pO As %String, pGraph As %String) As %String
{
    Set tStmt = $Get(^IVG.Ledger("tuple", pS, pP, pO, ##class(Graph.KG.Ledger).GKey(pGraph)), "")
    If tStmt = "" Return ""
    Set tBound = $ListGet($Get(^IVG.Ledger("stmt", tStmt)), 7, "")
    If (tBound = "") || (tBound = pEdgeId) Return tStmt
    Set tId = ""
    For {
        Set tId = $Order(^IVG.Ledger("stmt", tId), 1, tRow)
        Quit:tId=""
        If ($ListGet(tRow, 7, "") = pEdgeId) && ($ListGet(tRow, 6, "") = "") && ($ListGet(tRow, 1) = pS) && ($ListGet(tRow, 2) = pP) && ($ListGet(tRow, 3) = pO) Return tId
    }
    Return ""
}

/// Allocate a statement identity for a live tuple and register it (R4).
ClassMethod AllocStmt(pSeq As %Integer, pS As %String, pP As %String, pO As %String, pGraph As %String, ByRef pFirst As %String, ByRef pLast As %String, pEdgeId As %String = "") As %String
{
    Set tId = +$Get(^IVG.Ledger("stmtNext"), 1)
    Set ^IVG.Ledger("stmtNext") = tId + 1
    // slot 7: the row the statement was bound to (what tells it from its parallel statements)
    Set ^IVG.Ledger("stmt", tId) = $ListBuild(pS, pP, pO, pGraph, pSeq, "", pEdgeId)
    Set ^IVG.Ledger("tuple", pS, pP, pO, ##class(Graph.KG.Ledger).GKey(pGraph)) = tId
    If pFirst = "" Set pFirst = tId
    Set pLast = tId
    Return tId
}

/// Resolve a RelRef. Fills pStmt, pEdgeId, pS, pP, pO, pGraph, pQuals, pFlags ("assigned_stmt" when
/// an unrecorded live edge received an identity here). Returns "" or a reason.
ClassMethod ResolveRef(pRef As %DynamicObject, ByRef pCtx, ByRef pStmt As %String, ByRef pEdgeId As %String, ByRef pS, ByRef pP, ByRef pO, ByRef pGraph, ByRef pQuals As %DynamicObject, ByRef pFlags As %String, ByRef pFirst As %String, ByRef pLast As %String) As %String
{
    Set pFlags = "", pStmt = "", pEdgeId = "", pS = "", pP = "", pO = "", pGraph = "", pQuals = {}
    If '$IsObject(pRef) Return "relationship reference missing"
    Set tSchema = pCtx("schema"), tSeq = pCtx("seq")
    If pRef.%IsDefined("op_ref") {
        Set tIdx = +pRef.%Get("op_ref")
        If '$Data(pCtx("opStmt", tIdx)) Return "op_ref " _ tIdx _ " does not name an earlier relationship operation"
        Set pStmt = pCtx("opStmt", tIdx)
    } ElseIf pRef.%IsDefined("stmt_id") {
        Set pStmt = "" _ pRef.%Get("stmt_id")
        If '$Data(^IVG.Ledger("stmt", pStmt)) Return "statement " _ pStmt _ " is unknown"
    } ElseIf pRef.%IsDefined("tuple") {
        Set tT = pRef.%Get("tuple")
        If '$IsObject(tT) Return "tuple reference is not an object"
        Set pS = ##class(Graph.KG.Ledger).MetaGet(tT, "s", ""), pP = ##class(Graph.KG.Ledger).MetaGet(tT, "p", "")
        Set pO = ##class(Graph.KG.Ledger).MetaGet(tT, "o", ""), pGraph = ##class(Graph.KG.Ledger).MetaGet(tT, "graph", "")
        Set pEdgeId = ..FindEdge(tSchema, pS, pP, pO, pGraph, .pQuals, .tRows)
        If pEdgeId = "" Return "relationship not found: " _ pS _ " -[" _ pP _ "]-> " _ pO
        Set tAmbiguous = ..AmbiguousTuple(pS, pP, pO, tRows)
        If tAmbiguous '= "" Return tAmbiguous
        Set pStmt = $Get(^IVG.Ledger("tuple", pS, pP, pO, ##class(Graph.KG.Ledger).GKey(pGraph)), "")
        If pStmt = "" {
            Set pStmt = ..AllocStmt(tSeq, pS, pP, pO, pGraph, .pFirst, .pLast)
            Set pFlags = "assigned_stmt"
        }
        If $Data(pCtx("deletedStmt", pStmt)) Return "statement " _ pStmt _ " was deleted earlier in this changeset"
        Return ""
    } Else {
        Return "relationship reference must contain stmt_id, tuple, or op_ref"
    }
    // stmt_id / op_ref path: load tuple from the statement map
    If $Data(pCtx("deletedStmt", pStmt)) Return "statement " _ pStmt _ " was deleted earlier in this changeset"
    Set tRow = $Get(^IVG.Ledger("stmt", pStmt), "")
    If tRow = "" Return "statement " _ pStmt _ " is unknown"
    If $ListGet(tRow, 6) '= "" Return "statement " _ pStmt _ " was deleted in revision " _ $ListGet(tRow, 6)
    Set pS = $ListGet(tRow, 1), pP = $ListGet(tRow, 2), pO = $ListGet(tRow, 3), pGraph = $ListGet(tRow, 4)
    Set pEdgeId = ..RowOfStmt(tSchema, tRow, .pQuals)
    If pEdgeId = "" Return "statement " _ pStmt _ " has no row in the store (ledger inconsistency)"
    Return ""
}

/// ---------------------------------------------------------------- could not look (spec 265 story 2)
///
/// An item someone tried to read and could not is a third state beside a value and absence. The live tables hold
/// values only, so such an item has no row there (a plain read shows it absent, Open question 2); the ledger is where
/// it is kept: a record `mark_unreadable` (attr "" the node or relationship, "labels", "prop:<key>", "qual:<key>";
/// `new` the reason and detail as JSON, which are metadata and no part of the state), and an index of what is
/// unreadable now, `^IVG.Ledger("unread", ...)`, kept inside the commit transaction:
///   ("unread","node",id,"*")  the node;  (...,"labels");  (...,"p:"_key)
///   ("unread","rel",s,p,o,graphKey,"*")  the relationship;  (...,"q:"_key)  one of its qualifiers
/// Each holds $LB(seq, reasonJson). An operation that resolves an item (a value, a delete, a create) carries the
/// record flag `prior_unreadable` and removes its entry.

Parameter REASONS = "error,timeout,refused,unavailable";

ClassMethod MarkJson(pReason As %String, pDetail As %String) As %String
{
    // keys in alphabetical order, as CanonicalRecord writes them
    Set tObj = {}
    If pDetail = "" { Do tObj.%Set("detail", "", "null") } Else { Do tObj.%Set("detail", pDetail, "string") }
    Do tObj.%Set("reason", pReason, "string")
    Return tObj.%ToJSON()
}

ClassMethod NodeUnread(pId As %String, pAttr As %String) As %Boolean
{
    Return ''$Data(^IVG.Ledger("unread", "node", pId, pAttr))
}

ClassMethod RelUnread(pS As %String, pP As %String, pO As %String, pGraph As %String, pAttr As %String) As %Boolean
{
    Return ''$Data(^IVG.Ledger("unread", "rel", pS, pP, pO, ##class(Graph.KG.Ledger).GKey(pGraph), pAttr))
}

/// Forget a node's unreadable entries: one (pAttr) or all of them.
ClassMethod KillNodeUnread(pId As %String, pAttr As %String = "")
{
    If pAttr = "" { Kill ^IVG.Ledger("unread", "node", pId) } Else { Kill ^IVG.Ledger("unread", "node", pId, pAttr) }
}

ClassMethod KillRelUnread(pS As %String, pP As %String, pO As %String, pGraph As %String, pAttr As %String = "")
{
    Set tG = ##class(Graph.KG.Ledger).GKey(pGraph)
    If pAttr = "" { Kill ^IVG.Ledger("unread", "rel", pS, pP, pO, tG) } Else { Kill ^IVG.Ledger("unread", "rel", pS, pP, pO, tG, pAttr) }
}

/// An unreadable node that holds nothing has no row, so an operation that needs one names why. (A write that states
/// something about the node takes NodeForWrite instead: plan-unreadable-with-state.md, rule 2.)
ClassMethod MissingNode(pSchema As %String, pId As %String) As %String
{
    If ..NodeExists(pSchema, pId) Return ""
    If ..NodeUnread(pId, "*") Return "node_unreadable: '" _ pId _ "' could not be read; resolve it with upsert_node or delete it first"
    Return "node_not_found: '" _ pId _ "'"
}

/// The node a write is about: the row it has, or, when it could not be read and has none, the row the write needs (the
/// tables hold no property, label or relationship without one). No record: the node stays unreadable and nothing is
/// said about it but the write.
ClassMethod NodeForWrite(pSchema As %String, pId As %String) As %String
{
    If ..NodeExists(pSchema, pId) Return ""
    If '..NodeUnread(pId, "*") Return "node_not_found: '" _ pId _ "'"
    Return ..EnsureEndpoint(pSchema, pId, "")
}

/// A relationship's endpoint: a node that exists, or one that could not be read (its row is made with the relationship).
ClassMethod EndpointCheck(pSchema As %String, pId As %String) As %String
{
    If ..NodeExists(pSchema, pId) || ..NodeUnread(pId, "*") Return ""
    Return "node_not_found: '" _ pId _ "'"
}

/// The bare row an unreadable endpoint was given for a relationship goes with the last relationship that needed it.
/// pCtx("detaching", id): a detaching delete of the node itself deletes the row.
ClassMethod DropStubEndpoint(pSchema As %String, pId As %String, ByRef pCtx)
{
    If '..NodeUnread(pId, "*") || $Data(pCtx("detaching", pId)) Quit
    Set tRS = ..Run("SELECT 1 FROM " _ pSchema _ ".rdf_labels WHERE s = ? AND " _ ..#DEFAULTGRAPH, pId)
    If (tRS.%SQLCODE < 0) || tRS.%Next() Quit
    Set tRS = ..Run("SELECT 1 FROM " _ pSchema _ ".rdf_props WHERE s = ? AND " _ ..#DEFAULTGRAPH, pId)
    If (tRS.%SQLCODE < 0) || tRS.%Next() Quit
    Set tRS = ..Run("SELECT 1 FROM " _ pSchema _ ".rdf_edges WHERE (s = ? OR o_id = ?) AND " _ ..#DEFAULTGRAPH, pId, pId)
    If (tRS.%SQLCODE < 0) || tRS.%Next() Quit
    Do ..Run("DELETE FROM " _ pSchema _ ".nodes WHERE node_id = ? AND " _ ..#DEFAULTGRAPH, pId)
}

ClassMethod OpMarkUnreadable(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords, ByRef pFirst As %String, ByRef pLast As %String) As %String
{
    Set tItem = ##class(Graph.KG.Ledger).MetaGet(pOp, "item", "")
    Set tCode = ##class(Graph.KG.Ledger).MetaGet(pOp, "reason", "")
    Set tAllowed = ..#REASONS
    If (tCode = "") || (("," _ tAllowed _ ",") '[ ("," _ tCode _ ",")) {
        Return "unknown_unreadable_reason: '" _ tCode _ "'; one of " _ $Replace(tAllowed, ",", ", ")
    }
    Set tDetail = ""
    If pOp.%IsDefined("detail") && (pOp.%GetTypeOf("detail") '= "null") Set tDetail = "" _ pOp.%Get("detail")
    Set tMark = ..MarkJson(tCode, tDetail)
    If tItem = "node" Return ..MarkNode(.pCtx, .pRecords, ##class(Graph.KG.Ledger).MetaGet(pOp, "id", ""), tMark)
    If (tItem = "labels") || (tItem = "prop") {
        Return ..MarkNodeAttr(.pCtx, .pRecords, ##class(Graph.KG.Ledger).MetaGet(pOp, "id", ""), tItem, ##class(Graph.KG.Ledger).MetaGet(pOp, "key", ""), tMark)
    }
    If tItem = "rel" Return ..MarkRel(pOp.%Get("tuple"), .pCtx, .pRecords, .pFirst, .pLast, tMark)
    If tItem = "qual" Return ..MarkQual(pOp, .pCtx, .pRecords, .pFirst, .pLast, tMark)
    Return "unknown unreadable item: '" _ tItem _ "'"
}

/// The node could not be read: its row, labels and properties leave the live tables. A node that has live
/// relationships is refused (delete or mark them first). Already unreadable: unchanged, with any reason (FR-037).
ClassMethod MarkNode(ByRef pCtx, ByRef pRecords, pId As %String, pMark As %String) As %String
{
    Set tSchema = pCtx("schema")
    If pId = "" Return "node id is required"
    If $Data(pCtx("deletedNode", pId)) Return "node '" _ pId _ "' was deleted earlier in this changeset"
    If ..NodeUnread(pId, "*") Return ""
    If ..NodeExists(tSchema, pId) {
        Set tRS = ..Run("SELECT COUNT(*) FROM " _ tSchema _ ".rdf_edges WHERE (s = ? OR o_id = ?) AND " _ ..#DEFAULTGRAPH, pId, pId)
        If tRS.%SQLCODE < 0 Return "incident lookup failed: " _ tRS.%Message
        Do tRS.%Next()
        If +tRS.%GetData(1) > 0 Return "node_has_relationships: '" _ pId _ "' has " _ +tRS.%GetData(1) _ " live relationship(s); delete or mark them first"
        Set tReason = ..DeleteNodeRows(tSchema, pId, .pRecords, "", pMark)
        If tReason '= "" Return tReason
    } Else {
        Do ..Rec(.pRecords, "mark_unreadable", "node", pId, "", ..EncNull(), ..Enc(pMark))
    }
    Do ..KillNodeUnread(pId)
    Set ^IVG.Ledger("unread", "node", pId, "*") = $ListBuild(pCtx("seq"), pMark)
    Return ""
}

/// The node's label set, or one of its properties, could not be read: its live rows go. The node must be readable.
ClassMethod MarkNodeAttr(ByRef pCtx, ByRef pRecords, pId As %String, pItem As %String, pKey As %String, pMark As %String) As %String
{
    Set tSchema = pCtx("schema")
    If $Data(pCtx("deletedNode", pId)) Return "node '" _ pId _ "' was deleted earlier in this changeset"
    Set tMissing = ..MissingNode(tSchema, pId)
    If tMissing '= "" Return tMissing
    If pItem = "labels" {
        If ..NodeUnread(pId, "labels") Return ""
        Set tLabels = []
        Set tRS = ..Run("SELECT label FROM " _ tSchema _ ".rdf_labels WHERE s = ? AND " _ ..#DEFAULTGRAPH _ " ORDER BY label", pId)
        If tRS.%SQLCODE < 0 Return "label lookup failed: " _ tRS.%Message
        While tRS.%Next() { Do tLabels.%Push(tRS.%GetData(1)) }
        Set tRS = ..Run("DELETE FROM " _ tSchema _ ".rdf_labels WHERE s = ? AND " _ ..#DEFAULTGRAPH, pId)
        If tRS.%SQLCODE < 0 Return "delete labels failed: " _ tRS.%Message
        Do ..Rec(.pRecords, "mark_unreadable", "node", pId, "labels", ..Enc(tLabels.%ToJSON()), ..Enc(pMark))
        Set ^IVG.Ledger("unread", "node", pId, "labels") = $ListBuild(pCtx("seq"), pMark)
        Return ""
    }
    If pKey = "" Return "property key is required"
    If ..IsReserved(pKey) Return "reserved_property: '" _ pKey _ "'"
    If ..NodeUnread(pId, "p:" _ pKey) Return ""
    Set tRS = ..Run("SELECT val FROM " _ tSchema _ ".rdf_props WHERE s = ? AND ""key"" = ? AND " _ ..#DEFAULTGRAPH, pId, pKey)
    If tRS.%SQLCODE < 0 Return "property lookup failed: " _ tRS.%Message
    Set tPrior = ..EncNull()
    If tRS.%Next() {
        Set tPrior = ..Enc(tRS.%GetData(1))
        Set tRS = ..Run("DELETE FROM " _ tSchema _ ".rdf_props WHERE s = ? AND ""key"" = ? AND " _ ..#DEFAULTGRAPH, pId, pKey)
        If tRS.%SQLCODE < 0 Return "delete property failed: " _ tRS.%Message
    }
    Do ..Rec(.pRecords, "mark_unreadable", "node", pId, "prop:" _ pKey, tPrior, ..Enc(pMark))
    Set ^IVG.Ledger("unread", "node", pId, "p:" _ pKey) = $ListBuild(pCtx("seq"), pMark)
    Return ""
}

/// Whether a relationship exists, and its qualifiers, could not be read: a live one leaves the tables (as a delete
/// does) and its statement identity is closed; a relationship that was not live, or never known, is recorded by its
/// tuple. Named by tuple. Already unreadable: unchanged.
ClassMethod MarkRel(pTuple As %DynamicObject, ByRef pCtx, ByRef pRecords, ByRef pFirst As %String, ByRef pLast As %String, pMark As %String) As %String
{
    If '$IsObject(pTuple) Return "tuple is required"
    Set tSchema = pCtx("schema"), tSeq = pCtx("seq")
    Set tS = ##class(Graph.KG.Ledger).MetaGet(pTuple, "s", ""), tP = ##class(Graph.KG.Ledger).MetaGet(pTuple, "p", "")
    Set tO = ##class(Graph.KG.Ledger).MetaGet(pTuple, "o", ""), tG = ##class(Graph.KG.Ledger).MetaGet(pTuple, "graph", "")
    If (tS = "") || (tP = "") || (tO = "") Return "tuple requires s, p and o"
    If ..RelUnread(tS, tP, tO, tG, "*") Return ""
    Set tEdgeId = ..FindEdge(tSchema, tS, tP, tO, tG, .tQuals, .tRows)
    If tEdgeId '= "" {
        Set tAmbiguous = ..AmbiguousTuple(tS, tP, tO, tRows)
        If tAmbiguous '= "" Return tAmbiguous
        Set tFlags = ""
        Set tStmt = $Get(^IVG.Ledger("tuple", tS, tP, tO, ##class(Graph.KG.Ledger).GKey(tG)), "")
        If tStmt = "" { Set tStmt = ..AllocStmt(tSeq, tS, tP, tO, tG, .pFirst, .pLast)  Set tFlags = "assigned_stmt" }
        If $Data(pCtx("deletedStmt", tStmt)) Return "statement " _ tStmt _ " was deleted earlier in this changeset"
        Set tReason = ..DeleteRelInternal(tSchema, tSeq, tStmt, tEdgeId, tS, tP, tO, tG, tQuals, tFlags, .pRecords, .pCtx, pMark)
        If tReason '= "" Return tReason
    } Else {
        Do ..Rec(.pRecords, "mark_unreadable", "rel", ..TupleJson(tS, tP, tO, tG), "", ..EncNull(), ..Enc(pMark), tG)
    }
    Do ..KillRelUnread(tS, tP, tO, tG)
    Set ^IVG.Ledger("unread", "rel", tS, tP, tO, ##class(Graph.KG.Ledger).GKey(tG), "*") = $ListBuild(tSeq, pMark)
    Return ""
}

/// One qualifier of a live relationship could not be read: it leaves the relationship's qualifiers in the tables.
ClassMethod MarkQual(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords, ByRef pFirst As %String, ByRef pLast As %String, pMark As %String) As %String
{
    Set tSchema = pCtx("schema"), tSeq = pCtx("seq")
    Set tReason = ..ResolveRef(pOp.%Get("ref"), .pCtx, .tStmt, .tEdgeId, .tS, .tP, .tO, .tG, .tCur, .tFlags, .pFirst, .pLast)
    If tReason '= "" Return tReason
    Set tKey = ##class(Graph.KG.Ledger).MetaGet(pOp, "key", "")
    If tKey = "" Return "qualifier key is required"
    If ..RelUnread(tS, tP, tO, tG, "q:" _ tKey) Return ""
    Set tPrior = ..EncNull()
    If tCur.%IsDefined(tKey) {
        Set tPrior = ..Enc("" _ tCur.%Get(tKey))
        Do tCur.%Remove(tKey)
        Set tReason = ..PersistQuals(tSchema, tEdgeId, tS, tP, tO, tG, tCur)
        If tReason '= "" Return tReason
    }
    Do ..Rec(.pRecords, "mark_unreadable", "rel", tStmt, "qual:" _ tKey, tPrior, ..Enc(pMark), tG, tFlags)
    Set ^IVG.Ledger("unread", "rel", tS, tP, tO, ##class(Graph.KG.Ledger).GKey(tG), "q:" _ tKey) = $ListBuild(tSeq, pMark)
    Return ""
}

/// ---------------------------------------------------------------- node ops

ClassMethod OpCreateNode(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords, pUpsert As %Boolean) As %String
{
    Set tSchema = pCtx("schema")
    Set tId = ##class(Graph.KG.Ledger).MetaGet(pOp, "id", "")
    If tId = "" Return "node id is required"
    If $Data(pCtx("deletedNode", tId)) Return "node '" _ tId _ "' was deleted earlier in this changeset"
    Set tExists = ..NodeExists(tSchema, tId)
    If tExists && 'pUpsert Return "node_exists: '" _ tId _ "'"
    // spec 265: a node that could not be read has no row; creating it states it, and ends the unreadable state
    Set tWasUnread = ..NodeUnread(tId, "*")
    // reserved names first so nothing is applied
    Set tProps = pOp.%Get("props")
    If $IsObject(tProps) {
        Set tIter = tProps.%GetIterator()
        While tIter.%GetNext(.tK, .tV) { If ..IsReserved(tK) Return "reserved_property: '" _ tK _ "'" }
    }
    If 'tExists {
        Set tRS = ..Run("INSERT INTO " _ tSchema _ ".nodes (node_id) VALUES (?)", tId)
        If tRS.%SQLCODE < 0 Return "insert node failed: " _ tRS.%Message
        Do ..Rec(.pRecords, "create_node", "node", tId, "", ..EncNull(), ..Enc(""), "", $Select(tWasUnread: "prior_unreadable", 1: ""))
        If tWasUnread Do ..KillNodeUnread(tId)
    } ElseIf tWasUnread {
        // it could not be read and holds what was recorded since (a row): the upsert ends the flag and keeps that
        Do ..Rec(.pRecords, "create_node", "node", tId, "", ..EncNull(), ..Enc(""), "", "prior_unreadable")
        Do ..KillNodeUnread(tId)
    }
    Set tLabels = pOp.%Get("labels")
    If $IsObject(tLabels) {
        For tI = 0:1:(tLabels.%Size() - 1) {
            Set tL = "" _ tLabels.%Get(tI)
            Set tReason = ..AddLabel(tSchema, tId, tL, .pRecords, 1)
            If tReason '= "" Return tReason
        }
    }
    If $IsObject(tProps) {
        Set tIter = tProps.%GetIterator()
        While tIter.%GetNext(.tK, .tV) {
            Set tReason = ..SetProp(tSchema, tId, tK, "" _ tV, .pRecords)
            If tReason '= "" Return tReason
        }
    }
    Return ""
}

/// FR-009c: adding an existing label succeeds with no record.
///
/// Spec 265: while a node's label set is unreadable, one label added on its own claims nothing about the others, so
/// add_label is refused (labels_unreadable); an upsert_node that names labels (pResolve) states the set, and the
/// first label it adds is a record that resolves the unreadable one.
ClassMethod AddLabel(pSchema As %String, pId As %String, pLabel As %String, ByRef pRecords, pResolve As %Boolean = 0) As %String
{
    If pLabel = "" Return "label is required"
    Set tWasUnread = ..NodeUnread(pId, "labels")
    If tWasUnread && 'pResolve Return "labels_unreadable: the label set of '" _ pId _ "' could not be read; name its labels in upsert_node to resolve it"
    Set tRS = ..Run("SELECT 1 FROM " _ pSchema _ ".rdf_labels WHERE s = ? AND label = ? AND " _ ..#DEFAULTGRAPH, pId, pLabel)
    If tRS.%SQLCODE < 0 Return "label lookup failed: " _ tRS.%Message
    If tRS.%Next() Return ""
    Set tRS = ..Run("INSERT INTO " _ pSchema _ ".rdf_labels (s, label, graph_id) VALUES (?, ?, '')", pId, pLabel)
    If tRS.%SQLCODE < 0 Return "insert label failed: " _ tRS.%Message
    Do ..Rec(.pRecords, "add_label", "node", pId, pLabel, ..EncNull(), ..Enc(""), "", $Select(tWasUnread: "prior_unreadable", 1: ""))
    If tWasUnread Do ..KillNodeUnread(pId, "labels")
    Return ""
}

/// FR-009c: setting an identical value succeeds with no record.
ClassMethod SetProp(pSchema As %String, pId As %String, pKey As %String, pValue As %String, ByRef pRecords) As %String
{
    If pKey = "" Return "property key is required"
    If ..IsReserved(pKey) Return "reserved_property: '" _ pKey _ "'"
    Set tRS = ..Run("SELECT val FROM " _ pSchema _ ".rdf_props WHERE s = ? AND ""key"" = ? AND " _ ..#DEFAULTGRAPH, pId, pKey)
    If tRS.%SQLCODE < 0 Return "property lookup failed: " _ tRS.%Message
    If tRS.%Next() {
        Set tCur = tRS.%GetData(1)
        If tCur = pValue Return ""
        Set tRS2 = ..Run("UPDATE " _ pSchema _ ".rdf_props SET val = ? WHERE s = ? AND ""key"" = ? AND " _ ..#DEFAULTGRAPH, pValue, pId, pKey)
        If tRS2.%SQLCODE < 0 Return "update property failed: " _ tRS2.%Message
        Do ..Rec(.pRecords, "set_prop", "node", pId, pKey, ..Enc(tCur), ..Enc(pValue))
        Return ""
    }
    Set tRS2 = ..Run("INSERT INTO " _ pSchema _ ".rdf_props (s, ""key"", val, graph_id) VALUES (?, ?, ?, '')", pId, pKey, pValue)
    If tRS2.%SQLCODE < 0 Return "insert property failed: " _ tRS2.%Message
    // spec 265: a value set on a property that could not be read resolves it; the record says so
    Set tWasUnread = ..NodeUnread(pId, "p:" _ pKey)
    Do ..Rec(.pRecords, "set_prop", "node", pId, pKey, ..EncNull(), ..Enc(pValue), "", $Select(tWasUnread: "prior_unreadable", 1: ""))
    If tWasUnread Do ..KillNodeUnread(pId, "p:" _ pKey)
    Return ""
}

ClassMethod OpAddLabel(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords) As %String
{
    Set tId = ##class(Graph.KG.Ledger).MetaGet(pOp, "id", "")
    If $Data(pCtx("deletedNode", tId)) Return "node '" _ tId _ "' was deleted earlier in this changeset"
    Set tMissing = ..NodeForWrite(pCtx("schema"), tId)
    If tMissing '= "" Return tMissing
    Return ..AddLabel(pCtx("schema"), tId, ##class(Graph.KG.Ledger).MetaGet(pOp, "label", ""), .pRecords)
}

ClassMethod OpRemoveLabel(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords) As %String
{
    Set tSchema = pCtx("schema")
    Set tId = ##class(Graph.KG.Ledger).MetaGet(pOp, "id", ""), tL = ##class(Graph.KG.Ledger).MetaGet(pOp, "label", "")
    If $Data(pCtx("deletedNode", tId)) Return "node '" _ tId _ "' was deleted earlier in this changeset"
    Set tMissing = ..MissingNode(tSchema, tId)
    If tMissing '= "" Return tMissing
    If ..NodeUnread(tId, "labels") Return "labels_unreadable: the label set of '" _ tId _ "' could not be read; name its labels in upsert_node to resolve it"
    Set tRS = ..Run("SELECT 1 FROM " _ tSchema _ ".rdf_labels WHERE s = ? AND label = ? AND " _ ..#DEFAULTGRAPH, tId, tL)
    If tRS.%SQLCODE < 0 Return "label lookup failed: " _ tRS.%Message
    If 'tRS.%Next() Return "label_not_present: '" _ tL _ "' on '" _ tId _ "'"
    Set tRS = ..Run("DELETE FROM " _ tSchema _ ".rdf_labels WHERE s = ? AND label = ? AND " _ ..#DEFAULTGRAPH, tId, tL)
    If tRS.%SQLCODE < 0 Return "delete label failed: " _ tRS.%Message
    Do ..Rec(.pRecords, "remove_label", "node", tId, tL, ..Enc(""), ..EncNull())
    Return ""
}

ClassMethod OpSetProp(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords) As %String
{
    Set tId = ##class(Graph.KG.Ledger).MetaGet(pOp, "id", "")
    If $Data(pCtx("deletedNode", tId)) Return "node '" _ tId _ "' was deleted earlier in this changeset"
    Set tKey = ##class(Graph.KG.Ledger).MetaGet(pOp, "key", "")
    If ..IsReserved(tKey) Return "reserved_property: '" _ tKey _ "'"
    Set tMissing = ..NodeForWrite(pCtx("schema"), tId)
    If tMissing '= "" Return tMissing
    Return ..SetProp(pCtx("schema"), tId, tKey, ##class(Graph.KG.Ledger).MetaGet(pOp, "value", ""), .pRecords)
}

ClassMethod OpRemoveProp(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords) As %String
{
    Set tSchema = pCtx("schema")
    Set tId = ##class(Graph.KG.Ledger).MetaGet(pOp, "id", ""), tKey = ##class(Graph.KG.Ledger).MetaGet(pOp, "key", "")
    If $Data(pCtx("deletedNode", tId)) Return "node '" _ tId _ "' was deleted earlier in this changeset"
    If ..IsReserved(tKey) Return "reserved_property: '" _ tKey _ "'"
    Set tMissing = ..MissingNode(tSchema, tId)
    If tMissing '= "" Return tMissing
    Set tRS = ..Run("SELECT val FROM " _ tSchema _ ".rdf_props WHERE s = ? AND ""key"" = ? AND " _ ..#DEFAULTGRAPH, tId, tKey)
    If tRS.%SQLCODE < 0 Return "property lookup failed: " _ tRS.%Message
    If 'tRS.%Next() {
        // spec 265: removing a property that could not be read resolves it to absent
        If ..NodeUnread(tId, "p:" _ tKey) {
            Do ..Rec(.pRecords, "remove_prop", "node", tId, tKey, ..EncNull(), ..EncNull(), "", "prior_unreadable")
            Do ..KillNodeUnread(tId, "p:" _ tKey)
            Return ""
        }
        Return "property_not_present: '" _ tKey _ "' on '" _ tId _ "'"
    }
    Set tCur = tRS.%GetData(1)
    Set tRS = ..Run("DELETE FROM " _ tSchema _ ".rdf_props WHERE s = ? AND ""key"" = ? AND " _ ..#DEFAULTGRAPH, tId, tKey)
    If tRS.%SQLCODE < 0 Return "delete property failed: " _ tRS.%Message
    Do ..Rec(.pRecords, "remove_prop", "node", tId, tKey, ..Enc(tCur), ..EncNull())
    Return ""
}

/// Snapshot of a node's labels and properties as canonical JSON (prior value for delete_node).
ClassMethod NodeSnapshotJson(pSchema As %String, pId As %String) As %String
{
    Set tLabels = []
    Set tRS = ..Run("SELECT label FROM " _ pSchema _ ".rdf_labels WHERE s = ? AND " _ ..#DEFAULTGRAPH _ " ORDER BY label", pId)
    While (tRS.%SQLCODE >= 0) && tRS.%Next() { Do tLabels.%Push(tRS.%GetData(1)) }
    Set tProps = {}
    Set tRS = ..Run("SELECT ""key"", val FROM " _ pSchema _ ".rdf_props WHERE s = ? AND " _ ..#DEFAULTGRAPH _ " ORDER BY ""key""", pId)
    While (tRS.%SQLCODE >= 0) && tRS.%Next() {
        If '..IsReserved(tRS.%GetData(1)) Do tProps.%Set(tRS.%GetData(1), tRS.%GetData(2))
    }
    Set tObj = {}
    Do tObj.%Set("labels", tLabels)
    Do tObj.%Set("props", tProps)
    Return tObj.%ToJSON()
}

/// Delete a node row with its labels, props and embeddings, appending one delete_node record.
ClassMethod DeleteNodeRows(pSchema As %String, pId As %String, ByRef pRecords, pFlags As %String = "", pMark As %String = "") As %String
{
    Set tPrior = ..NodeSnapshotJson(pSchema, pId)
    // `node_id`, not `id`: spec 227 re-keyed both tables, and this DELETE's status
    // is not checked, so naming the old column left a deleted node's vectors behind
    // with nothing said about it. Every delete is the default graph's, where the ledger
    // keeps nodes: by node id alone they took the node from every graph (4.6.0 R290).
    Do ..Run("DELETE FROM " _ pSchema _ ".kg_NodeEmbeddings WHERE node_id = ? AND " _ ..#DEFAULTGRAPH, pId)
    Do ..Run("DELETE FROM " _ pSchema _ ".kg_NodeEmbeddings_optimized WHERE node_id = ? AND " _ ..#DEFAULTGRAPH, pId)
    Set tRS = ..Run("DELETE FROM " _ pSchema _ ".rdf_labels WHERE s = ? AND " _ ..#DEFAULTGRAPH, pId)
    If tRS.%SQLCODE < 0 Return "delete labels failed: " _ tRS.%Message
    Set tRS = ..Run("DELETE FROM " _ pSchema _ ".rdf_props WHERE s = ? AND " _ ..#DEFAULTGRAPH, pId)
    If tRS.%SQLCODE < 0 Return "delete props failed: " _ tRS.%Message
    Set tRS = ..Run("DELETE FROM " _ pSchema _ ".nodes WHERE node_id = ? AND " _ ..#DEFAULTGRAPH, pId)
    If tRS.%SQLCODE < 0 Return "delete node failed: " _ tRS.%Message
    // spec 265: what could not be read about the node goes with it. pMark: the node is not deleted but could not
    // be read, and the record says so (prior is what it held).
    Do ..KillNodeUnread(pId)
    If pMark '= "" {
        Do ..Rec(.pRecords, "mark_unreadable", "node", pId, "", ..Enc(tPrior), ..Enc(pMark))
    } Else {
        Do ..Rec(.pRecords, "delete_node", "node", pId, "", ..Enc(tPrior), ..EncNull(), "", pFlags)
    }
    Return ""
}

/// FR-011: strict fails on incident live relationships; detach cascades them in statement-id order.
ClassMethod OpDeleteNode(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords, ByRef pFirst As %String, ByRef pLast As %String) As %String
{
    Set tSchema = pCtx("schema"), tSeq = pCtx("seq")
    Set tId = ##class(Graph.KG.Ledger).MetaGet(pOp, "id", "")
    Set tMode = ##class(Graph.KG.Ledger).MetaGet(pOp, "mode", "strict")
    If $Data(pCtx("deletedNode", tId)) Return "node '" _ tId _ "' was deleted earlier in this changeset"
    If '..NodeExists(tSchema, tId) && ..NodeUnread(tId, "*") {
        Do ..KillNodeUnread(tId)
        Do ..Rec(.pRecords, "delete_node", "node", tId, "", ..EncNull(), ..EncNull(), "", "prior_unreadable")
        Set pCtx("deletedNode", tId) = 1
        Return ""
    }
    If '..NodeExists(tSchema, tId) Return "node_not_found: '" _ tId _ "'"
    Set tWasUnread = ..NodeUnread(tId, "*")
    Set pCtx("detaching", tId) = 1
    // incident live relationships of the default graph's node only. A named graph's edge ends at that graph's
    // node of the same id, which this delete leaves; before 4.6.0 R290 such an edge refused a strict delete,
    // and a detach delete removed it.
    Kill tSort
    Set tRS = ..Run("SELECT %ID, s, p, o_id, graph_id, qualifiers FROM " _ tSchema _ ".rdf_edges WHERE (s = ? OR o_id = ?) AND " _ ..#DEFAULTGRAPH, tId, tId)
    If tRS.%SQLCODE < 0 Return "incident lookup failed: " _ tRS.%Message
    Set tCount = 0
    While tRS.%Next() {
        Set tCount = tCount + 1
        Set tS = tRS.%GetData(2), tP = tRS.%GetData(3), tO = tRS.%GetData(4), tG = tRS.%GetData(5)
        Set tStmt = ..StmtOfRow(tRS.%GetData(1), tS, tP, tO, tG)
        Set tFlags = "cascade"
        If tMode = "detach" {
            If tStmt = "" {
                Set tStmt = ..AllocStmt(tSeq, tS, tP, tO, tG, .pFirst, .pLast)
                Set tFlags = "cascade,assigned_stmt"
            }
            Set tSort(+tStmt) = $ListBuild(tRS.%GetData(1), tS, tP, tO, tG, tRS.%GetData(6), tFlags)
        }
    }
    If tCount > 0 {
        If tMode '= "detach" Return "node_has_relationships: '" _ tId _ "' has " _ tCount _ " live relationship(s); use mode=detach"
        Set tK = ""
        For {
            Set tK = $Order(tSort(tK))
            Quit:tK=""
            Set tRow = tSort(tK)
            Set tReason = ..DeleteRelInternal(tSchema, tSeq, tK, $ListGet(tRow, 1), $ListGet(tRow, 2), $ListGet(tRow, 3), $ListGet(tRow, 4), $ListGet(tRow, 5), ..ParseQuals($ListGet(tRow, 6)), $ListGet(tRow, 7), .pRecords, .pCtx)
            If tReason '= "" Return tReason
        }
    }
    Set tReason = ..DeleteNodeRows(tSchema, tId, .pRecords, $Select(tWasUnread: "prior_unreadable", 1: ""))
    If tReason '= "" Return tReason
    Set pCtx("deletedNode", tId) = 1
    Return ""
}

/// ---------------------------------------------------------------- relationship ops

ClassMethod QualsJson(pQuals As %DynamicObject) As %String
{
    // canonical: sorted keys
    Kill tKeys
    Set tIter = pQuals.%GetIterator()
    While tIter.%GetNext(.tK, .tV) { Set tKeys(tK) = "" _ tV }
    Set tOut = {}
    Set tK = ""
    For {
        Set tK = $Order(tKeys(tK))
        Quit:tK=""
        Do tOut.%Set(tK, tKeys(tK))
    }
    Return tOut.%ToJSON()
}

ClassMethod WeightOf(pQuals As %DynamicObject) As %String
{
    If '$IsObject(pQuals) Return "1.0"
    If 'pQuals.%IsDefined("weight") Return "1.0"
    Set tW = pQuals.%Get("weight")
    If tW = "" Return "1.0"
    Return tW
}

ClassMethod IsNumeric(pValue As %String) As %Boolean
{
    Return (pValue '= "") && $IsValidNum(pValue)
}

ClassMethod OpCreateRel(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords, ByRef pStmtIds As %DynamicObject, ByRef pFirst As %String, ByRef pLast As %String, pUpsert As %Boolean) As %String
{
    Set tSchema = pCtx("schema"), tSeq = pCtx("seq"), tIdx = pCtx("opIndex")
    Set tT = pOp.%Get("tuple")
    If '$IsObject(tT) Return "tuple is required"
    Set tS = ##class(Graph.KG.Ledger).MetaGet(tT, "s", ""), tP = ##class(Graph.KG.Ledger).MetaGet(tT, "p", "")
    Set tO = ##class(Graph.KG.Ledger).MetaGet(tT, "o", ""), tG = ##class(Graph.KG.Ledger).MetaGet(tT, "graph", "")
    If (tS = "") || (tP = "") || (tO = "") Return "tuple requires s, p and o"
    If $Data(pCtx("deletedNode", tS)) || $Data(pCtx("deletedNode", tO)) Return "endpoint was deleted earlier in this changeset"
    Set tMissing = ..EndpointCheck(tSchema, tS)
    If tMissing '= "" Return tMissing
    Set tMissing = ..EndpointCheck(tSchema, tO)
    If tMissing '= "" Return tMissing
    Set tQuals = pOp.%Get("quals")
    If '$IsObject(tQuals) Set tQuals = {}
    If tQuals.%IsDefined("weight") && '..IsNumeric("" _ tQuals.%Get("weight")) Return "qualifier 'weight' must be numeric"
    Set tEdgeId = ..FindEdge(tSchema, tS, tP, tO, tG, .tCur, .tRows)
    // ADR-0009 / spec 252: a temporal edge's marked row is derived, not a governed relationship. Creating the
    // relationship adopts that row (its qualifiers become the governed ones and the marker goes) instead of
    // refusing it as an existing relationship.
    // ParseQuals spells a JSON boolean as the string "true".
    Set tAdopt = (tEdgeId '= "") && ($IsObject(tCur)) && (tCur.%Get("temporal") = "true")
    If (tEdgeId '= "") && ('tAdopt) {
        If 'pUpsert Return "relationship_exists: " _ tS _ " -[" _ tP _ "]-> " _ tO
        Set tAmbiguous = ..AmbiguousTuple(tS, tP, tO, tRows)
        If tAmbiguous '= "" Return tAmbiguous
        // merge qualifiers onto the live relationship
        Set tStmt = $Get(^IVG.Ledger("tuple", tS, tP, tO, ##class(Graph.KG.Ledger).GKey(tG)), "")
        Set tFlags = ""
        If tStmt = "" { Set tStmt = ..AllocStmt(tSeq, tS, tP, tO, tG, .pFirst, .pLast)  Set tFlags = "assigned_stmt" }
        If $Data(pCtx("deletedStmt", tStmt)) Return "statement " _ tStmt _ " was deleted earlier in this changeset"
        Set tReason = ..MergeQuals(tSchema, tSeq, tStmt, tEdgeId, tS, tP, tO, tG, tCur, tQuals, tFlags, .pRecords)
        If tReason '= "" Return tReason
        Set pCtx("opStmt", tIdx) = tStmt
        Do pStmtIds.%Set("" _ tIdx, "" _ tStmt)
        Return ""
    }
    // create
    Set tQJson = ..QualsJson(tQuals)
    Set tReason = ..EnsureEndpoint(tSchema, tS, tG)
    If tReason '= "" Return tReason
    Set tReason = ..EnsureEndpoint(tSchema, tO, tG)
    If tReason '= "" Return tReason
    If tAdopt {
        Set tRS = ..Run("UPDATE " _ tSchema _ ".rdf_edges SET qualifiers = ? WHERE %ID = ?", tQJson, tEdgeId)
    } ElseIf tG = "" {
        Set tRS = ..Run("INSERT INTO " _ tSchema _ ".rdf_edges (s, p, o_id, qualifiers, graph_id) VALUES (?, ?, ?, ?, '')", tS, tP, tO, tQJson)
    } Else {
        Set tRS = ..Run("INSERT INTO " _ tSchema _ ".rdf_edges (s, p, o_id, qualifiers, graph_id) VALUES (?, ?, ?, ?, ?)", tS, tP, tO, tQJson, tG)
    }
    If tRS.%SQLCODE < 0 Return "insert relationship failed: " _ tRS.%Message
    Set tStmt = ..AllocStmt(tSeq, tS, tP, tO, tG, .pFirst, .pLast)
    // Adjacency: when the Graph.KG.GraphIndex functional index is compiled it already
    // wrote ^KG("out"/"in") for this row; only set the weight then. Otherwise maintain it.
    //
    // ForIndex, not GKey: ^KG spells the default graph as the integer 0 and the
    // ledger's own tuple index spells it $Char(1) (ADR-0003). Deriving the ^KG key
    // with GKey put every default-graph commit at ^KG("out", $Char(1), ...), which
    // no reader walks — the SQL row was right and the traversal saw nothing.
    Set tGKey = ##class(Graph.KG.GraphKey).ForIndex(tG)
    // Graph.KG.Adjacency is the one writer of out/in (spec 245). An edge already in the
    // mirror gets its weight refreshed and no counter moves; a new one is Put.
    If ##class(Graph.KG.Adjacency).Indexed() {
        // Spec 252: the row's adjacency functional index wrote ^KG with the INSERT / UPDATE above.
    } ElseIf $Data(^KG("out", tGKey, tS, tP, tO)) {
        Do ##class(Graph.KG.Adjacency).Reweight(tGKey, tS, tP, tO, ..WeightOf(tQuals))
    } Else {
        Do ##class(Graph.KG.Adjacency).Put(tGKey, tS, tP, tO, ..WeightOf(tQuals))
    }
    // spec 265: creating a relationship that could not be read states it, and ends the unreadable state of the
    // relationship and of every one of its qualifiers
    Set tWasUnread = ..RelUnread(tS, tP, tO, tG, "*")
    Do ..Rec(.pRecords, "create_rel", "rel", tStmt, "", ..EncNull(), ..Enc(..TupleJson(tS, tP, tO, tG)), tG, $Select(tWasUnread: "prior_unreadable", 1: ""))
    Do ..KillRelUnread(tS, tP, tO, tG)
    Kill tKeys
    Set tIter = tQuals.%GetIterator()
    While tIter.%GetNext(.tK, .tV) { Set tKeys(tK) = "" _ tV }
    Set tK = ""
    For {
        Set tK = $Order(tKeys(tK))
        Quit:tK=""
        Do ..Rec(.pRecords, "set_qual", "rel", tStmt, tK, ..EncNull(), ..Enc(tKeys(tK)), tG)
    }
    Set pCtx("opStmt", tIdx) = tStmt
    Do pStmtIds.%Set("" _ tIdx, "" _ tStmt)
    Return ""
}

/// Merge pNew into pCur for a live relationship (FR-009a/FR-009c) and persist.
ClassMethod MergeQuals(pSchema As %String, pSeq As %Integer, pStmt As %String, pEdgeId As %String, pS, pP, pO, pG, pCur As %DynamicObject, pNew As %DynamicObject, pFlags As %String, ByRef pRecords) As %String
{
    Set tChanged = 0
    Kill tKeys
    Set tIter = pNew.%GetIterator()
    While tIter.%GetNext(.tK, .tV) { Set tKeys(tK) = "" _ tV }
    Set tK = ""
    For {
        Set tK = $Order(tKeys(tK))
        Quit:tK=""
        Set tNewV = tKeys(tK)
        If pCur.%IsDefined(tK) && (("" _ pCur.%Get(tK)) = tNewV) Continue
        Set tPrior = $Select(pCur.%IsDefined(tK): ..Enc("" _ pCur.%Get(tK)), 1: ..EncNull())
        Do pCur.%Set(tK, tNewV)
        // spec 265: a value set on a qualifier that could not be read resolves it; the record says so
        Set tRecFlags = pFlags
        If ..RelUnread(pS, pP, pO, pG, "q:" _ tK) {
            Set tRecFlags = pFlags _ $Select(pFlags = "": "", 1: ",") _ "prior_unreadable"
            Do ..KillRelUnread(pS, pP, pO, pG, "q:" _ tK)
        }
        Do ..Rec(.pRecords, "set_qual", "rel", pStmt, tK, tPrior, ..Enc(tNewV), pG, tRecFlags)
        Set tChanged = 1
    }
    If 'tChanged Return ""
    Return ..PersistQuals(pSchema, pEdgeId, pS, pP, pO, pG, pCur)
}

ClassMethod PersistQuals(pSchema As %String, pEdgeId As %String, pS, pP, pO, pG, pQuals As %DynamicObject) As %String
{
    Set tRS = ..Run("UPDATE " _ pSchema _ ".rdf_edges SET qualifiers = ? WHERE %ID = ?", ..QualsJson(pQuals), pEdgeId)
    If tRS.%SQLCODE < 0 Return "update qualifiers failed: " _ tRS.%Message
    // weight projection (FR-009b): update adjacency value without touching degree counters
    //
    // The key is derived from the relationship's own graph. Hardcoding 0 refreshed
    // the default graph's weight for a change made in a named graph: the named
    // graph kept the stale weight and a graph the changeset never mentioned moved.
    Set tGKey = ##class(Graph.KG.GraphKey).ForIndex(pG)
    Set tW = ..WeightOf(pQuals)
    Do ##class(Graph.KG.Adjacency).Reweight(tGKey, pS, pP, pO, tW)
    Return ""
}

ClassMethod OpQual(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords, ByRef pFirst As %String, ByRef pLast As %String, pMode As %String) As %String
{
    Set tSchema = pCtx("schema"), tSeq = pCtx("seq")
    Set tReason = ..ResolveRef(pOp.%Get("ref"), .pCtx, .tStmt, .tEdgeId, .tS, .tP, .tO, .tG, .tCur, .tFlags, .pFirst, .pLast)
    If tReason '= "" Return tReason
    If pMode = "set" {
        Set tKey = ##class(Graph.KG.Ledger).MetaGet(pOp, "key", "")
        If tKey = "" Return "qualifier key is required"
        Set tVal = "" _ ##class(Graph.KG.Ledger).MetaGet(pOp, "value", "")
        If (tKey = "weight") && '..IsNumeric(tVal) Return "qualifier 'weight' must be numeric"
        Set tNew = {}
        Do tNew.%Set(tKey, tVal)
        Return ..MergeQuals(tSchema, tSeq, tStmt, tEdgeId, tS, tP, tO, tG, tCur, tNew, tFlags, .pRecords)
    }
    If pMode = "remove" {
        Set tKey = ##class(Graph.KG.Ledger).MetaGet(pOp, "key", "")
        If tKey = "" Return "qualifier key is required"
        If 'tCur.%IsDefined(tKey) {
            If ..RelUnread(tS, tP, tO, tG, "q:" _ tKey) {
                Do ..Rec(.pRecords, "remove_qual", "rel", tStmt, tKey, ..EncNull(), ..EncNull(), tG, tFlags _ $Select(tFlags = "": "", 1: ",") _ "prior_unreadable")
                Do ..KillRelUnread(tS, tP, tO, tG, "q:" _ tKey)
                Return ""
            }
            Return "qualifier_not_present: '" _ tKey _ "' on statement " _ tStmt
        }
        Set tPrior = "" _ tCur.%Get(tKey)
        Do tCur.%Remove(tKey)
        Do ..Rec(.pRecords, "remove_qual", "rel", tStmt, tKey, ..Enc(tPrior), ..EncNull(), tG, tFlags)
        Return ..PersistQuals(tSchema, tEdgeId, tS, tP, tO, tG, tCur)
    }
    // replace: remove keys not supplied, then merge supplied
    Set tNew = pOp.%Get("quals")
    If '$IsObject(tNew) Set tNew = {}
    If tNew.%IsDefined("weight") && '..IsNumeric("" _ tNew.%Get("weight")) Return "qualifier 'weight' must be numeric"
    Kill tExisting
    Set tIter = tCur.%GetIterator()
    While tIter.%GetNext(.tK, .tV) { Set tExisting(tK) = "" _ tV }
    Set tChanged = 0
    Set tK = ""
    For {
        Set tK = $Order(tExisting(tK))
        Quit:tK=""
        If tNew.%IsDefined(tK) Continue
        Do tCur.%Remove(tK)
        Do ..Rec(.pRecords, "remove_qual", "rel", tStmt, tK, ..Enc(tExisting(tK)), ..EncNull(), tG, tFlags)
        Set tChanged = 1
    }
    // spec 265: replace states the whole qualifier set, so a qualifier that could not be read and is not named is absent
    Set tUk = ""
    For {
        Set tUk = $Order(^IVG.Ledger("unread", "rel", tS, tP, tO, ##class(Graph.KG.Ledger).GKey(tG), tUk))
        Quit:tUk=""
        If $Extract(tUk, 1, 2) '= "q:" Continue
        Set tUq = $Extract(tUk, 3, *)
        If tNew.%IsDefined(tUq) Continue
        Do ..Rec(.pRecords, "remove_qual", "rel", tStmt, tUq, ..EncNull(), ..EncNull(), tG, tFlags _ $Select(tFlags = "": "", 1: ",") _ "prior_unreadable")
        Set tUnreadKill(tUq) = ""
    }
    Set tUq = ""
    For {
        Set tUq = $Order(tUnreadKill(tUq))
        Quit:tUq=""
        Do ..KillRelUnread(tS, tP, tO, tG, "q:" _ tUq)
    }
    Set tReason = ..MergeQuals(tSchema, tSeq, tStmt, tEdgeId, tS, tP, tO, tG, tCur, tNew, tFlags, .pRecords)
    If tReason '= "" Return tReason
    If tChanged Return ..PersistQuals(tSchema, tEdgeId, tS, tP, tO, tG, tCur)
    Return ""
}

/// Spec-224: write a temporal edge inside the ledger transaction.
/// Wire format: {op, tuple:{s,p,o,graph}, ts, weight, attrs, mode}
/// Delegates to Graph.KG.TemporalIndex.InsertEdge (spec-223 signature):
///   InsertEdge(graphId, source, predicate, target, timestamp, weight, attrsJSON, upsert, suppressReverseIndex, mode)
ClassMethod OpCreateTemporalEdge(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords) As %String
{
    Set tTuple = pOp.%Get("tuple")
    If '$IsObject(tTuple) Return "create_temporal_edge: tuple is required"
    Set tS  = ##class(Graph.KG.Ledger).MetaGet(tTuple, "s", "")
    Set tP  = ##class(Graph.KG.Ledger).MetaGet(tTuple, "p", "")
    Set tO  = ##class(Graph.KG.Ledger).MetaGet(tTuple, "o", "")
    Set tG  = ##class(Graph.KG.Ledger).MetaGet(tTuple, "graph", "")
    If (tS = "") || (tP = "") || (tO = "") Return "create_temporal_edge: tuple requires s, p, and o"
    Set tTs     = ##class(Graph.KG.Ledger).MetaGet(pOp, "ts", "")
    Set tWeight = ##class(Graph.KG.Ledger).MetaGet(pOp, "weight", "1.0")
    Set tMode   = ##class(Graph.KG.Ledger).MetaGet(pOp, "mode", "update")
    If tTs = "" Return "create_temporal_edge: ts is required"
    If '$IsValidNum(tTs, 1) Return "create_temporal_edge: ts must be an integer"
    // Attrs: JSON object or null/empty → ""
    Set tAttrsObj = pOp.%Get("attrs")
    Set tAttrsJSON = $Select($IsObject(tAttrsObj): tAttrsObj.%ToJSON(), 1: "")
    // Delegate to TemporalIndex (graphId as first arg; upsert=0, suppressReverseIndex=0)
    Set tSC = ##class(Graph.KG.TemporalIndex).InsertEdge(tG, tS, tP, tO, tTs, tWeight, tAttrsJSON, 0, 0, tMode)
    If $$$ISERR(tSC) Return "create_temporal_edge: InsertEdge failed: " _ $System.Status.GetErrorText(tSC)
    // Record for the revision diff
    Set tEntityId = tS _ "|" _ tP _ "|" _ tO _ "@" _ tTs
    Do ..Rec(.pRecords, "create_temporal_edge", "temporal_edge", tEntityId, "", ..EncNull(), ..Enc(..TupleJson(tS, tP, tO, tG)), tG)
    Return ""
}

ClassMethod OpDeleteRel(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords, ByRef pFirst As %String, ByRef pLast As %String) As %String
{
    // spec 265: a relationship that could not be read has no row and no live statement; deleting it by its tuple
    // states that it is absent
    Set tRef = pOp.%Get("ref")
    If $IsObject(tRef) && tRef.%IsDefined("tuple") && $IsObject(tRef.%Get("tuple")) {
        Set tT = tRef.%Get("tuple")
        Set tS = ##class(Graph.KG.Ledger).MetaGet(tT, "s", ""), tP = ##class(Graph.KG.Ledger).MetaGet(tT, "p", "")
        Set tO = ##class(Graph.KG.Ledger).MetaGet(tT, "o", ""), tG = ##class(Graph.KG.Ledger).MetaGet(tT, "graph", "")
        If (tS '= "") && (tP '= "") && (tO '= "") && ..RelUnread(tS, tP, tO, tG, "*") {
            Do ..Rec(.pRecords, "delete_rel", "rel", ..TupleJson(tS, tP, tO, tG), "", ..EncNull(), ..EncNull(), tG, "prior_unreadable")
            Do ..KillRelUnread(tS, tP, tO, tG)
            Return ""
        }
    }
    Set tReason = ..ResolveRef(pOp.%Get("ref"), .pCtx, .tStmt, .tEdgeId, .tS, .tP, .tO, .tG, .tCur, .tFlags, .pFirst, .pLast)
    If tReason '= "" Return tReason
    Return ..DeleteRelInternal(pCtx("schema"), pCtx("seq"), tStmt, tEdgeId, tS, tP, tO, tG, tCur, tFlags, .pRecords, .pCtx)
}

/// A parallel statement of the tuple that is still live becomes the tuple index's: the row the table still holds at the
/// tuple, and the live statement bound to it. No row left (the usual case), or none bound: nothing.
ClassMethod RepointTuple(pSchema As %String, pS As %String, pP As %String, pO As %String, pG As %String)
{
    Set tEdgeId = ..FindEdge(pSchema, pS, pP, pO, pG)
    If tEdgeId = "" Quit
    Set tId = ""
    For {
        Set tId = $Order(^IVG.Ledger("stmt", tId), 1, tRow)
        Quit:tId=""
        If ($ListGet(tRow, 7, "") = tEdgeId) && ($ListGet(tRow, 6, "") = "") && ($ListGet(tRow, 1) = pS) && ($ListGet(tRow, 2) = pP) && ($ListGet(tRow, 3) = pO) {
            Set ^IVG.Ledger("tuple", pS, pP, pO, ##class(Graph.KG.Ledger).GKey(pG)) = tId
            Quit
        }
    }
}

/// Delete one live relationship: cascade reifications, delete the row, close the statement,
/// maintain adjacency, and record delete_rel (prior = tuple+qualifiers JSON).
ClassMethod DeleteRelInternal(pSchema As %String, pSeq As %Integer, pStmt As %String, pEdgeId As %String, pS, pP, pO, pG, pQuals As %DynamicObject, pFlags As %String, ByRef pRecords, ByRef pCtx, pMark As %String = "") As %String
{
    // reification cascade (FR-012)
    // Keyed by edge_id. It read WHERE %ID = ?, the reification row's own id, so it found the
    // reifiers of this relationship only when that id happened to equal the edge id.
    Set tRS = ..Run("SELECT reifier_id FROM " _ pSchema _ ".rdf_reifications WHERE edge_id = ?", pEdgeId)
    If tRS.%SQLCODE >= 0 {
        Kill tReifiers
        Set tN = 0
        While tRS.%Next() { Set tN = tN + 1, tReifiers(tN) = tRS.%GetData(1) }
        For tI = 1:1:tN {
            Set tR = tReifiers(tI)
            Do ..Run("DELETE FROM " _ pSchema _ ".rdf_reifications WHERE reifier_id = ?", tR)
            If ..NodeExists(pSchema, tR) {
                Set tReason = ..DeleteNodeRows(pSchema, tR, .pRecords, "cascade")
                If tReason '= "" Return tReason
                Set pCtx("deletedNode", tR) = 1
            }
        }
    }
    Set tPriorObj = {}
    Do tPriorObj.%Set("graph", $Select(pG = "": "", 1: pG), $Select(pG = "": "null", 1: "string"))
    Do tPriorObj.%Set("o", pO)
    Do tPriorObj.%Set("p", pP)
    Do tPriorObj.%Set("quals", {}.%FromJSON(..QualsJson(pQuals)))
    Do tPriorObj.%Set("s", pS)
    // ^KG's key for the graph the relationship was in, not the default graph's
    Set tGKey = ##class(Graph.KG.GraphKey).ForIndex(pG)
    // Without the adjacency functional index this writer keeps ^KG itself, and in a multigraph (spec 234) the entry
    // to remove is the row's own edge, named by its ekey: read it before the row goes.
    Set tAdjIndexed = ##class(Graph.KG.Adjacency).Indexed()
    Set tEkey = 0
    If ('tAdjIndexed) && ($Get(^IVG.GraphMode(tGKey)) = "multi") {
        Set tRS = ..Run("SELECT ekey FROM " _ pSchema _ ".rdf_edges WHERE %ID = ?", pEdgeId)
        If tRS.%SQLCODE < 0 Return "delete relationship failed: its ekey could not be read: " _ tRS.%Message
        If tRS.%Next() Set tEkey = +tRS.%GetData(1)
    }
    Set tRS = ..Run("DELETE FROM " _ pSchema _ ".rdf_edges WHERE %ID = ?", pEdgeId)
    If tRS.%SQLCODE < 0 Return "delete relationship failed: " _ tRS.%Message
    // the tuple index names one live statement of the tuple: leave it when it names another one, and when it named
    // this one hand it to a parallel statement that is still live
    Set tIndexed = ($Get(^IVG.Ledger("tuple", pS, pP, pO, ##class(Graph.KG.Ledger).GKey(pG)), "") = pStmt)
    If tIndexed Kill ^IVG.Ledger("tuple", pS, pP, pO, ##class(Graph.KG.Ledger).GKey(pG))
    Set tRow = $Get(^IVG.Ledger("stmt", pStmt), "")
    If tRow '= "" Set ^IVG.Ledger("stmt", pStmt) = $ListBuild($ListGet(tRow, 1), $ListGet(tRow, 2), $ListGet(tRow, 3), $ListGet(tRow, 4), $ListGet(tRow, 5), pSeq)
    If tIndexed Do ..RepointTuple(pSchema, pS, pP, pO, pG)
    // Adjacency. With the functional index (spec 252) the row DELETE above already changed ^KG and the integer index; in a
    // multigraph it took this edge's entry and left the triple to the parallel edges still live, so ^KG still holding
    // the triple here means another edge holds it, and it stays. Without the index the entry goes here, as the index
    // would remove it: by the row's ekey in a multigraph, and outside one only when no other row holds the triple.
    If ('tAdjIndexed) && $Data(^KG("out", tGKey, pS, pP, pO)) {
        Set tSC = ##class(Graph.KG.Adjacency).RowRemove(pG, pS, pP, pO, tEkey, pEdgeId)
        If $$$ISERR(tSC) Return "delete relationship failed: adjacency: " _ $System.Status.GetErrorText(tSC)
    }
    // spec 265: what could not be read about the relationship's qualifiers goes with it. pMark: the relationship is
    // not deleted but could not be read, and the record says so (prior is what it held).
    Do ..KillRelUnread(pS, pP, pO, pG)
    If pMark '= "" {
        Do ..Rec(.pRecords, "mark_unreadable", "rel", pStmt, "", ..Enc(tPriorObj.%ToJSON()), ..Enc(pMark), pG, pFlags)
    } Else {
        Do ..Rec(.pRecords, "delete_rel", "rel", pStmt, "", ..Enc(tPriorObj.%ToJSON()), ..EncNull(), pG, pFlags)
    }
    Set pCtx("deletedStmt", pStmt) = 1
    If pMark = "" {
        Do ..DropStubEndpoint(pSchema, pS, .pCtx)
        If pO '= pS Do ..DropStubEndpoint(pSchema, pO, .pCtx)
    }
    Return ""
}

}
