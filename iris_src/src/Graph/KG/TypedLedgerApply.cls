/// Spec 266: the typed apply of a changeset (contracts/ledger-format.md), for Graph.KG.TypedLedger.
///
/// A subclass of Graph.KG.LedgerApply, whose bodies stay 4.8.0's (FR-026): the inherited ApplyAll dispatches each op
/// to this class's methods, so the ops that carry a value (set_prop, remove_prop, create_node and upsert_node props,
/// create_rel and upsert_rel quals, set_qual, replace_quals, remove_qual) are typed here and every other op runs
/// LedgerApply's own. An op that carries a value and no kind (`type`, or `types` for a map of them) is an older
/// client's: LedgerApply applies it, unmarked, and records it untyped (version 1).
///
/// A typed op sends each value as the canonical text of its kind. The store holds it as a 4.9.0 writer does
/// (data-model.md): a node integer an IRIS integer, a node float a $DOUBLE, a relationship leaf native JSON, with the
/// marker a string needs where 4.8.0 would read its bytes as another kind (Graph.KG.TypedStore). Its record carries
/// pt=<prior kind>, nt=<new kind>, rv=2 after its other flags, and its texts are the canonical texts of their kinds,
/// the prior read from the store with its marker. A set is a no-op only when kind and value are equal, numbers by
/// value (FR-021).
///
/// Pure ObjectScript (AGENTS.md hard rule 2).
Class Graph.KG.TypedLedgerApply Extends Graph.KG.LedgerApply
{

/// The kinds a value may have, as the wire and the flags name them.
Parameter KINDS = ",null,boolean,integer,float,string,list,map,";

/// pFlags with the type flags of a record whose prior value has kind pPrior and new value pNew appended
/// (iris_vector_graph.ledger.record_types.type_flags).
ClassMethod TypeFlags(pFlags As %String, pPrior As %String, pNew As %String) As %String [ CodeMode = expression ]
{
pFlags _ $Select(pFlags = "": "", 1: ",") _ "pt=" _ pPrior _ ",nt=" _ pNew _ ",rv=2"
}

/// "" when pText is a value of kind pKind as the wire spells it, else the reason it is not.
ClassMethod CheckValue(pKind As %String, pText As %String) As %String
{
    If (pKind = "") || (..#KINDS '[ ("," _ pKind _ ",")) Return "unknown value type '" _ pKind _ "'"
    If pKind = "integer" {
        If '$Match(pText, "-?[0-9]+") Return "value '" _ pText _ "' is not an integer"
    } ElseIf pKind = "float" {
        If (",nan,inf,-inf," '[ ("," _ pText _ ",")) && '$IsValidDouble(pText) Return "value '" _ pText _ "' is not a float"
    } ElseIf pKind = "boolean" {
        If (pText '= "true") && (pText '= "false") Return "value '" _ pText _ "' is not a boolean"
    } ElseIf (pKind = "list") || (pKind = "map") {
        If ..ListMapKind(pText) '= pKind Return "value is not a JSON " _ pKind
    }
    Return ""
}

/// "list" or "map" when pText is JSON text of one, else "" (iris_vector_graph.typed_kinds._json_list_map).
ClassMethod ListMapKind(pText As %String) As %String
{
    Set tA = $Extract(pText), tZ = $Extract(pText, *)
    If '(((tA = "[") && (tZ = "]")) || ((tA = "{") && (tZ = "}"))) Return ""
    Try {
        Set tObj = ##class(%Library.DynamicAbstractObject).%FromJSON(pText)
    } Catch {
        Set tObj = ""
    }
    If '$IsObject(tObj) Return ""
    Return $Select(tObj.%IsA("%Library.DynamicArray"): "list", 1: "map")
}

/// The canonical text of JSON text pJson: compact, keys sorted by code point at every level, every number as it is
/// spelled (iris_vector_graph.ledger.changeset.canonical_dumps of the value it holds).
ClassMethod Canon(pJson As %String) As %String
{
    Quit ..CanonOf(##class(%Library.DynamicAbstractObject).%FromJSON(pJson))
}

ClassMethod CanonOf(pObj) As %String [ Private ]
{
    Set tOut = "", tSep = ""
    If pObj.%IsA("%Library.DynamicArray") {
        For tI = 0:1:(pObj.%Size() - 1) {
            Set tOut = tOut _ tSep _ ..CanonLeaf(pObj, tI), tSep = ","
        }
        Return "[" _ tOut _ "]"
    }
    // a prefix keeps every key a string subscript, so the keys come back in code point order (a key that is a
    // canonical number would sort before the others, by value)
    Set tIt = pObj.%GetIterator()
    While tIt.%GetNext(.tK) {
        Set tKeys("~" _ tK) = ""
    }
    Set tSk = ""
    For {
        Set tSk = $Order(tKeys(tSk))
        Quit:tSk=""
        Set tK = $Extract(tSk, 2, *)
        Set tOut = tOut _ tSep _ ..JsonString(tK) _ ":" _ ..CanonLeaf(pObj, tK), tSep = ","
    }
    Return "{" _ tOut _ "}"
}

ClassMethod CanonLeaf(pObj, pKey) As %String [ Private ]
{
    Set tT = pObj.%GetTypeOf(pKey)
    If (tT = "object") || (tT = "array") Return ..CanonOf(pObj.%Get(pKey))
    Return pObj.%Get(pKey, , "json")
}

/// pText as a JSON string.
ClassMethod JsonString(pText As %String) As %String
{
    Set tA = ##class(%Library.DynamicArray).%New()
    Do tA.%Push(pText, "string")
    Quit $Extract(tA.%ToJSON(), 2, *-1)
}

/// The canonical text of a float (Python's repr): the shortest digits that read back as the same $DOUBLE, in
/// positional notation for exponents -4 to 15 and as d.ddde+XX outside them; nan, inf and -inf.
ClassMethod FloatText(pValue As %RawString) As %String
{
    Set tU = $ZConvert("" _ pValue, "U")
    If (tU = "NAN") || (tU = "-NAN") Return "nan"
    If (tU = "INF") || (tU = "+INF") || (tU = "INFINITY") Return "inf"
    If (tU = "-INF") || (tU = "-INFINITY") Return "-inf"
    Set tD = $Double(pValue)
    Set tS = $ZConvert("" _ tD, "U")
    Set tNeg = ($Extract(tS) = "-")
    If tNeg Set tS = $Extract(tS, 2, *)
    // IRIS writes a negative zero as 0; its $ListBuild keeps the sign byte
    If tD = 0 Return $Select($ListBuild(tD) '= $ListBuild($Double(0)): "-0.0", 1: "0.0")
    // the digits and the exponent of the first one, from IRIS's spelling (positional or with E)
    Set tMant = $Piece(tS, "E", 1), tExp = +$Piece(tS, "E", 2)
    Set tIp = $Piece(tMant, ".", 1), tFp = $Piece(tMant, ".", 2)
    Set tAll = tIp _ tFp
    Set tZ = $Length(tAll) - $Length($ZStrip(tAll, "<", "0"))
    Set tDigits = $ZStrip($ZStrip(tAll, "<", "0"), ">", "0")
    Set tX = $Length(tIp) - tZ - 1 + tExp
    Set tAbs = $Double(tS)
    // the shortest rounding of the digits that reads back as the value
    Set tBest = tDigits, tBestX = tX
    For tN = 1:1:17 {
        Quit:tN>=$Length(tDigits)
        Set tR = +$Extract(tDigits, 1, tN), tRx = tX
        If $Extract(tDigits, tN + 1) >= 5 Set tR = tR + 1
        If $Length(tR) > tN Set tR = $Extract(tR, 1, tN), tRx = tRx + 1
        // a rounding up past the largest double is no candidate (<MAXNUMBER>)
        Set tHit = 0
        Try {
            Set tHit = ($Double("." _ tR _ "E" _ (tRx + 1)) = tAbs)
        } Catch {
            Set tHit = 0
        }
        If tHit {
            Set tBest = $ZStrip(tR, ">", "0"), tBestX = tRx
            Quit
        }
    }
    Set tSign = $Select(tNeg: "-", 1: "")
    If (tBestX < -4) || (tBestX >= 16) {
        Set tE = $Select(tBestX < 0: "-", 1: "+") _ $Select($Length($Translate(tBestX, "-")) < 2: "0", 1: "") _ $Translate(tBestX, "-")
        Return tSign _ $Extract(tBest) _ $Select($Length(tBest) > 1: "." _ $Extract(tBest, 2, *), 1: "") _ "e" _ tE
    }
    If tBestX < 0 Return tSign _ "0." _ $Translate($Justify("", -tBestX - 1), " ", "0") _ tBest
    If $Length(tBest) <= (tBestX + 1) Return tSign _ tBest _ $Translate($Justify("", tBestX + 1 - $Length(tBest)), " ", "0") _ ".0"
    Return tSign _ $Extract(tBest, 1, tBestX + 1) _ "." _ $Extract(tBest, tBestX + 2, *)
}

/// Whether texts pA and pB of kind pKind name the same value: numbers by value, a list or a map by its canonical
/// text, anything else by its text.
ClassMethod Same(pKind As %String, pA As %String, pB As %String) As %Boolean
{
    If pKind = "integer" Return (+pA = +pB)
    If pKind = "float" Return (..FloatText(..Double(pA)) = ..FloatText(..Double(pB)))
    If (pKind = "list") || (pKind = "map") Return (..Canon(pA) = ..Canon(pB))
    Return (pA = pB)
}

/// The $DOUBLE of float text pText (nan, inf and -inf included).
ClassMethod Double(pText As %String) As %Double [ CodeMode = expression ]
{
$Case(pText, "nan": $Double("NAN"), "inf": $Double("INF"), "-inf": $Double("-INF"), : $Double(pText))
}

/// ---------------------------------------------------------------- node values (rdf_props.val)

/// What rdf_props.val holds for a value of kind pKind with text pText the ledger applies (typed_kinds.node_stored,
/// except a float): "" for null. A float is its FloatText with marker F (data-model.md), the bytes 4.8.0's ledger
/// writes, so 4.8.0's verify reads it as its record's text.
ClassMethod NodeStored(pKind As %String, pText As %String) As %RawString
{
    If pKind = "null" Return ""
    If pKind = "integer" Return (+pText)
    If pKind = "float" Return ..FloatText(pText)
    If pKind = "string" Return $Select(pText = "": $Char(0), 1: pText)
    Return pText
}

/// The marker letter of a node value the ledger applies (typed_kinds.node_marker, and "F" for a float, which
/// NodeStored stores as text): "S" for a string whose stored bytes 4.8.0 reads as another kind or value, else "".
ClassMethod NodeMarker(pKind As %String, pText As %String) As %String
{
    If pKind = "float" Return "F"
    If pKind '= "string" Return ""
    If (pText = "true") || (pText = "false") || (pText = $Char(0)) || ($Extract(pText) = $Char(1)) Return "S"
    If ..ListMapKind(pText) '= "" Return "S"
    Return ""
}

/// The kind and canonical text of stored node value pV with marker pMark (data-model.md; iris_vector_graph
/// typed_kinds.node_reading_480 for a value with no marker).
ClassMethod NodeValue(pV As %RawString, pMark As %String, Output pKind As %String, Output pText As %String)
{
    Set tT = $Select($ListBuild(pV) = $ListBuild(pV _ ""): 1, 1: $ASCII($ListBuild(pV), 2))
    If (tT = 8) || (tT = 9) {
        Set pKind = "float", pText = ..FloatText(pV)
        Quit
    }
    If (tT > 3) && (tT < 8) {
        // an IRIS integer, or a decimal number another writer bound (a float by value)
        If ("" _ pV) [ "." {
            Set pKind = "float", pText = ..FloatText($Double(pV))
        } Else {
            Set pKind = "integer", pText = "" _ pV
        }
        Quit
    }
    If pMark = "S" {
        Set pKind = "string", pText = pV
        Quit
    }
    If pMark = "F" {
        Set pKind = "float", pText = ..FloatText(pV)
        Quit
    }
    If (pV = "") || (pV = $Char(0)) {
        Set pKind = "string", pText = ""
        Quit
    }
    If (pV = "true") || (pV = "false") {
        Set pKind = "boolean", pText = pV
        Quit
    }
    Set tLm = ..ListMapKind(pV)
    If tLm '= "" {
        Set pKind = tLm, pText = ..Canon(pV)
        Quit
    }
    Set pKind = "string", pText = pV
}

/// NodeValue of property pKey of node pId (default graph) as JSON {"kind", "text"}; {} when there is no row. For the
/// tests over the Native API, which cannot read Output arguments.
ClassMethod NodeValueJson(pSchema As %String, pId As %String, pKey As %String) As %String
{
    Set tRS = ..Run("SELECT val FROM " _ pSchema _ ".rdf_props WHERE s = ? AND ""key"" = ? AND " _ ..#DEFAULTGRAPH, pId, pKey)
    If (tRS.%SQLCODE < 0) || 'tRS.%Next() Return "{}"
    Do ..NodeValue(tRS.%GetData(1), ##class(Graph.KG.TypedStore).GetProp("", pId, pKey), .tKind, .tText)
    Return {"kind": (tKind), "text": (tText)}.%ToJSON()
}

/// set_prop with text pText of kind pKind (LedgerApply.SetProp's typed twin). A null removes the value when there is
/// one and is a no-op otherwise.
ClassMethod SetPropT(pSchema As %String, pId As %String, pKey As %String, pText As %String, pKind As %String, ByRef pRecords) As %String
{
    If pKey = "" Return "property key is required"
    If ..IsReserved(pKey) Return "reserved_property: '" _ pKey _ "'"
    Set tReason = ..CheckValue(pKind, pText)
    If tReason '= "" Return "property " _ pKey _ ": " _ tReason
    Set tRS = ..Run("SELECT %ID, val FROM " _ pSchema _ ".rdf_props WHERE s = ? AND ""key"" = ? AND " _ ..#DEFAULTGRAPH, pId, pKey)
    If tRS.%SQLCODE < 0 Return "property lookup failed: " _ tRS.%Message
    If tRS.%Next() {
        Set tRowId = tRS.%GetData(1), tCur = tRS.%GetData(2)
        Do ..NodeValue(tCur, ##class(Graph.KG.TypedStore).GetProp("", pId, pKey), .tCurKind, .tCurText)
        If (tCurKind = pKind) && ..Same(pKind, tCurText, pText) Return ""
        If pKind = "null" {
            // the AFTER DELETE trigger takes the marker
            Set tRS2 = ..Run("DELETE FROM " _ pSchema _ ".rdf_props WHERE %ID = ?", tRowId)
            If tRS2.%SQLCODE < 0 Return "delete property failed: " _ tRS2.%Message
            // recorded as the removal it is: 4.8.0's replay and state root take a set_prop for a value
            Do ..Rec(.pRecords, "remove_prop", "node", pId, pKey, ..Enc(tCurText), ..EncNull(), "", ..TypeFlags("", tCurKind, "null"))
            Return ""
        }
        // Prop_SetT: the same text as another type is written into the row (PropWrite.SetVal), and the marker is
        // staged for the AFTER UPDATE trigger, which kills the old one
        Set tRS2 = ..Run("UPDATE " _ pSchema _ ".rdf_props SET val = " _ pSchema _ ".Prop_SetT(%ID, val, ?, ?) WHERE %ID = ?", ..NodeStored(pKind, pText), ..NodeMarker(pKind, pText), tRowId)
        If tRS2.%SQLCODE < 0 Return "update property failed: " _ tRS2.%Message
        Do ##class(Graph.KG.TypedStore).Flush()
        Do ..Rec(.pRecords, "set_prop", "node", pId, pKey, ..Enc(tCurText), ..Enc(pText), "", ..TypeFlags("", tCurKind, pKind))
        Return ""
    }
    If pKind = "null" Return ""
    Set tRS2 = ..Run("INSERT INTO " _ pSchema _ ".rdf_props (s, ""key"", val, graph_id) VALUES (?, ?, ?, '')", pId, pKey, ..NodeStored(pKind, pText))
    If tRS2.%SQLCODE < 0 Return "insert property failed: " _ tRS2.%Message
    Set tMark = ..NodeMarker(pKind, pText)
    If tMark '= "" Do ##class(Graph.KG.TypedStore).SetProp("", pId, pKey, tMark)
    // spec 265: a value set on a property that could not be read resolves it; the record says so
    Set tWasUnread = ..NodeUnread(pId, "p:" _ pKey)
    Do ..Rec(.pRecords, "set_prop", "node", pId, pKey, ..EncNull(), ..Enc(pText), "", ..TypeFlags($Select(tWasUnread: "prior_unreadable", 1: ""), "null", pKind))
    If tWasUnread Do ..KillNodeUnread(pId, "p:" _ pKey)
    Return ""
}

ClassMethod OpSetProp(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords) As %String
{
    If 'pOp.%IsDefined("type") Return ##super(pOp, .pCtx, .pRecords)
    Set tId = ##class(Graph.KG.Ledger).MetaGet(pOp, "id", "")
    If $Data(pCtx("deletedNode", tId)) Return "node '" _ tId _ "' was deleted earlier in this changeset"
    Set tKey = ##class(Graph.KG.Ledger).MetaGet(pOp, "key", "")
    If ..IsReserved(tKey) Return "reserved_property: '" _ tKey _ "'"
    Set tMissing = ..NodeForWrite(pCtx("schema"), tId)
    If tMissing '= "" Return tMissing
    Return ..SetPropT(pCtx("schema"), tId, tKey, "" _ ##class(Graph.KG.Ledger).MetaGet(pOp, "value", ""), "" _ pOp.%Get("type"), .pRecords)
}

/// remove_prop: LedgerApply.OpRemoveProp, its record typed (the prior's kind, nt=null).
ClassMethod OpRemoveProp(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords) As %String
{
    Set tSchema = pCtx("schema")
    Set tId = ##class(Graph.KG.Ledger).MetaGet(pOp, "id", ""), tKey = ##class(Graph.KG.Ledger).MetaGet(pOp, "key", "")
    If $Data(pCtx("deletedNode", tId)) Return "node '" _ tId _ "' was deleted earlier in this changeset"
    If ..IsReserved(tKey) Return "reserved_property: '" _ tKey _ "'"
    Set tMissing = ..MissingNode(tSchema, tId)
    If tMissing '= "" Return tMissing
    Set tRS = ..Run("SELECT %ID, val FROM " _ tSchema _ ".rdf_props WHERE s = ? AND ""key"" = ? AND " _ ..#DEFAULTGRAPH, tId, tKey)
    If tRS.%SQLCODE < 0 Return "property lookup failed: " _ tRS.%Message
    If 'tRS.%Next() {
        If ..NodeUnread(tId, "p:" _ tKey) {
            Do ..Rec(.pRecords, "remove_prop", "node", tId, tKey, ..EncNull(), ..EncNull(), "", ..TypeFlags("prior_unreadable", "null", "null"))
            Do ..KillNodeUnread(tId, "p:" _ tKey)
            Return ""
        }
        Return "property_not_present: '" _ tKey _ "' on '" _ tId _ "'"
    }
    Set tRowId = tRS.%GetData(1)
    Do ..NodeValue(tRS.%GetData(2), ##class(Graph.KG.TypedStore).GetProp("", tId, tKey), .tKind, .tText)
    Set tRS = ..Run("DELETE FROM " _ tSchema _ ".rdf_props WHERE %ID = ?", tRowId)
    If tRS.%SQLCODE < 0 Return "delete property failed: " _ tRS.%Message
    Do ..Rec(.pRecords, "remove_prop", "node", tId, tKey, ..Enc(tText), ..EncNull(), "", ..TypeFlags("", tKind, "null"))
    Return ""
}

/// create_node / upsert_node: LedgerApply.OpCreateNode for the node and its labels, then each property typed.
ClassMethod OpCreateNode(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords, pUpsert As %Boolean) As %String
{
    Set tTypes = pOp.%Get("types"), tProps = pOp.%Get("props")
    If '$IsObject(tTypes) || '$IsObject(tProps) Return ##super(pOp, .pCtx, .pRecords, pUpsert)
    // reserved names and kinds first, so nothing is applied
    Set tIter = tProps.%GetIterator()
    While tIter.%GetNext(.tK, .tV) {
        If ..IsReserved(tK) Return "reserved_property: '" _ tK _ "'"
        If 'tTypes.%IsDefined(tK) Return "property " _ tK _ " has no type"
        Set tReason = ..CheckValue("" _ tTypes.%Get(tK), "" _ tV)
        If tReason '= "" Return "property " _ tK _ ": " _ tReason
    }
    Set tBare = ##class(%Library.DynamicObject).%FromJSON(pOp.%ToJSON())
    Do tBare.%Remove("props"), tBare.%Remove("types")
    Set tReason = ##super(tBare, .pCtx, .pRecords, pUpsert)
    If tReason '= "" Return tReason
    Set tSchema = pCtx("schema"), tId = ##class(Graph.KG.Ledger).MetaGet(pOp, "id", "")
    Set tIter = tProps.%GetIterator()
    While tIter.%GetNext(.tK, .tV) {
        Set tReason = ..SetPropT(tSchema, tId, tK, "" _ tV, "" _ tTypes.%Get(tK), .pRecords)
        If tReason '= "" Return tReason
    }
    Return ""
}

/// ---------------------------------------------------------------- relationship leaves (rdf_edges.qualifiers)

/// The JSON a relationship leaf of kind pKind with text pText is stored as (typed_kinds.rel_stored).
ClassMethod LeafJson(pKind As %String, pText As %String) As %String
{
    If pKind = "float" Return $Case(pText, "nan": """NAN""", "inf": """INF""", "-inf": """-INF""", : pText)
    If (pKind = "integer") || (pKind = "boolean") || (pKind = "list") || (pKind = "map") Return pText
    Return ..JsonString(pText)
}

/// The marker letter of a relationship leaf (typed_kinds.rel_marker): "F" for a float NaN or infinity, "S" for a
/// string 4.8.0 reads as another kind or a number, else "".
ClassMethod LeafMarker(pKind As %String, pText As %String) As %String
{
    If pKind = "float" Return $Select(",nan,inf,-inf," [ ("," _ pText _ ","): "F", 1: "")
    If pKind '= "string" Return ""
    If ..NodeMarker(pKind, pText) '= "" Return "S"
    If $Match(pText, "-?(0|[1-9][0-9]*)(\.[0-9]+)?") Return "S"
    Return ""
}

/// The kind and canonical text of relationship leaf JSON pJson with marker letter pMark (data-model.md;
/// typed_kinds.rel_reading_480 for a leaf with no marker). pKind is "null" for a JSON null.
ClassMethod LeafValue(pJson As %String, pMark As %String, Output pKind As %String, Output pText As %String)
{
    Set tA = ##class(%Library.DynamicArray).%FromJSON("[" _ pJson _ "]")
    Set tT = tA.%GetTypeOf(0), tV = tA.%Get(0)
    If tT = "null" {
        Set pKind = "null", pText = ""
        Quit
    }
    If tT = "boolean" {
        Set pKind = "boolean", pText = $Select(tV: "true", 1: "false")
        Quit
    }
    If (tT = "object") || (tT = "array") {
        Set pKind = $Select(tT = "object": "map", 1: "list"), pText = ..Canon(pJson)
        Quit
    }
    If tT = "number" {
        If (pJson [ ".") || (pJson [ "e") || (pJson [ "E") {
            Set pKind = "float", pText = ..FloatText($Double(pJson))
        } Else {
            Set pKind = "integer", pText = pJson
        }
        Quit
    }
    If pMark = "S" {
        Set pKind = "string", pText = tV
        Quit
    }
    If (pMark = "F") && ((tV = "NAN") || (tV = "INF") || (tV = "-INF")) {
        Set pKind = "float", pText = $ZConvert(tV, "L")
        Quit
    }
    If $Match(tV, "-?(0|[1-9][0-9]*)(\.[0-9]+)?") {
        If tV [ "." {
            Set pKind = "float", pText = ..FloatText($Double(tV))
        } Else {
            Set pKind = "integer", pText = tV
        }
        Quit
    }
    If (tV = "true") || (tV = "false") {
        Set pKind = "boolean", pText = tV
        Quit
    }
    If tV = $Char(0) {
        Set pKind = "string", pText = ""
        Quit
    }
    Set tLm = ..ListMapKind(tV)
    If tLm '= "" {
        Set pKind = tLm, pText = ..Canon(tV)
        Quit
    }
    Set pKind = "string", pText = tV
}

/// LeafValue as JSON {"kind", "text"}, for the tests over the Native API.
ClassMethod LeafValueJson(pJson As %String, pMark As %String = "") As %String
{
    Do ..LeafValue(pJson, pMark, .tKind, .tText)
    Return {"kind": (tKind), "text": (tText)}.%ToJSON()
}

/// The leaves of relationship row pEdgeId as stored: pL(key) = leaf JSON (a JSON null is no leaf), pM(key) = the
/// row marker's letter for it, pEkey the row's ekey.
ClassMethod RelLeaves(pSchema As %String, pEdgeId As %String, pS, pP, pO, pG, Output pL, Output pM, Output pEkey) As %String
{
    Kill pL, pM
    Set pEkey = ""
    Set tRS = ..Run("SELECT qualifiers, ekey FROM " _ pSchema _ ".rdf_edges WHERE %ID = ?", pEdgeId)
    If tRS.%SQLCODE < 0 Return "qualifier lookup failed: " _ tRS.%Message
    If 'tRS.%Next() Return "relationship row " _ pEdgeId _ " not found"
    Set pEkey = tRS.%GetData(2)
    Do ..RawLeaves(tRS.%GetData(1), ##class(Graph.KG.TypedStore).GetQual(pG, pS, pP, pO, pEkey), .pL, .pM)
    Return ""
}

/// The leaves of qualifiers text pRaw with the row marker pMarks (Graph.KG.TypedStore.GetQual's list): pL(key) = leaf
/// JSON (a JSON null is no leaf), pM(key) = its marker letter. Throws when pRaw is not JSON.
ClassMethod RawLeaves(pRaw As %String, pMarks As %RawString, Output pL, Output pM)
{
    Kill pL, pM
    If (pRaw '= "") && (pRaw '= $Char(0)) {
        Set tObj = ##class(%Library.DynamicObject).%FromJSON(pRaw)
        Set tIt = tObj.%GetIterator()
        While tIt.%GetNext(.tK, .tV, .tT) {
            Continue:tT="null"
            Set pL(tK) = $Select((tT = "object") || (tT = "array"): tV.%ToJSON(), 1: tObj.%Get(tK, , "json"))
        }
    }
    Set tPtr = 0
    While $ListNext(pMarks, tPtr, tLeaf) {
        Quit:'$ListNext(pMarks, tPtr, tKind)
        Set:$Data(pL(tLeaf)) pM(tLeaf) = tKind
    }
}

/// The qualifiers JSON of leaves pL, keys sorted by code point.
ClassMethod LeavesJson(ByRef pL) As %String
{
    Set tK = ""
    For {
        Set tK = $Order(pL(tK))
        Quit:tK=""
        Set tSort("~" _ tK) = tK
    }
    Set tOut = "", tSep = "", tSk = ""
    For {
        Set tSk = $Order(tSort(tSk), 1, tK)
        Quit:tSk=""
        Set tOut = tOut _ tSep _ ..JsonString(tK) _ ":" _ pL(tK), tSep = ","
    }
    Quit "{" _ tOut _ "}"
}

/// Write leaves pL and markers pM to row pEdgeId (LedgerApply.PersistQuals' typed twin): the UPDATE's trigger kills
/// the row's marker, the new one is set after it, and the adjacency weight follows.
ClassMethod PersistLeaves(pSchema As %String, pEdgeId As %String, pS, pP, pO, pG, pEkey, ByRef pL, ByRef pM) As %String
{
    Set tJson = ..LeavesJson(.pL)
    Set tRS = ..Run("UPDATE " _ pSchema _ ".rdf_edges SET qualifiers = ? WHERE %ID = ?", tJson, pEdgeId)
    If tRS.%SQLCODE < 0 Return "update qualifiers failed: " _ tRS.%Message
    Do ..MarkRow(pS, pP, pO, pG, pEkey, .pM)
    Do ##class(Graph.KG.Adjacency).Reweight(##class(Graph.KG.GraphKey).ForIndex(pG), pS, pP, pO, ..WeightOf(##class(%Library.DynamicObject).%FromJSON(tJson)))
    Return ""
}

/// One qualifier of a live relationship could not be read (LedgerApply.MarkQual's typed twin): the row is rewritten
/// without it through PersistLeaves, so the leaves it keeps keep their markers. The record is LedgerApply.MarkQual's,
/// byte for byte (its prior is the leaf's text, no type flags).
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
        Set tReason = ..RelLeaves(tSchema, tEdgeId, tS, tP, tO, tG, .tL, .tM, .tEkey)
        If tReason '= "" Return tReason
        Kill tL(tKey), tM(tKey)
        Set tReason = ..PersistLeaves(tSchema, tEdgeId, tS, tP, tO, tG, tEkey, .tL, .tM)
        If tReason '= "" Return tReason
    }
    Do ..Rec(.pRecords, "mark_unreadable", "rel", tStmt, "qual:" _ tKey, tPrior, ..Enc(pMark), tG, tFlags)
    Set ^IVG.Ledger("unread", "rel", tS, tP, tO, ##class(Graph.KG.Ledger).GKey(tG), "q:" _ tKey) = $ListBuild(tSeq, pMark)
    Return ""
}

/// Set the row marker of (pG, pS, pP, pO, pEkey) to the letters pM; none sets none.
ClassMethod MarkRow(pS, pP, pO, pG, pEkey, ByRef pM) [ Private ]
{
    Set tList = "", tK = ""
    For {
        Set tK = $Order(pM(tK), 1, tLetter)
        Quit:tK=""
        Set tList = tList _ $ListBuild(tK, tLetter)
    }
    Quit:tList=""
    Do ##class(Graph.KG.TypedStore).SetQual(pG, pS, pP, pO, pEkey, tList)
}

/// Set each leaf of pNew (texts) with its kind in pKinds onto leaves pL / pM (LedgerApply.MergeQuals' typed twin),
/// recording each change; a null removes the leaf when there is one. pChanged is set when anything changed.
ClassMethod SetLeaves(pStmt As %String, pS, pP, pO, pG, ByRef pL, ByRef pM, pNew As %DynamicObject, pKinds As %DynamicObject, pFlags As %String, ByRef pRecords, ByRef pChanged As %Boolean) As %String
{
    Kill tKeys
    Set tIter = pNew.%GetIterator()
    While tIter.%GetNext(.tK, .tV) {
        Set tKind = "" _ pKinds.%Get(tK)
        Set tReason = ..CheckValue(tKind, "" _ tV)
        If tReason '= "" Return "qualifier " _ tK _ ": " _ tReason
        Set tKeys(tK) = $ListBuild(tKind, "" _ tV)
    }
    Set tK = ""
    For {
        Set tK = $Order(tKeys(tK), 1, tNew)
        Quit:tK=""
        Set tKind = $ListGet(tNew, 1), tText = $ListGet(tNew, 2)
        Set tHad = $Data(pL(tK))
        If tHad {
            Do ..LeafValue(pL(tK), $Get(pM(tK)), .tCurKind, .tCurText)
            If (tCurKind = tKind) && ..Same(tKind, tCurText, tText) Continue
        }
        If tKind = "null" {
            Continue:'tHad
            Kill pL(tK), pM(tK)
        } Else {
            Set pL(tK) = ..LeafJson(tKind, tText)
            Set tMark = ..LeafMarker(tKind, tText)
            If tMark = "" { Kill pM(tK) } Else { Set pM(tK) = tMark }
        }
        // spec 265: a value set on a qualifier that could not be read resolves it; the record says so
        Set tRecFlags = pFlags
        If ..RelUnread(pS, pP, pO, pG, "q:" _ tK) {
            Set tRecFlags = pFlags _ $Select(pFlags = "": "", 1: ",") _ "prior_unreadable"
            Do ..KillRelUnread(pS, pP, pO, pG, "q:" _ tK)
        }
        // a null is recorded as the removal it is (4.8.0's replay and state root take a set_qual for a value)
        Do ..Rec(.pRecords, $Select(tKind = "null": "remove_qual", 1: "set_qual"), "rel", pStmt, tK, $Select(tHad: ..Enc(tCurText), 1: ..EncNull()), $Select(tKind = "null": ..EncNull(), 1: ..Enc(tText)), pG, ..TypeFlags(tRecFlags, $Select(tHad: tCurKind, 1: "null"), tKind))
        Set pChanged = 1
    }
    Return ""
}

/// The reason a typed weight leaf is refused, or "" (LedgerApply's rule: 'weight' must be numeric).
ClassMethod WeightRefusal(pNew As %DynamicObject, pKinds As %DynamicObject) As %String
{
    If 'pNew.%IsDefined("weight") Return ""
    Set tKind = "" _ pKinds.%Get("weight"), tText = "" _ pNew.%Get("weight")
    If tKind = "null" Return ""
    If ((tKind = "integer") || (tKind = "float") || (tKind = "string")) && ..IsNumeric(tText) Return ""
    Return "qualifier 'weight' must be numeric"
}

/// create_rel / upsert_rel (LedgerApply.OpCreateRel) with typed qualifiers: each leaf native JSON with its marker.
ClassMethod OpCreateRel(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords, ByRef pStmtIds As %DynamicObject, ByRef pFirst As %String, ByRef pLast As %String, pUpsert As %Boolean) As %String
{
    Set tKinds = pOp.%Get("types")
    If '$IsObject(tKinds) Return ##super(pOp, .pCtx, .pRecords, .pStmtIds, .pFirst, .pLast, pUpsert)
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
    Set tReason = ..WeightRefusal(tQuals, tKinds)
    If tReason '= "" Return tReason
    Set tEdgeId = ..FindEdge(tSchema, tS, tP, tO, tG, .tCur, .tRows)
    // ADR-0009 / spec 252: a temporal edge's marked row is adopted, as LedgerApply.OpCreateRel does
    Set tAdopt = (tEdgeId '= "") && ($IsObject(tCur)) && (tCur.%Get("temporal") = "true")
    If (tEdgeId '= "") && ('tAdopt) {
        If 'pUpsert Return "relationship_exists: " _ tS _ " -[" _ tP _ "]-> " _ tO
        Set tAmbiguous = ..AmbiguousTuple(tS, tP, tO, tRows)
        If tAmbiguous '= "" Return tAmbiguous
        Set tStmt = $Get(^IVG.Ledger("tuple", tS, tP, tO, ##class(Graph.KG.Ledger).GKey(tG)), "")
        Set tFlags = ""
        If tStmt = "" { Set tStmt = ..AllocStmt(tSeq, tS, tP, tO, tG, .pFirst, .pLast)  Set tFlags = "assigned_stmt" }
        If $Data(pCtx("deletedStmt", tStmt)) Return "statement " _ tStmt _ " was deleted earlier in this changeset"
        Set tReason = ..RelLeaves(tSchema, tEdgeId, tS, tP, tO, tG, .tL, .tM, .tEkey)
        If tReason '= "" Return tReason
        Set tChanged = 0
        Set tReason = ..SetLeaves(tStmt, tS, tP, tO, tG, .tL, .tM, tQuals, tKinds, tFlags, .pRecords, .tChanged)
        If tReason '= "" Return tReason
        If tChanged {
            Set tReason = ..PersistLeaves(tSchema, tEdgeId, tS, tP, tO, tG, tEkey, .tL, .tM)
            If tReason '= "" Return tReason
        }
        Set pCtx("opStmt", tIdx) = tStmt
        Do pStmtIds.%Set("" _ tIdx, "" _ tStmt)
        Return ""
    }
    // create: the leaves and their records, by key
    Kill tL, tM, tKeys
    Set tIter = tQuals.%GetIterator()
    While tIter.%GetNext(.tK, .tV) {
        Set tKind = "" _ tKinds.%Get(tK)
        Set tReason = ..CheckValue(tKind, "" _ tV)
        If tReason '= "" Return "qualifier " _ tK _ ": " _ tReason
        Continue:tKind="null"
        Set tKeys(tK) = $ListBuild(tKind, "" _ tV)
        Set tL(tK) = ..LeafJson(tKind, "" _ tV)
        Set tMark = ..LeafMarker(tKind, "" _ tV)
        Set:tMark'="" tM(tK) = tMark
    }
    Set tQJson = ..LeavesJson(.tL)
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
    Set tRowId = $Select(tAdopt: tEdgeId, 1: tRS.%ROWID)
    If $Data(tM) {
        Set tRS = ..Run("SELECT ekey FROM " _ tSchema _ ".rdf_edges WHERE %ID = ?", tRowId)
        If tRS.%SQLCODE < 0 Return "relationship row lookup failed: " _ tRS.%Message
        If 'tRS.%Next() Return "relationship row " _ tRowId _ " not found after its write"
        Do ..MarkRow(tS, tP, tO, tG, tRS.%GetData(1), .tM)
    }
    Set tStmt = ..AllocStmt(tSeq, tS, tP, tO, tG, .pFirst, .pLast)
    // adjacency as LedgerApply.OpCreateRel keeps it (spec 245, 252)
    Set tGKey = ##class(Graph.KG.GraphKey).ForIndex(tG)
    Set tWeight = ..WeightOf(##class(%Library.DynamicObject).%FromJSON(tQJson))
    If ##class(Graph.KG.Adjacency).Indexed() {
        // Spec 252: the row's adjacency functional index wrote ^KG with the INSERT / UPDATE above.
    } ElseIf $Data(^KG("out", tGKey, tS, tP, tO)) {
        Do ##class(Graph.KG.Adjacency).Reweight(tGKey, tS, tP, tO, tWeight)
    } Else {
        Do ##class(Graph.KG.Adjacency).Put(tGKey, tS, tP, tO, tWeight)
    }
    Set tWasUnread = ..RelUnread(tS, tP, tO, tG, "*")
    Do ..Rec(.pRecords, "create_rel", "rel", tStmt, "", ..EncNull(), ..Enc(..TupleJson(tS, tP, tO, tG)), tG, $Select(tWasUnread: "prior_unreadable", 1: ""))
    Do ..KillRelUnread(tS, tP, tO, tG)
    Set tK = ""
    For {
        Set tK = $Order(tKeys(tK), 1, tNew)
        Quit:tK=""
        Do ..Rec(.pRecords, "set_qual", "rel", tStmt, tK, ..EncNull(), ..Enc($ListGet(tNew, 2)), tG, ..TypeFlags("", "null", $ListGet(tNew, 1)))
    }
    Set pCtx("opStmt", tIdx) = tStmt
    Do pStmtIds.%Set("" _ tIdx, "" _ tStmt)
    Return ""
}

/// set_qual, remove_qual, replace_quals (LedgerApply.OpQual) with typed leaves and records.
ClassMethod OpQual(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords, ByRef pFirst As %String, ByRef pLast As %String, pMode As %String) As %String
{
    // an older client's op that carries values without their kinds is LedgerApply's
    If (pMode = "set") && 'pOp.%IsDefined("type") Return ##super(pOp, .pCtx, .pRecords, .pFirst, .pLast, pMode)
    If pMode = "replace" {
        Set tNew = pOp.%Get("quals")
        If '$IsObject(tNew) Set tNew = {}
        Set tKinds = pOp.%Get("types")
        If '$IsObject(tKinds) {
            If tNew.%Size() > 0 Return ##super(pOp, .pCtx, .pRecords, .pFirst, .pLast, pMode)
            Set tKinds = {}
        }
        Set tReason = ..WeightRefusal(tNew, tKinds)
        If tReason '= "" Return tReason
    }
    Set tSchema = pCtx("schema")
    Set tReason = ..ResolveRef(pOp.%Get("ref"), .pCtx, .tStmt, .tEdgeId, .tS, .tP, .tO, .tG, .tCur, .tFlags, .pFirst, .pLast)
    If tReason '= "" Return tReason
    Set tReason = ..RelLeaves(tSchema, tEdgeId, tS, tP, tO, tG, .tL, .tM, .tEkey)
    If tReason '= "" Return tReason
    Set tChanged = 0
    If pMode = "set" {
        Set tKey = ##class(Graph.KG.Ledger).MetaGet(pOp, "key", "")
        If tKey = "" Return "qualifier key is required"
        Set tNew = {}, tKinds = {}
        Do tNew.%Set(tKey, "" _ ##class(Graph.KG.Ledger).MetaGet(pOp, "value", "")), tKinds.%Set(tKey, "" _ pOp.%Get("type"))
        Set tReason = ..WeightRefusal(tNew, tKinds)
        If tReason '= "" Return tReason
        Set tReason = ..SetLeaves(tStmt, tS, tP, tO, tG, .tL, .tM, tNew, tKinds, tFlags, .pRecords, .tChanged)
        If tReason '= "" Return tReason
        If 'tChanged Return ""
        Return ..PersistLeaves(tSchema, tEdgeId, tS, tP, tO, tG, tEkey, .tL, .tM)
    }
    If pMode = "remove" {
        Set tKey = ##class(Graph.KG.Ledger).MetaGet(pOp, "key", "")
        If tKey = "" Return "qualifier key is required"
        If '$Data(tL(tKey)) {
            If ..RelUnread(tS, tP, tO, tG, "q:" _ tKey) {
                Do ..Rec(.pRecords, "remove_qual", "rel", tStmt, tKey, ..EncNull(), ..EncNull(), tG, ..TypeFlags(tFlags _ $Select(tFlags = "": "", 1: ",") _ "prior_unreadable", "null", "null"))
                Do ..KillRelUnread(tS, tP, tO, tG, "q:" _ tKey)
                Return ""
            }
            Return "qualifier_not_present: '" _ tKey _ "' on statement " _ tStmt
        }
        Do ..LeafValue(tL(tKey), $Get(tM(tKey)), .tKind, .tText)
        Kill tL(tKey), tM(tKey)
        Do ..Rec(.pRecords, "remove_qual", "rel", tStmt, tKey, ..Enc(tText), ..EncNull(), tG, ..TypeFlags(tFlags, tKind, "null"))
        Return ..PersistLeaves(tSchema, tEdgeId, tS, tP, tO, tG, tEkey, .tL, .tM)
    }
    // replace: remove the leaves not named, then set the named ones
    Set tK = ""
    For {
        Set tK = $Order(tL(tK))
        Quit:tK=""
        Continue:tNew.%IsDefined(tK)
        Do ..LeafValue(tL(tK), $Get(tM(tK)), .tKind, .tText)
        Set tGone(tK) = ""
        Do ..Rec(.pRecords, "remove_qual", "rel", tStmt, tK, ..Enc(tText), ..EncNull(), tG, ..TypeFlags(tFlags, tKind, "null"))
        Set tChanged = 1
    }
    Set tK = ""
    For {
        Set tK = $Order(tGone(tK))
        Quit:tK=""
        Kill tL(tK), tM(tK)
    }
    // spec 265: replace states the whole qualifier set, so a qualifier that could not be read and is not named is absent
    Set tUk = ""
    For {
        Set tUk = $Order(^IVG.Ledger("unread", "rel", tS, tP, tO, ##class(Graph.KG.Ledger).GKey(tG), tUk))
        Quit:tUk=""
        Continue:$Extract(tUk, 1, 2)'="q:"
        Set tUq = $Extract(tUk, 3, *)
        Continue:tNew.%IsDefined(tUq)
        Do ..Rec(.pRecords, "remove_qual", "rel", tStmt, tUq, ..EncNull(), ..EncNull(), tG, ..TypeFlags(tFlags _ $Select(tFlags = "": "", 1: ",") _ "prior_unreadable", "null", "null"))
        Set tUnreadKill(tUq) = ""
    }
    Set tUq = ""
    For {
        Set tUq = $Order(tUnreadKill(tUq))
        Quit:tUq=""
        Do ..KillRelUnread(tS, tP, tO, tG, "q:" _ tUq)
    }
    Set tReason = ..SetLeaves(tStmt, tS, tP, tO, tG, .tL, .tM, tNew, tKinds, tFlags, .pRecords, .tChanged)
    If tReason '= "" Return tReason
    If 'tChanged Return ""
    Return ..PersistLeaves(tSchema, tEdgeId, tS, tP, tO, tG, tEkey, .tL, .tM)
}

}
