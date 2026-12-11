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
	If (tVal = "") || (tVal = "true") || (tVal = "false") || ($Extract(tVal) = "[") || ($Extract(tVal) = "{") || ($Extract(tVal) = $Char(1)) || (((tVal = "nan") || (tVal = "inf") || (tVal = "-inf") || (($Find("0123456789", $Extract(tVal, 1 + ($Extract(tVal) = "-"))) > 1) && ($Find(tVal, ".") + $Find(tVal, "e")))) && ($ListBuild(tVal) = $ListBuild(tVal _ ""))) {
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
				// a column dropped by ALTER TABLE ... DROP COLUMN keeps its slot with an empty Value: the slot holds
				// nothing a reader needs, and an empty subscript would stop every read with <SUBSCRIPT>
				Continue:tValue.Value=""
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

/// The caller's $Roles: the SC-005 gate (scripts/bench/typed_read_spike.py) picks its budget by whether they hold %All.
ClassMethod CallerRoles() As %String [ CodeMode = expression ]
{
$Roles
}

/// $ListBuild(graph_id, s, key, val) of row pId of rdf_props table pTable, read from its data global at the slots
/// RowLayout finds, or by SQL for a layout it does not know (a refusal raised); "" when no row has that id. The
/// caller (TypedPropWrite.SetValT) has checked SELECT and UPDATE on pTable (4.6.0 R280, R289).
ClassMethod Row(pId As %RawString, pTable As %String) As %RawString
{
	Set tL = $Get(^||IVG.TypedRead("L", $Namespace, pTable))
	Set:tL="" tL = ..RowLayout(pTable)
	Quit:$ListGet(tL, 1)="" ..RowBySQL(pId, pTable)
	Set tR = $Get(@$ListGet(tL, 1)@(pId))
	Quit:tR="" ""
	Quit $ListBuild($ListGet(tR, $ListGet(tL, 2)), $ListGet(tR, $ListGet(tL, 3)), $ListGet(tR, $ListGet(tL, 4)), $ListGet(tR, $ListGet(tL, 5)))
}

/// Row's read by SQL, for a layout RowLayout does not know: $ListBuild(graph_id, s, key, val), "" for no row, a
/// refused read raised (4.6.0 R279).
ClassMethod RowBySQL(pId As %RawString, pTable As %String) As %RawString [ Private ]
{
	Set tRS = ##class(%SQL.Statement).%ExecDirect(, "SELECT graph_id, s, ""key"", val FROM "_pTable_" WHERE %ID = ?", pId)
	If tRS.%Next() {
		Quit $ListBuild(tRS.%GetData(1), tRS.%GetData(2), tRS.%GetData(3), tRS.%GetData(4))
	}
	Do ##class(Graph.KG.SqlPrivilege).RaiseIfRefused(tRS.%SQLCODE, tRS.%Message, pTable)
	Quit ""
}

// ---------------------------------------------------------------------------------------------------------------
// The typed readers CY_TYPED_T, CY_PKIND_T and CY_RPROPS_MAP_T: each SQL function checks SELECT on
// the table these globals stand for (iris_vector_graph._engine.legacy.typed_select_check, 4.6.0 R280), then makes one
// call here. CY_TYPED_ID, CY_SORT_ID, CY_PROPS_MAP_T and CY_RPROP_T read the rows and the markers in their
// own bodies (SC-005: properties(n) measured +5.0% with CY_PROPS_MAP_T calling a class method, +1.9% inline).
// The check passes at once for %All, or for this process's pass of the last second, kept in the process-local
// public variable %IVGTyped(table, $Namespace, $Username, $Roles) = expiry ($ZHorolog + 1): only ObjectScript
// running in the process can set a local, and such code can already read the tables' globals directly; a
// caller with SQL only cannot set one. Only a pass is kept, so a REVOKE takes effect within 1 second.
// ---------------------------------------------------------------------------------------------------------------

/// CY_TYPED_T: CY_TYPED's marked text of stored value pV of node value (pGraph, pS, pKey), with the kind of its
/// marker when one exists. The translator calls it only behind typed_kinds.node_guard_sql.
ClassMethod TypedT(pV As %RawString, pGraph As %RawString, pS As %RawString, pKey As %RawString) As %RawString
{
	Quit:pV="" pV
	Set tT = $Select($ListBuild(pV) = $ListBuild(pV _ ""): 1, 1: $ASCII($ListBuild(pV), 2))
	Quit:(tT=8)||(tT=9) $Char(1)_"D"_pV
	Quit:(tT>3)&&(tT<8) $Char(1)_"N"_pV
	Set tM = $Select((pS = "") || (pKey = ""): "", 1: $Get(^IVG.PropType($Select(pGraph = "": $Char(0), 1: pGraph), pS, pKey)))
	Quit:tM="S" $Char(1)_"S"_pV
	Quit:(tM="B")||(tM="L")||(tM="M") $Char(1)_"J"_pV
	Quit:tM="I" $Char(1)_"N"_pV
	Quit:tM="F" $Char(1)_"D"_pV
	Quit:tM="Z" ""
	Quit:$Extract(pV)=$Char(1) $Char(1)_"S"_pV
	Quit pV
}

/// CY_PKIND_T: the marker letter of node value (pGraph, pS, pKey), "" when it has none (or pS or pKey is empty).
ClassMethod PKind(pGraph As %RawString, pS As %RawString, pKey As %RawString) As %String
{
	Quit $Select((pS = "") || (pKey = ""): "", 1: $Get(^IVG.PropType($Select(pGraph = "": $Char(0), 1: pGraph), pS, pKey)))
}

/// CY_RPROPS_MAP_T: the properties of relationship qualifiers pJ (row pGraph, pS, pP, pO, pEkey) as a JSON map, each
/// leaf with the kind of its marker; text that is not a JSON object is answered as it is. pJsonOnly: the map is JSON
/// IRIS parses, so a float leaf marked NaN or an infinity is its stored text ("NAN", "INF", "-INF").
ClassMethod RPropsMap(pJ As %RawString, pGraph As %RawString, pS As %RawString, pP As %RawString, pO As %RawString, pEkey As %RawString, pJsonOnly As %Boolean = 0) As %RawString
{
	Quit:(pJ="")||(pJ=$Char(0)) pJ
	Set tObj = ""
	Try {
		Set tObj = ##class(%Library.DynamicObject).%FromJSON(pJ)
	} Catch tEx {
		Set tObj = ""
	}
	Quit:'$IsObject(tObj) pJ
	Set tML = $Get(^IVG.QualType($Select(pGraph = "": $Char(0), 1: pGraph), pS, pP, pO, $Select(pEkey = "": $Char(0), 1: pEkey)))
	For tI = 1:2:$ListLength(tML) - 1 {
		Set:$ListGet(tML, tI)'="" tMK($ListGet(tML, tI)) = $ListGet(tML, tI + 1)
	}
	Set tOut = "", tSep = "", tIt = tObj.%GetIterator()
	While tIt.%GetNext(.tK, .tV, .tT) {
		Set tMT = ""
		Set:(tT="string")&&(tK'="") tMT = $Get(tMK(tK))
		Set:pJsonOnly&&(tMT="F") tMT = "S"
		Set tJV = ..LeafJson(tObj, tK, tV, tT, tMT)
		Set tA = ##class(%Library.DynamicArray).%New()
		Do tA.%Push(tK)
		Set tOut = tOut_tSep_$Extract(tA.%ToJSON(), 2, *-1)_":"_tJV, tSep = ","
	}
	Quit "{"_tOut_"}"
}

/// CY_RPJSON_T: leaf pLeaf of relationship qualifiers pJ (row pGraph, pS, pP, pO, pEkey) as the JSON CY_RPROPS_MAP_T
/// writes for it; null for a missing or null leaf, or text that is not a JSON object.
ClassMethod RLeafJson(pJ As %RawString, pGraph As %RawString, pS As %RawString, pP As %RawString, pO As %RawString, pEkey As %RawString, pLeaf As %RawString) As %RawString
{
	Quit:(pJ="")||(pJ=$Char(0)) "null"
	Set tObj = ""
	Try {
		Set tObj = ##class(%Library.DynamicObject).%FromJSON(pJ)
	} Catch tEx {
		Set tObj = ""
	}
	Quit:'$IsObject(tObj) "null"
	Set tT = tObj.%GetTypeOf(pLeaf)
	Quit:tT="unassigned" "null"
	Set tMT = ""
	If (tT = "string") && (pLeaf '= "") {
		Set tML = $Get(^IVG.QualType($Select(pGraph = "": $Char(0), 1: pGraph), pS, pP, pO, $Select(pEkey = "": $Char(0), 1: pEkey)))
		For tI = 1:2:$ListLength(tML) - 1 {
			If $ListGet(tML, tI) = pLeaf {
				Set tMT = $ListGet(tML, tI + 1)
				Quit
			}
		}
	}
	Quit ..LeafJson(tObj, pLeaf, tObj.%Get(pLeaf), tT, tMT)
}

/// One relationship of a typed walk (CY_VLP_PATHS_T, CY_VLP_CHAIN_T) as JSON text {"type": pP, "props": ...}, its
/// properties RPropsMap's map of qualifiers pJ (row pGraph, pS, pP, pO, pEkey) in JSON IRIS parses (a walk's
/// relationships are read again by JSON_TABLE): a float leaf marked NaN or an infinity is its stored text.
ClassMethod RelJson(pP As %RawString, pJ As %RawString, pGraph As %RawString, pS As %RawString, pO As %RawString, pEkey As %RawString) As %RawString
{
	Set tA = ##class(%Library.DynamicArray).%New()
	Do tA.%Push(pP _ "")
	Set tProps = ..RPropsMap(pJ, pGraph, pS, pP, pO, pEkey, 1)
	Set:(tProps="")||(tProps=$Char(0)) tProps = "{}"
	Quit "{""type"":"_$Extract(tA.%ToJSON(), 2, *-1)_",""props"":"_tProps_"}"
}

/// The JSON of leaf pK of pObj (value pV, %GetTypeOf pT) with marker letter pMT ("" none): a marked string its JSON
/// string, a marked float NaN, Infinity or -Infinity, a JSON number, boolean, null, list or map as it is, and a string
/// with no marker as 4.8.0 reads it (typed_kinds.rel_reading_480).
ClassMethod LeafJson(pObj As %DynamicObject, pK As %RawString, pV As %RawString, pT As %String, pMT As %String) As %RawString [ Private ]
{
	Set:(pT="string")&&(pV=$Char(0))&&(pMT="") pV = ""
	If pMT = "S" {
		Set tA = ##class(%Library.DynamicArray).%New()
		Do tA.%Push(pV)
		Quit $Extract(tA.%ToJSON(), 2, *-1)
	}
	If (pMT = "F") && ((pV = "NAN") || (pV = "INF") || (pV = "-INF")) {
		Quit $Case(pV, "NAN": "NaN", "INF": "Infinity", : "-Infinity")
	}
	Quit:pT="number" pObj.%Get(pK, , "json")
	Quit:pT="boolean" $Select(pV: "true", 1: "false")
	Quit:pT="null" "null"
	Quit:(pT="object")||(pT="array") pV.%ToJSON()
	Quit:$Length(##class(Graph.KG.funcCYJSONLISTMAP).CYJSONLISTMAP(pV))>0 pV
	Quit:(pV="true")||(pV="false") pV
	If $Match(pV, "-{0,1}(0|[1-9][0-9]*)([.][0-9]+){0,1}") {
		If (pV [ ".") || (pV [ "e") || (pV [ "E") {
			Quit ##class(Graph.KG.funcCYFLOATTEXT).CYFLOATTEXT(""_(+pV))
		}
		Set tA = ##class(%Library.DynamicArray).%New()
		Do tA.%Push(+pV, "number")
		Quit $Extract(tA.%ToJSON(), 2, *-1)
	}
	Set tA = ##class(%Library.DynamicArray).%New()
	Do tA.%Push(pV)
	Quit $Extract(tA.%ToJSON(), 2, *-1)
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
