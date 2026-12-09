/// Spec 266 T055b: the genesis and the adoption of a typed namespace (Graph.KG.TypedLedger), which record each value
/// with its kind (contracts/ledger-format.md, "Record").
///
/// Graph.KG.LedgerGenesis keeps its 4.8.0 bodies (FR-026) and records each value as its text. Here a property's and a
/// qualifier leaf's record carries the kind and canonical text data-model.md gives the stored value and its marker
/// (Graph.KG.TypedLedgerApply.NodeValue, LeafValue), with pt=, nt= and rv=2 after its genesis or adoption flags, as a
/// typed commit records it: a reconstruct or an as-of read of the genesis answers each value with the kind it was
/// written with. A record that holds no value (a node, a label, a relationship) is LedgerGenesis's.
///
/// Pure ObjectScript (AGENTS.md hard rule 2).
Class Graph.KG.TypedLedgerGenesis Extends Graph.KG.LedgerGenesis
{

/// LedgerGenesis.Capture with typed value records. The scans are the statements verify() sends
/// (replay.canonical_selects), the relationship one with each row's ekey, which keys its marker.
ClassMethod Capture(pSeq As %Integer, pSchema As %String, ByRef pRecords, ByRef pFirst As %String, ByRef pLast As %String) As %String
{
    Set pRecords = $Get(pRecords, 0)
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
    // properties (reserved names excluded, FR-014b): ordered by s, key, graph_id; each with its kind
    Set tErr = ..Scan("SELECT s, ""key"", val, graph_id FROM " _ pSchema _ ".rdf_props", $ListBuild(1, 2, 4), "prop")
    If tErr '= "" {
        Kill ^||IVG.GenesisScan
        Return tErr
    }
    Set tRef = $Query(^||IVG.GenesisScan(""))
    While tRef '= "" {
        Set tRow = @tRef
        Set tRef = $Query(@tRef)
        Set tS = $ListGet(tRow, 1), tKey = $ListGet(tRow, 2), tG = ..GraphOf($ListGet(tRow, 4))
        If ##class(Graph.KG.LedgerApply).IsReserved(tKey) Continue
        Do ##class(Graph.KG.TypedLedgerApply).NodeValue($ListGet(tRow, 3), ##class(Graph.KG.TypedStore).GetProp(tG, tS, tKey), .tKind, .tText)
        Do ##class(Graph.KG.LedgerApply).Rec(.pRecords, "set_prop", "node", tS, tKey, "N", "S" _ tText, tG, ##class(Graph.KG.TypedLedgerApply).TypeFlags("genesis", "null", tKind))
    }
    // relationships: ordered by s, p, o_id, graph_id; each leaf with its kind
    Set tErr = ..Scan("SELECT s, p, o_id, graph_id, qualifiers, ekey FROM " _ pSchema _ ".rdf_edges", $ListBuild(1, 2, 3, 4), "edge")
    If tErr '= "" {
        Kill ^||IVG.GenesisScan
        Return tErr
    }
    Set tRef = $Query(^||IVG.GenesisScan(""))
    While tRef '= "" {
        Set tRow = @tRef
        Set tRef = $Query(@tRef)
        // a temporal edge's marked row (ADR-0009) is no governed statement (LedgerGenesis.Capture)
        If ..TemporalMarked($ListGet(tRow, 5)) Continue
        Set tS = $ListGet(tRow, 1), tP = $ListGet(tRow, 2), tO = $ListGet(tRow, 3), tG = $ListGet(tRow, 4)
        Set tStmt = ##class(Graph.KG.LedgerApply).AllocStmt(pSeq, tS, tP, tO, tG, .pFirst, .pLast)
        Set tM("x" _ tS, "x" _ tP, "x" _ tO, "x" _ tG, $Increment(tM)) = $ListBuild(tStmt, $ListGet(tRow, 5))
        Do ##class(Graph.KG.LedgerApply).Rec(.pRecords, "create_rel", "rel", tStmt, "", "N", "S" _ ##class(Graph.KG.LedgerApply).TupleJson(tS, tP, tO, tG), tG, "genesis")
        Try {
            Do ##class(Graph.KG.TypedLedgerApply).RawLeaves($ListGet(tRow, 5), ##class(Graph.KG.TypedStore).GetQual(..GraphOf(tG), tS, tP, tO, $ListGet(tRow, 6)), .tL, .tLM)
        } Catch {
            // qualifiers that are not JSON hold no leaf (LedgerApply.ParseQuals)
            Kill tL, tLM
        }
        Set tK = ""
        For {
            Set tK = $Order(tL(tK), 1, tLeaf)
            Quit:tK=""
            Do ##class(Graph.KG.TypedLedgerApply).LeafValue(tLeaf, $Get(tLM(tK)), .tKind, .tText)
            Do ##class(Graph.KG.LedgerApply).Rec(.pRecords, "set_qual", "rel", tStmt, tK, "N", "S" _ tText, tG, ##class(Graph.KG.TypedLedgerApply).TypeFlags("genesis", "null", tKind))
        }
    }
    Kill ^||IVG.GenesisScan
    Do ..BindParallel(pSchema, .tM)
    Return ""
}

/// LedgerGenesis.Adopt, then each value record it wrote typed. An adoption records writes that have already happened,
/// so the adopted value's kind and canonical text are the store's, read with its marker; the prior value's kind is
/// the one its typed record gave it (the item's prior_type), else the kind 4.8.0 reads from its text. pItems: as
/// LedgerGenesis.Adopt's, each item also with an optional "prior_type".
ClassMethod Adopt(pItems As %DynamicArray, pSeq As %Integer, pSchema As %String, ByRef pRecords, ByRef pFirst As %String, ByRef pLast As %String) As %String
{
    Set tStart = $Get(pRecords, 0)
    Set tErr = ##super(pItems, pSeq, pSchema, .pRecords, .pFirst, .pLast)
    If tErr '= "" Return tErr
    // LedgerGenesis.Adopt writes one record per item, in order
    If (pRecords - tStart) '= pItems.%Size() Return ##class(Graph.KG.Ledger).Err("inconsistent", "adoption wrote " _ (pRecords - tStart) _ " records for " _ pItems.%Size() _ " items")
    For tN = (tStart + 1):1:pRecords {
        Set tRec = pRecords(tN), tOp = $ListGet(tRec, 1)
        If ",set_prop,remove_prop,set_qual,remove_qual," '[ ("," _ tOp _ ",") Continue
        Set tItem = pItems.%Get(tN - tStart - 1)
        Set tRel = ($ListGet(tRec, 2) = "rel"), tId = $ListGet(tRec, 3), tAttr = $ListGet(tRec, 4), tG = $ListGet(tRec, 7)
        // the prior value: its recorded kind, else 4.8.0's reading of its text
        Set tPrior = $ListGet(tRec, 5), tPriorKind = "null"
        If tPrior '= "N" {
            Set tPriorText = $Extract(tPrior, 2, *)
            Set tPriorKind = ##class(Graph.KG.Ledger).MetaGet(tItem, "prior_type", "")
            If tPriorKind = "" {
                Do ..Reading(tRel, tPriorText, .tPriorKind, .tPriorText)
                Set tPrior = "S" _ tPriorText
            }
        }
        // the adopted value: the store's
        Set tNew = $ListGet(tRec, 6), tNewKind = "null"
        If tNew '= "N" {
            If tRel {
                Set tFound = ..LiveLeaf(pSchema, tId, tAttr, .tNewKind, .tNewText)
            } Else {
                Set tFound = ..LiveProp(pSchema, tId, tAttr, tG, .tNewKind, .tNewText)
            }
            If 'tFound Do ..Reading(tRel, $Extract(tNew, 2, *), .tNewKind, .tNewText)
            Set tNew = "S" _ tNewText
        }
        Set $List(tRec, 5) = tPrior, $List(tRec, 6) = tNew
        Set $List(tRec, 8) = ##class(Graph.KG.TypedLedgerApply).TypeFlags($ListGet(tRec, 8), tPriorKind, tNewKind)
        Set pRecords(tN) = tRec
    }
    Return ""
}

/// The kind and canonical text 4.8.0 reads from text pText of a node value (pRel 0) or a relationship leaf (pRel 1),
/// which holds no marker (typed_kinds.node_reading_480, rel_reading_480).
ClassMethod Reading(pRel As %Boolean, pText As %String, Output pKind As %String, Output pCanon As %String) [ Private ]
{
    If pRel {
        Do ##class(Graph.KG.TypedLedgerApply).LeafValue(##class(Graph.KG.TypedLedgerApply).JsonString(pText), "", .pKind, .pCanon)
    } Else {
        Do ##class(Graph.KG.TypedLedgerApply).NodeValue(pText, "", .pKind, .pCanon)
    }
}

/// 1 with the kind and canonical text of property pKey of node pId in graph pG ("" the default graph) as stored, read
/// with its marker; 0 when the node has no such property.
ClassMethod LiveProp(pSchema As %String, pId As %String, pKey As %String, pG As %String, Output pKind As %String, Output pText As %String) As %Boolean [ Private ]
{
    Set tSql = "SELECT val FROM " _ pSchema _ ".rdf_props WHERE s = ? AND ""key"" = ? AND "
    If pG = "" {
        Set tRS = ##class(Graph.KG.LedgerApply).Run(tSql _ ##class(Graph.KG.LedgerApply).#DEFAULTGRAPH, pId, pKey)
    } Else {
        Set tRS = ##class(Graph.KG.LedgerApply).Run(tSql _ "graph_id = ?", pId, pKey, pG)
    }
    If (tRS.%SQLCODE < 0) || 'tRS.%Next() Return 0
    Do ##class(Graph.KG.TypedLedgerApply).NodeValue(tRS.%GetData(1), ##class(Graph.KG.TypedStore).GetProp(pG, pId, pKey), .pKind, .pText)
    Return 1
}

/// 1 with the kind and canonical text of leaf pKey of statement pStmt's live row as stored, read with the row's
/// marker; 0 when the statement has no live row holding that leaf.
ClassMethod LiveLeaf(pSchema As %String, pStmt As %String, pKey As %String, Output pKind As %String, Output pText As %String) As %Boolean [ Private ]
{
    Set tRow = $Get(^IVG.Ledger("stmt", pStmt))
    If tRow = "" Return 0
    Set tEdgeId = ##class(Graph.KG.LedgerApply).RowOfStmt(pSchema, tRow, .tQuals)
    If tEdgeId = "" Return 0
    Set tErr = ##class(Graph.KG.TypedLedgerApply).RelLeaves(pSchema, tEdgeId, $ListGet(tRow, 1), $ListGet(tRow, 2), $ListGet(tRow, 3), ..GraphOf($ListGet(tRow, 4)), .tL, .tM, .tEkey)
    If (tErr '= "") || '$Data(tL(pKey)) Return 0
    Do ##class(Graph.KG.TypedLedgerApply).LeafValue(tL(pKey), $Get(tM(pKey)), .pKind, .pText)
    Return 1
}

}
