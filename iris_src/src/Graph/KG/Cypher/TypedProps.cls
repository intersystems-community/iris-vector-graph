/// Typed property reads for the native Cypher executor (spec 266): Graph.KG.Cypher.Props.Get, and the value's marker.
///
/// A marker (^IVG.PropType(graph, s, key), the graph "" spelled $Char(0)) exists only for a value whose stored text
/// 4.8.0 reads as another kind (data-model.md), so it is looked up only for text that can carry one: 'true', 'false',
/// $Char(0), and text beginning [ { or $Char(1) (iris_vector_graph.typed_kinds.node_guard). A new class, so a 4.8.0
/// redeploy, which replaces the bodies of the classes it knows, leaves it in place (FR-026).
Class Graph.KG.Cypher.TypedProps Extends %RegisteredObject [ Final ]
{

/// The value of property pKey of node pS in graph pGraph ("" the default graph), as Props.Get answers it; pFound says
/// whether the row exists and pKind is the marker letter (S, B, I, F, L, M, Z) or "" when the value reads by its bytes.
/// A stored $Char(0) marked S is the one-character string, answered as $Char(0); unmarked it is '' as Get answers.
ClassMethod GetT(pGraph As %String, pS As %String, pKey As %String, Output pFound As %Boolean, Output pKind As %String, pForceSQL As %Boolean = 0) As %String
{
	Set pKind = ""
	Set tVal = ##class(Graph.KG.Cypher.Props).Get(pGraph, pS, pKey, .pFound, pForceSQL)
	Quit:'pFound tVal
	// a row always has a non-empty s and key; an empty one has no marker (and is no subscript)
	Quit:(pS="")||(pKey="") tVal
	If (tVal = "") || (tVal = "true") || (tVal = "false") || ($Extract(tVal) = "[") || ($Extract(tVal) = "{") || ($Extract(tVal) = $Char(1)) {
		Set pKind = $Get(^IVG.PropType($Select(pGraph = "": $Char(0), 1: pGraph), pS, pKey))
	}
	Quit:(pKind="S")&&(tVal="") $Char(0)
	Quit tVal
}

/// $ListBuild(data global, graph slot, s slot, key slot, val slot) of rdf_props table pTable as this namespace stores
/// it, the slots found by property name in its class's compiled storage. Kept for the process under
/// ^||IVG.TypedRead("L", $Namespace, pTable), keyed by both, because a process-private global is shared by every
/// namespace the process visits and the same table name is stored in another order in each (a table an older
/// release made, with graph_id added later, keeps graph_id last). pTable is the name as the caller spells it, so the
/// reader functions (CY_TYPED_ID, CY_SORT_ID), whose text the deploy rewrites to the IVG Schema, look the layout up
/// with one $Get. When the table is not one list node per row holding those four columns, the answer is
/// $ListBuild("", 1, 2, 3, 4): the caller reads the row by SQL as (graph_id, s, key, val).
ClassMethod RowLayout(pTable As %String) As %List
{
	Quit:$Data(^||IVG.TypedRead("L", $Namespace, pTable), tCached) tCached
	Set tLayout = $ListBuild("", 1, 2, 3, 4), tClass = ""
	// the projecting class from the SQL catalog, which a caller without %All may read (its SQL projection,
	// %Dictionary.CompiledClass, it may not: SQLCODE -99)
	If ##class(%SYSTEM.SQL.Schema).TableExists(pTable, .tMeta) {
		Set tClass = $ListGet(tMeta, 3)
	}
	Set tStorage = $Select(tClass = "": "", 1: ##class(%Dictionary.CompiledStorage).%OpenId(tClass_"||Default"))
	If $IsObject(tStorage) && (tStorage.Type = "%Storage.Persistent") && (tStorage.DataLocation '= "") && (tStorage.Data.Count() = 1) {
		Set tData = tStorage.Data.GetAt(1)
		If (tData.Structure = "listnode") && (tData.Subscript = "") {
			For tI = 1:1:tData.Values.Count() {
				Set tValue = tData.Values.GetAt(tI)
				Set tSlot($ZConvert(tValue.Value, "L")) = +tValue.Name
			}
			If $Get(tSlot("graphid")) && $Get(tSlot("s")) && $Get(tSlot("key")) && $Get(tSlot("val")) {
				Set tLayout = $ListBuild(tStorage.DataLocation, tSlot("graphid"), tSlot("s"), tSlot("key"), tSlot("val"))
			}
		}
	}
	Set ^||IVG.TypedRead("L", $Namespace, pTable) = tLayout
	Quit tLayout
}

/// RowLayout as text, data global|graph slot|s slot|key slot|val slot (tests, over the Native API).
ClassMethod RowLayoutText(pTable As %String) As %String [ CodeMode = expression ]
{
$ListToString(..RowLayout(pTable), "|")
}

/// $ListBuild(graph_id, s, key, val) of row pId of rdf_props table pTable, read from its data global at the slots
/// RowLayout finds, or by SQL for a layout it does not know (a refusal raised); "" when no row has that id. The
/// caller (CY_TYPED_ID, CY_SORT_ID) has checked SELECT on pTable (4.6.0 R280).
ClassMethod Row(pId As %RawString, pTable As %String) As %RawString
{
	Set tL = $Get(^||IVG.TypedRead("L", $Namespace, pTable))
	Set:tL="" tL = ..RowLayout(pTable)
	If $ListGet(tL, 1) '= "" {
		Set tR = $Get(@$ListGet(tL, 1)@(pId))
		Quit:tR="" ""
		Quit $ListBuild($ListGet(tR, $ListGet(tL, 2)), $ListGet(tR, $ListGet(tL, 3)), $ListGet(tR, $ListGet(tL, 4)), $ListGet(tR, $ListGet(tL, 5)))
	}
	Set tRS = ##class(%SQL.Statement).%ExecDirect(, "SELECT graph_id, s, ""key"", val FROM "_pTable_" WHERE %ID = ?", pId)
	If tRS.%Next() {
		Quit $ListBuild(tRS.%GetData(1), tRS.%GetData(2), tRS.%GetData(3), tRS.%GetData(4))
	}
	Do ##class(Graph.KG.SqlPrivilege).RaiseIfRefused(tRS.%SQLCODE, tRS.%Message, pTable)
	Quit ""
}

/// The marker letter of row pRow ($ListBuild(graph_id, s, key, val), Row's answer) when its value's text can carry
/// one (iris_vector_graph.typed_kinds.node_guard), else "".
ClassMethod RowKind(pRow As %RawString) As %String
{
	Set tV = $ListGet(pRow, 4)
	If (tV = $Char(0)) || (tV = "true") || (tV = "false") || ($Extract(tV) = "[") || ($Extract(tV) = "{") || ($Extract(tV) = $Char(1)) {
		Quit ..PropKind($ListGet(pRow, 1), $ListGet(pRow, 2), $ListGet(pRow, 3))
	}
	Quit ""
}

/// CY_TYPED_ID: CY_TYPED_T's answer for row pId of pTable (its value, marked as CY_TYPED marks it, "S" for a string a
/// marker says is one).
ClassMethod RowTyped(pId As %RawString, pTable As %String) As %RawString
{
	Quit:pId="" ""
	Set tRow = ..Row(pId, pTable), tV = $ListGet(tRow, 4)
	Quit:tV="" tV
	Set tM = ..RowKind(tRow)
	Quit:tM="S" $Char(1)_"S"_tV
	Quit:(tM="B")||(tM="L")||(tM="M") $Char(1)_"J"_tV
	Quit:tM="I" $Char(1)_"N"_tV
	Quit:tM="F" $Char(1)_"D"_tV
	Quit:tM="Z" ""
	If $Length(tV) < 40 {
		Set tT = $ASCII($ListBuild(tV), 2)
		Quit:(tT=8)||(tT=9) $Char(1)_"D"_tV
		Quit:(tT>3)&&(tT<8) $Char(1)_"N"_tV
	}
	Quit:$Extract(tV)=$Char(1) $Char(1)_"S"_tV
	Quit tV
}

/// CY_SORT_ID: CY_SORT_T's key for row pId of pTable's value and marker; an unmarked value gets CY_SORT_KEY's key.
ClassMethod RowSort(pId As %RawString, pTable As %String) As %RawString
{
	Quit:pId="" ""
	Set tRow = ..Row(pId, pTable), tV = $ListGet(tRow, 4), tM = ..RowKind(tRow)
	If tM = "" {
		Quit:tV="" "z"
		Quit ##class(Graph.KG.funcCYSORTKEY).CYSORTKEY(tV, "x")
	}
	Quit ##class(Graph.KG.funcCYSORTT).CYSORTT(tV, tM)
}

/// The marker letter of node value (pGraph, pS, pKey), "" when it has none (or pS or pKey is empty: no row).
ClassMethod PropKind(pGraph As %RawString = "", pS As %RawString = "", pKey As %RawString = "") As %String [ CodeMode = expression ]
{
$Select((pS = "") || (pKey = ""): "", 1: $Get(^IVG.PropType($Select(pGraph = "": $Char(0), 1: pGraph), pS, pKey)))
}

/// The marker of relationship row (pGraph, pS, pP, pO, pEkey): $ListBuild(leaf, kind, ...), "" when it has none.
ClassMethod QualMarks(pGraph As %RawString = "", pS As %RawString = "", pP As %RawString = "", pO As %RawString = "", pEkey As %RawString = "") As %RawString [ CodeMode = expression ]
{
$Get(^IVG.QualType($Select(pGraph = "": $Char(0), 1: pGraph), pS, pP, pO, $Select(pEkey = "": $Char(0), 1: pEkey)))
}

/// GetT as JSON {"found": bool, "val": value, "kind": letter} (tests and callers over the Native API).
ClassMethod GetTJson(pGraph As %String, pS As %String, pKey As %String, pForceSQL As %Boolean = 0) As %String
{
	Set tVal = ..GetT(pGraph, pS, pKey, .tFound, .tKind, pForceSQL)
	Set tOut = ##class(%Library.DynamicObject).%New()
	Do tOut.%Set("found", tFound, "boolean")
	Do tOut.%Set("kind", tKind)
	If tFound {
		Do tOut.%Set("val", tVal)
	}
	Quit tOut.%ToJSON()
}

}
