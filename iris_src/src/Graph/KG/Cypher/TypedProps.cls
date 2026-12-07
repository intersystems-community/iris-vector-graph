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
	Set tLayout = $ListBuild("", 1, 2, 3, 4)
	Set tRS = ##class(%SQL.Statement).%ExecDirect(, "SELECT Name FROM %Dictionary.CompiledClass WHERE SqlSchemaName = ? AND SqlTableName = ?", $Piece(pTable, ".", 1), $Piece(pTable, ".", 2))
	Set tClass = $Select(tRS.%Next(): tRS.%Get("Name"), 1: "")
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
