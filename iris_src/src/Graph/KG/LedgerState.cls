/// Spec 265 FR-009 — the replayed graph state and the state-root tree the ledger keeps, so that a revision can record the
/// root of the graph as it stands after it, in the commit transaction, without reading the graph.
///
/// The construction is published in docs/ledger-state-root.md; iris_vector_graph/ledger/state_root.py is its Python
/// reference (StateTree, StateRootTracker), and iris_vector_graph/ledger/replay.py:GraphState is the replay whose rules
/// this class repeats. tests/e2e/test_480_stateroot_e2e.py holds the two to each other on random histories, including
/// records the server would refuse. Read both before changing a rule here: a root that differs from the Python replay's
/// is a verify() failure on every ledger that recorded it.
///
/// Storage (all in ^IVG.Ledger, so PurgeAll takes it with the rest; nothing here holds what a record does not):
///   ("sr","at")                              the seq the replayed state and the tree reflect (absent: neither is valid)
///   ("sh","n",gs,"k"_id)                     a node of one graph: $LB(unreadable, labelsUnreadable, implicit)
///   ("sh","n",gs,"k"_id,"l","k"_label)       "" a label
///   ("sh","n",gs,"k"_id,"p","k"_key)         "S"_value, or "U" for a property that could not be read
///   ("sh","ni","k"_id,gs)                    "" the named graphs that hold the id
///   ("sh","s","i"_stmtId)                    $LB(s, p, o, graph)   a statement
///   ("sh","s","i"_stmtId,"q","k"_key)        "S"_value | "U"       a qualifier
///   ("sh","t","k"_s,"k"_p,"k"_o,gs,"i"_stmtId)  ""  a live statement of a tuple (several may share one: parallel edges)
///   ("sh","u","k"_s,"k"_p,"k"_o,gs)          ""  a relationship that could not be read
///   ("tr",kind,"E",path4,hex(H(key)))        $LB(entity hash, key bytes)      kind "n" (nodes) | "r" (relationships)
///   ("tr",kind,path)                         the hash of the bucket at path (1 to 4 hex digits)
///   ("tr",kind,"R")                          the kind root;   ("tr","top")  the root
/// gs is "d" for the default graph and "g"_name for a named one. User text is a subscript only behind a one character
/// prefix: an empty string is not a subscript, "10" sorts before "9", and the prefix makes every text sort as plain
/// characters. Hashes are stored as raw bytes. Names that are sorted for hashing are sorted by their UTF-8 bytes.
///
/// Work is counted in ^||IVG.SRCost (hash operations and bytes absorbed, entities hashed), for the budget test.
Class Graph.KG.LedgerState Extends %RegisteredObject
{

Parameter LEVELS = 4;

Parameter HEXDIGITS = "0123456789abcdef";

/// The attribute of the record a redaction revision writes for a run of revisions whose roots it can no longer
/// reproduce (state_root.REDACTED_ROOTS_ATTR): the first seq is the record's id, the last its new value.
Parameter NOTEATTR = "state_root";

/// ---------------------------------------------------------------- hashing (docs/ledger-state-root.md, "The hash functions")

ClassMethod Sha(pBytes As %String) As %String
{
    Set ^||IVG.SRCost("ops") = $Get(^||IVG.SRCost("ops")) + 1
    Set ^||IVG.SRCost("bytes") = $Get(^||IVG.SRCost("bytes")) + $Length(pBytes)
    Return $System.Encryption.SHAHash(256, pBytes)
}

ClassMethod Hex(pRaw As %String) As %String
{
    Return $ZConvert(##class(%xsd.hexBinary).LogicalToXSD(pRaw), "L")
}

ClassMethod Bytes(pText As %String) As %String
{
    Return $ZConvert(pText, "O", "UTF8")
}

ClassMethod U32(pN As %Integer) As %String
{
    Return $Char(pN \ 16777216, (pN \ 65536) # 256, (pN \ 256) # 256, pN # 256)
}

/// H(0x00 || utf8(v)); the leaf of the empty string is a constant, as in the Python reference (not counted).
ClassMethod Leaf(pValue As %String) As %String
{
    If pValue = "" Return $System.Encryption.SHAHash(256, $Char(0))
    Return ..Sha($Char(0) _ ..Bytes(pValue))
}

ClassMethod UnreadableHash() As %String
{
    Return $System.Encryption.SHAHash(256, $Char(2))
}

ClassMethod EmptyInterior() As %String
{
    Return $System.Encryption.SHAHash(256, $Char(1))
}

/// interior({name: hash}): pChildren("k"_nameBytes) = hash, taken in the order of the name bytes. No children: the
/// constant H(0x01) (not counted).
ClassMethod Interior(ByRef pChildren) As %String
{
    Set tKey = $Order(pChildren(""))
    If tKey = "" Return ..EmptyInterior()
    Set tIn = $Char(1)
    While tKey '= "" {
        Set tName = $Extract(tKey, 2, *)
        Set tIn = tIn _ ..U32($Length(tName)) _ tName _ pChildren(tKey)
        Set tKey = $Order(pChildren(tKey))
    }
    Return ..Sha(tIn)
}

/// The hash of a node from the local arrays pLabels("k"_label) and pProps("k"_key) = "S"_value | "U". pUnreadable: the
/// node could not be read and holds a label or a property all the same (recorded after the mark): a third child, "u",
/// the unreadable leaf (docs/ledger-state-root.md, "A node that could not be read and holds state").
ClassMethod NodeHash(pLabelsUnread As %Boolean, ByRef pLabels, ByRef pProps, pUnreadable As %Boolean = 0) As %String
{
    If pLabelsUnread {
        Set tLab = ..UnreadableHash()
    } Else {
        Kill tL
        Set tK = $Order(pLabels(""))
        While tK '= "" {
            Set tL("k" _ ..Bytes($Extract(tK, 2, *))) = ..Leaf("")
            Set tK = $Order(pLabels(tK))
        }
        Set tLab = ..Interior(.tL)
    }
    Set tProp = ..ValuesHash(.pProps)
    Kill tTop
    Set tTop("kl") = tLab
    Set tTop("kp") = tProp
    If pUnreadable Set tTop("ku") = ..UnreadableHash()
    Return ..Interior(.tTop)
}

/// interior({key: leaf(value) | unreadable}) over pValues("k"_key) = "S"_value | "U".
ClassMethod ValuesHash(ByRef pValues) As %String
{
    Kill tV
    Set tK = $Order(pValues(""))
    While tK '= "" {
        Set tVal = pValues(tK)
        Set tV("k" _ ..Bytes($Extract(tK, 2, *))) = $Select($Extract(tVal) = "U": ..UnreadableHash(), 1: ..Leaf($Extract(tVal, 2, *)))
        Set tK = $Order(pValues(tK))
    }
    Return ..Interior(.tV)
}

ClassMethod RelHash(ByRef pQuals) As %String
{
    Kill tTop
    Set tTop("kq") = ..ValuesHash(.pQuals)
    Return ..Interior(.tTop)
}

/// The entity of a tuple, from the live statements it holds ("" when it holds none; an unreadable tuple is the caller's).
/// One statement is its RelHash; several are interior({"m": interior({u32be(i): hash_i})}) over their RelHash values
/// sorted as bytes (docs/ledger-state-root.md, "Statements that share a tuple"), equal ones kept.
ClassMethod RelEntity(pTuple As %List) As %String
{
    Set tRef = ..TupleRef("t", pTuple)
    Kill tH, tRaw
    Set tN = 0, tOne = "", tStmt = ""
    For {
        Set tStmt = $Order(@tRef@(tStmt))
        Quit:tStmt=""
        Kill tQuals
        Set tX = ""
        For {
            Set tX = $Order(^IVG.Ledger("sh", "s", tStmt, "q", tX), 1, tV)
            Quit:tX=""
            Set tQuals(tX) = tV
        }
        Set tHash = ..RelHash(.tQuals)
        Set tHk = "k" _ ..Hex(tHash)
        Set tH(tHk) = $Get(tH(tHk)) + 1
        Set tRaw(tHk) = tHash
        Set tN = tN + 1, tOne = tHash
    }
    If tN = 0 Return ""
    If tN = 1 Return tOne
    Kill tM
    Set tI = 0, tHk = ""
    For {
        Set tHk = $Order(tH(tHk))
        Quit:tHk=""
        For tJ = 1:1:tH(tHk) {
            Set tM("k" _ ..U32(tI)) = tRaw(tHk)
            Set tI = tI + 1
        }
    }
    Kill tTop
    Set tTop("km") = ..Interior(.tM)
    Return ..Interior(.tTop)
}

/// The length-prefixed text of the relationship key.
ClassMethod Enc(pText As %String) As %String
{
    Set tB = ..Bytes(pText)
    Return $Length(tB) _ ":" _ tB
}

ClassMethod RelKey(pS As %String, pP As %String, pO As %String, pGraph As %String) As %String
{
    Return ..Enc(pS) _ ..Enc(pP) _ ..Enc(pO) _ $Select(pGraph = "": "-", 1: "+" _ ..Enc(pGraph))
}

/// ---------------------------------------------------------------- the tree

/// Put (pEntity not "") or take out (pEntity "") an entity of kind pKind whose key is pKey, and mark its bucket.
ClassMethod PutEntity(pKind As %String, pKey As %String, pEntity As %String)
{
    Set tHex = ..Hex(..Sha(pKey))
    Set tPath = $Extract(tHex, 1, ..#LEVELS)
    If pEntity = "" {
        Kill ^IVG.Ledger("tr", pKind, "E", tPath, tHex)
    } Else {
        Set ^IVG.Ledger("tr", pKind, "E", tPath, tHex) = $ListBuild(pEntity, pKey)
    }
    Set ^||IVG.SRDirty(pKind, tPath) = ""
    Set ^||IVG.SRCost("entities") = $Get(^||IVG.SRCost("entities")) + 1
}

/// Re-hash every touched bucket once, bottom up, and the kind roots and the top. Returns the root as hex.
ClassMethod Flush() As %String
{
    For tKind = "n", "r" {
        If $Order(^||IVG.SRDirty(tKind, "")) = "" Continue
        // depth 4: the entities of a bucket
        Kill tLevel
        Set tPath = ""
        For {
            Set tPath = $Order(^||IVG.SRDirty(tKind, tPath))
            Quit:tPath=""
            Kill tChildren
            Set tHex = ""
            For {
                Set tHex = $Order(^IVG.Ledger("tr", tKind, "E", tPath, tHex), 1, tRow)
                Quit:tHex=""
                Set tChildren("k" _ $ListGet(tRow, 2)) = $ListGet(tRow, 1)
            }
            If $Order(tChildren("")) = "" {
                Kill ^IVG.Ledger("tr", tKind, tPath)
            } Else {
                Set ^IVG.Ledger("tr", tKind, tPath) = ..Interior(.tChildren)
            }
            Set tLevel($Extract(tPath, 1, ..#LEVELS - 1)) = ""
        }
        // depths 3 to 1: sixteen digits at most
        For tDepth = ..#LEVELS - 1:-1:1 {
            Kill tNext
            Set tPath = ""
            For {
                Set tPath = $Order(tLevel(tPath))
                Quit:tPath=""
                Kill tChildren
                For tI = 1:1:16 {
                    Set tD = $Extract(..#HEXDIGITS, tI)
                    If $Data(^IVG.Ledger("tr", tKind, tPath _ tD)) { Set tChildren("k" _ tD) = ^IVG.Ledger("tr", tKind, tPath _ tD) }
                }
                If $Order(tChildren("")) = "" {
                    Kill ^IVG.Ledger("tr", tKind, tPath)
                } Else {
                    Set ^IVG.Ledger("tr", tKind, tPath) = ..Interior(.tChildren)
                }
                If tDepth > 1 Set tNext($Extract(tPath, 1, tDepth - 1)) = ""
            }
            Kill tLevel
            Merge tLevel = tNext
        }
        // the kind root: the depth-1 buckets
        Kill tChildren
        For tI = 1:1:16 {
            Set tD = $Extract(..#HEXDIGITS, tI)
            If $Data(^IVG.Ledger("tr", tKind, tD)) { Set tChildren("k" _ tD) = ^IVG.Ledger("tr", tKind, tD) }
        }
        Set ^IVG.Ledger("tr", tKind, "R") = ..Interior(.tChildren)
        Kill ^||IVG.SRDirty(tKind)
    }
    Kill tTop
    Set tTop("kn") = $Get(^IVG.Ledger("tr", "n", "R"), ..EmptyInterior())
    Set tTop("kr") = $Get(^IVG.Ledger("tr", "r", "R"), ..EmptyInterior())
    Set tRoot = ..Interior(.tTop)
    Set ^IVG.Ledger("tr", "top") = tRoot
    Return ..Hex(tRoot)
}

/// ---------------------------------------------------------------- the replayed state (GraphState.apply)

ClassMethod GS(pGraph As %String) As %String
{
    Return $Select(pGraph = "": "d", 1: "g" _ pGraph)
}

/// A graph as the replay keys it: "" for the default graph, however it was spelled (replay._graph_key).
ClassMethod Graph(pGraph As %String) As %String
{
    If (pGraph = "") || (pGraph = $Char(0)) Return ""
    Return pGraph
}

/// A relationship's tuple from its canonical JSON, as $LB(s, p, o, graph) (replay._parse_tuple).
ClassMethod ParseTuple(pText As %String) As %List
{
    Set tS = "", tP = "", tO = "", tG = ""
    If pText '= "" {
        // a text that is not JSON raises, as it does in the Python replay: a revision is not recorded on a guess
        Set tObj = {}.%FromJSON(pText)
        If $IsObject(tObj) {
            Set tS = ..JsonText(tObj, "s"), tP = ..JsonText(tObj, "p"), tO = ..JsonText(tObj, "o")
            Set tG = ..Graph(..JsonText(tObj, "graph"))
        }
    }
    Return $ListBuild(tS, tP, tO, tG)
}

ClassMethod JsonText(pObj As %DynamicObject, pKey As %String) As %String
{
    If 'pObj.%IsDefined(pKey) Return ""
    If pObj.%GetTypeOf(pKey) = "null" Return ""
    Return "" _ pObj.%Get(pKey)
}

ClassMethod TupleKey(pTuple As %List) As %String
{
    Return ..RelKey($ListGet(pTuple, 1), $ListGet(pTuple, 2), $ListGet(pTuple, 3), $ListGet(pTuple, 4))
}

ClassMethod TouchNode(pId As %String)
{
    Set ^||IVG.SRTouch("n", "k" _ pId) = pId
}

ClassMethod TouchRel(pTuple As %List)
{
    Set ^||IVG.SRTouch("r", "k" _ ..TupleKey(pTuple)) = pTuple
}

/// Apply one record ($LB(op, entityKind, entityId, attr, priorEnc, newEnc, graph, flags)) to the replayed state and note
/// what it touched. A record that carries no graph content (a tombstone, a redaction's audit record) is skipped.
ClassMethod Apply(pRec As %List)
{
    Set tOp = $ListGet(pRec, 1)
    If tOp = "redacted" Return
    Set tKind = $ListGet(pRec, 2), tId = $ListGet(pRec, 3), tAttr = $ListGet(pRec, 4)
    If tKind = "revision" Return
    Set tPrior = $ListGet(pRec, 5), tNew = $ListGet(pRec, 6)
    Set tPriorV = $Select($Extract(tPrior) = "S": $Extract(tPrior, 2, *), 1: "")
    Set tNewV = $Select($Extract(tNew) = "S": $Extract(tNew, 2, *), 1: "")
    Set tGraph = ..Graph($ListGet(pRec, 7))
    If tKind = "node" {
        Do ..TouchNode(tId)
        Do ..ApplyNode(tOp, tId, tAttr, tNewV, tGraph)
        Return
    }
    // a relationship (every other entity kind goes through the same rules, as GraphState.apply has it)
    Set tStmt = "i" _ tId
    If $Data(^IVG.Ledger("sh", "s", tStmt)) {
        Do ..TouchRel(^IVG.Ledger("sh", "s", tStmt))
    } ElseIf $Extract(tId) = "{" {
        Do ..TouchRel(..ParseTuple(tId))
    } ElseIf (tOp = "mark_unreadable") && (tAttr = "") && (tPriorV '= "") {
        Do ..TouchRel(..ParseTuple(tPriorV))
    }
    If tOp = "create_rel" Do ..TouchRel(..ParseTuple(tNewV))
    Do ..ApplyRel(tOp, tId, tAttr, tPriorV, tNewV)
}

ClassMethod NodeRef(pGraph As %String, pId As %String) As %String
{
    Return $Name(^IVG.Ledger("sh", "n", ..GS(pGraph), "k" _ pId))
}

ClassMethod SetNode(pGraph As %String, pId As %String, pUnreadable As %Boolean, pImplicit As %Boolean = 0)
{
    Kill ^IVG.Ledger("sh", "n", ..GS(pGraph), "k" _ pId)
    Set ^IVG.Ledger("sh", "n", ..GS(pGraph), "k" _ pId) = $ListBuild(+pUnreadable, 0, +pImplicit)
    If pGraph '= "" Set ^IVG.Ledger("sh", "ni", "k" _ pId, ..GS(pGraph)) = ""
}

ClassMethod DropNode(pGraph As %String, pId As %String)
{
    Kill ^IVG.Ledger("sh", "n", ..GS(pGraph), "k" _ pId)
    If pGraph '= "" Kill ^IVG.Ledger("sh", "ni", "k" _ pId, ..GS(pGraph))
}

ClassMethod ApplyNode(pOp As %String, pId As %String, pAttr As %String, pNewV As %String, pGraph As %String)
{
    Set tGS = ..GS(pGraph), tK = "k" _ pId
    If pOp = "create_node" {
        // a node that could not be read and holds what was recorded since: creating it ends the flag and keeps that
        // (GraphState.apply; plan-unreadable-with-state.md, rule 3)
        If $Data(^IVG.Ledger("sh", "n", tGS, tK)) && $ListGet(^IVG.Ledger("sh", "n", tGS, tK), 1) {
            Set ^IVG.Ledger("sh", "n", tGS, tK) = $ListBuild(0, 0, 0)
            Return
        }
        Do ..SetNode(pGraph, pId, 0)
        Return
    }
    If pOp = "delete_node" {
        Do ..DropNode(pGraph, pId)
        Return
    }
    If pOp = "mark_unreadable" {
        If pAttr = "" {
            Do ..SetNode(pGraph, pId, 1)
            Return
        }
        If '$Data(^IVG.Ledger("sh", "n", tGS, tK)) Return
        Set tFlags = ^IVG.Ledger("sh", "n", tGS, tK)
        If $ListGet(tFlags, 1) Return
        If pAttr = "labels" {
            Kill ^IVG.Ledger("sh", "n", tGS, tK, "l")
            Set ^IVG.Ledger("sh", "n", tGS, tK) = $ListBuild(0, 1, $ListGet(tFlags, 3))
        } ElseIf $Extract(pAttr, 1, 5) = "prop:" {
            Set ^IVG.Ledger("sh", "n", tGS, tK, "p", "k" _ $Extract(pAttr, 6, *)) = "U"
        }
        Return
    }
    If '$Data(^IVG.Ledger("sh", "n", tGS, tK)) {
        // a ledger write to the default graph of a node only a named graph holds: orphan rows, an implicit node
        If (pGraph = "") && $Data(^IVG.Ledger("sh", "ni", tK)) {
            Do ..SetNode("", pId, 0, 1)
        } Else {
            Return
        }
    }
    // an unreadable node takes the write and stays unreadable (plan-unreadable-with-state.md, rule 2)
    Set tFlags = ^IVG.Ledger("sh", "n", tGS, tK)
    If pOp = "add_label" {
        If $ListGet(tFlags, 2) {
            Kill ^IVG.Ledger("sh", "n", tGS, tK, "l")
            Set tFlags = $ListBuild(0, 0, $ListGet(tFlags, 3))
            Set ^IVG.Ledger("sh", "n", tGS, tK) = tFlags
        }
        Set ^IVG.Ledger("sh", "n", tGS, tK, "l", "k" _ pAttr) = ""
    } ElseIf pOp = "remove_label" {
        If '$ListGet(tFlags, 2) Kill ^IVG.Ledger("sh", "n", tGS, tK, "l", "k" _ pAttr)
    } ElseIf pOp = "set_prop" {
        Set ^IVG.Ledger("sh", "n", tGS, tK, "p", "k" _ pAttr) = "S" _ pNewV
    } ElseIf pOp = "remove_prop" {
        Kill ^IVG.Ledger("sh", "n", tGS, tK, "p", "k" _ pAttr)
    }
    If $ListGet(tFlags, 3) && ($Order(^IVG.Ledger("sh", "n", tGS, tK, "l", "")) = "") && ($Order(^IVG.Ledger("sh", "n", tGS, tK, "p", "")) = "") {
        Kill ^IVG.Ledger("sh", "n", tGS, tK)
    }
}

/// The subscripts of a tuple in "t" and "u": "k"_s, "k"_p, "k"_o and the graph's.
ClassMethod TupleRef(pGlobalKind As %String, pTuple As %List) As %String
{
    Return $Name(^IVG.Ledger("sh", pGlobalKind, "k" _ $ListGet(pTuple, 1), "k" _ $ListGet(pTuple, 2), "k" _ $ListGet(pTuple, 3), ..GS($ListGet(pTuple, 4))))
}

/// Close a statement: take it out, and its place in its tuple's set (a tuple may hold several statements).
ClassMethod DropStmt(pStmt As %String)
{
    If '$Data(^IVG.Ledger("sh", "s", pStmt)) Return
    Set tTuple = ^IVG.Ledger("sh", "s", pStmt)
    Kill ^IVG.Ledger("sh", "s", pStmt)
    Set tRef = ..TupleRef("t", tTuple)
    Kill @tRef@(pStmt)
}

/// Take out every statement of a tuple (GraphState._drop_tuple).
ClassMethod DropTuple(pTuple As %List)
{
    Set tRef = ..TupleRef("t", pTuple)
    Set tStmt = ""
    For {
        Set tStmt = $Order(@tRef@(tStmt))
        Quit:tStmt=""
        Kill ^IVG.Ledger("sh", "s", tStmt)
    }
    Kill @tRef
}

ClassMethod ApplyRel(pOp As %String, pId As %String, pAttr As %String, pPriorV As %String, pNewV As %String)
{
    Set tStmt = "i" _ pId
    If pOp = "create_rel" {
        Set tTuple = ..ParseTuple(pNewV)
        // a statement is its id: an id used again replaces its statement and leaves its old tuple; statements that
        // share a tuple stay separate (GraphState.apply)
        Do ..DropStmt(tStmt)
        Set ^IVG.Ledger("sh", "s", tStmt) = tTuple
        Set tRef = ..TupleRef("t", tTuple)
        Set @tRef@(tStmt) = ""
        Set tRef = ..TupleRef("u", tTuple)
        Kill @tRef
        Return
    }
    If pOp = "delete_rel" {
        If $Extract(pId) = "{" {
            // by tuple: resolves an unreadable relationship to absent
            Set tRef = ..TupleRef("u", ..ParseTuple(pId))
            Kill @tRef
            Return
        }
        Do ..DropStmt(tStmt)
        Return
    }
    If pOp = "mark_unreadable" {
        Do ..MarkRel(tStmt, pId, pAttr, pPriorV)
        Return
    }
    If '$Data(^IVG.Ledger("sh", "s", tStmt)) Return
    If pOp = "set_qual" {
        Set ^IVG.Ledger("sh", "s", tStmt, "q", "k" _ pAttr) = "S" _ pNewV
    } ElseIf pOp = "remove_qual" {
        Kill ^IVG.Ledger("sh", "s", tStmt, "q", "k" _ pAttr)
    }
}

/// A relationship, or one qualifier, could not be read (GraphState._mark_rel). Nothing is known of any statement at the
/// tuple then: all of them go, and the tuple is unreadable until a statement is created there.
ClassMethod MarkRel(pStmt As %String, pId As %String, pAttr As %String, pPriorV As %String)
{
    If $Extract(pAttr, 1, 5) = "qual:" {
        If $Data(^IVG.Ledger("sh", "s", pStmt)) Set ^IVG.Ledger("sh", "s", pStmt, "q", "k" _ $Extract(pAttr, 6, *)) = "U"
        Return
    }
    If $Data(^IVG.Ledger("sh", "s", pStmt)) {
        Set tTuple = ^IVG.Ledger("sh", "s", pStmt)
        Do ..DropStmt(pStmt)
    } ElseIf $Extract(pId) = "{" {
        Set tTuple = ..ParseTuple(pId)
    } ElseIf pPriorV '= "" {
        Set tTuple = ..ParseTuple(pPriorV)
    } Else {
        Return
    }
    Do ..DropTuple(tTuple)
    Set tRef = ..TupleRef("u", tTuple)
    Set @tRef = ""
}

/// ---------------------------------------------------------------- hashing the touched entities

/// The merged node the export lists for an id (GraphState.blind_node): the default graph's node, then the named
/// graphs' in the order of their names' bytes, the default graph's property value winning. Fills pLabels, pProps and
/// pFlags ($LB(unreadable, labelsUnreadable)); returns 1 when some graph holds the id.
ClassMethod BlindNode(pId As %String, ByRef pLabels, ByRef pProps, ByRef pFlags) As %Boolean
{
    Kill pLabels, pProps
    Set tK = "k" _ pId
    Set tFound = 0, tU = 0, tLU = 0
    If $Data(^IVG.Ledger("sh", "n", "d", tK)) {
        Set tFound = 1
        Set tF = ^IVG.Ledger("sh", "n", "d", tK)
        Set tU = $ListGet(tF, 1), tLU = $ListGet(tF, 2)
        Do ..CopyNode("d", tK, .pLabels, .pProps)
    }
    If $Data(^IVG.Ledger("sh", "ni", tK)) {
        Kill tSorted
        Set tGS = ""
        For {
            Set tGS = $Order(^IVG.Ledger("sh", "ni", tK, tGS))
            Quit:tGS=""
            Set tSorted("k" _ ..Bytes($Extract(tGS, 2, *))) = tGS
        }
        Set tS = ""
        For {
            Set tS = $Order(tSorted(tS), 1, tGS)
            Quit:tS=""
            If '$Data(^IVG.Ledger("sh", "n", tGS, tK)) Continue
            Set tFound = 1
            If tU Continue
            Set tF = ^IVG.Ledger("sh", "n", tGS, tK)
            If $ListGet(tF, 1) {
                Set tU = 1, tLU = 0
                Kill pLabels, pProps
                Continue
            }
            If $ListGet(tF, 2) Set tLU = 1
            Kill tL, tP
            Do ..CopyNode(tGS, tK, .tL, .tP)
            Set tX = ""
            For {
                Set tX = $Order(tL(tX))
                Quit:tX=""
                Set pLabels(tX) = ""
            }
            Set tX = ""
            For {
                Set tX = $Order(tP(tX), 1, tV)
                Quit:tX=""
                If '$Data(pProps(tX)) Set pProps(tX) = tV
            }
        }
    }
    Set pFlags = $ListBuild(tU, tLU)
    Return tFound
}

ClassMethod CopyNode(pGS As %String, pK As %String, ByRef pLabels, ByRef pProps)
{
    Set tX = ""
    For {
        Set tX = $Order(^IVG.Ledger("sh", "n", pGS, pK, "l", tX))
        Quit:tX=""
        Set pLabels(tX) = ""
    }
    Set tX = ""
    For {
        Set tX = $Order(^IVG.Ledger("sh", "n", pGS, pK, "p", tX), 1, tV)
        Quit:tX=""
        Set pProps(tX) = tV
    }
}

/// Hash every entity the records touched, once, into the tree (StateRootTracker._refresh).
ClassMethod Refresh()
{
    Set tK = ""
    For {
        Set tK = $Order(^||IVG.SRTouch("n", tK), 1, tId)
        Quit:tK=""
        Kill tLabels, tProps
        Set tFound = ..BlindNode(tId, .tLabels, .tProps, .tFlags)
        Set tKey = ..Bytes(tId)
        If 'tFound {
            Do ..PutEntity("n", tKey, "")
        } ElseIf $ListGet(tFlags, 1) && ($Order(tLabels("")) = "") && ($Order(tProps("")) = "") {
            Do ..PutEntity("n", tKey, ..UnreadableHash())
        } Else {
            Do ..PutEntity("n", tKey, ..NodeHash($ListGet(tFlags, 2), .tLabels, .tProps, $ListGet(tFlags, 1)))
        }
    }
    Set tK = ""
    For {
        Set tK = $Order(^||IVG.SRTouch("r", tK), 1, tTuple)
        Quit:tK=""
        Set tKey = $Extract(tK, 2, *)
        Set tEntity = ..RelEntity(tTuple)
        Set tRef = ..TupleRef("u", tTuple)
        If tEntity '= "" {
            Do ..PutEntity("r", tKey, tEntity)
        } ElseIf $Data(@tRef) {
            Do ..PutEntity("r", tKey, ..UnreadableHash())
        } Else {
            Do ..PutEntity("r", tKey, "")
        }
    }
    Kill ^||IVG.SRTouch
}

/// ---------------------------------------------------------------- the entry points

ClassMethod Begin()
{
    Kill ^||IVG.SRTouch, ^||IVG.SRDirty, ^||IVG.SRCost
    Set ^||IVG.SRCost("ops") = 0, ^||IVG.SRCost("bytes") = 0, ^||IVG.SRCost("entities") = 0
}

/// Fold the records of revision pSeq into the replayed state and the tree, and answer the root as hex. The records are
/// read from ^IVG.Ledger("rec", pSeq). "" and nothing changed when the state does not reflect the revision before
/// pSeq: a revision records the right root or none (never a root of a state that was not the one before it).
ClassMethod Advance(pSeq As %Integer) As %String
{
    If $Get(^IVG.Ledger("sr", "at"), -1) '= (pSeq - 1) Return ""
    Do ..Begin()
    Do ..ApplyRevision(pSeq)
    Do ..Refresh()
    Set tRoot = ..Flush()
    Set ^IVG.Ledger("sr", "at") = pSeq
    Return tRoot
}

ClassMethod ApplyRevision(pSeq As %Integer)
{
    Set tOrd = ""
    For {
        Set tOrd = $Order(^IVG.Ledger("rec", pSeq, tOrd), 1, tRec)
        Quit:tOrd=""
        Do ..Apply(tRec)
    }
}

ClassMethod Reset()
{
    Kill ^IVG.Ledger("sh"), ^IVG.Ledger("tr"), ^IVG.Ledger("sr")
    Set ^IVG.Ledger("sr", "at") = 0
}

/// Forget the replayed state and the tree and rebuild them from the records of revisions 1 to pThrough, revision by
/// revision. pRoots(seq) is the root after each; pDiffer(seq) = 1 for each revision whose recorded root (the chain's)
/// is not the replay's. Answers the root after pThrough (the root of the empty graph for 0).
ClassMethod Rebuild(pThrough As %Integer, ByRef pRoots, ByRef pDiffer) As %String
{
    Kill pRoots, pDiffer
    Do ..Reset()
    Set tRoot = ..Root()
    For tSeq = 1:1:pThrough {
        Do ..Begin()
        Do ..ApplyRevision(tSeq)
        Do ..Refresh()
        Set tRoot = ..Flush()
        Set pRoots(tSeq) = tRoot
        Set tRecorded = $ListGet($Get(^IVG.Ledger("chain", tSeq), ""), 3)
        If (tRecorded '= "") && (tRecorded '= tRoot) Set pDiffer(tSeq) = 1
    }
    Set ^IVG.Ledger("sr", "at") = pThrough
    Return tRoot
}

/// The root of the tree as it is, as hex (the empty graph's when nothing was ever put in).
ClassMethod Root() As %String
{
    Kill tTop
    Set tTop("kn") = $Get(^IVG.Ledger("tr", "n", "R"), ..EmptyInterior())
    Set tTop("kr") = $Get(^IVG.Ledger("tr", "r", "R"), ..EmptyInterior())
    Return ..Hex(..Interior(.tTop))
}

/// Build the state and the tree for revisions 1 to pThrough (a seal, and a test). Answers the root as hex.
ClassMethod Build(pThrough As %Integer) As %String
{
    Return ..Rebuild(pThrough)
}

/// 1 when the replayed state and the tree reflect revision pSeq.
ClassMethod ValidAt(pSeq As %Integer) As %Boolean
{
    Return ($Get(^IVG.Ledger("sr", "at"), -1) = pSeq)
}

/// {"roots":{"<seq>":hex,...},"root":hex,"differ":[seq,...],"cost":{...}}: a rebuild for revisions 1 to pThrough. For
/// the tests; a seal and a redaction use Rebuild directly.
ClassMethod RootsJson(pThrough As %Integer) As %String
{
    Set tRoot = ..Rebuild(pThrough, .tRoots, .tDiffer)
    Set tObj = {}
    Set tR = {}
    Set tSeq = ""
    For {
        Set tSeq = $Order(tRoots(tSeq), 1, tHex)
        Quit:tSeq=""
        Do tR.%Set(tSeq, tHex)
    }
    Do tObj.%Set("roots", tR)
    Do tObj.%Set("root", tRoot)
    Set tD = [], tSeq = ""
    For {
        Set tSeq = $Order(tDiffer(tSeq))
        Quit:tSeq=""
        Do tD.%Push(+tSeq, "number")
    }
    Do tObj.%Set("differ", tD)
    Return tObj.%ToJSON()
}

/// {"at":n|null,"root":hex|null}
ClassMethod Current() As %String
{
    Set tObj = {}
    Set tAt = $Get(^IVG.Ledger("sr", "at"), "")
    If tAt = "" {
        Do tObj.%Set("at", "", "null")
        Do tObj.%Set("root", "", "null")
    } Else {
        Do tObj.%Set("at", +tAt, "number")
        Do tObj.%Set("root", ..Root())
    }
    Return tObj.%ToJSON()
}

/// What the last Advance, Rebuild or Flush in this process cost: hash operations, bytes absorbed, entities hashed.
ClassMethod LastCost() As %String
{
    Set tObj = {}
    Do tObj.%Set("ops", +$Get(^||IVG.SRCost("ops")), "number")
    Do tObj.%Set("bytes", +$Get(^||IVG.SRCost("bytes")), "number")
    Do tObj.%Set("entities", +$Get(^||IVG.SRCost("entities")), "number")
    Return tObj.%ToJSON()
}

}
