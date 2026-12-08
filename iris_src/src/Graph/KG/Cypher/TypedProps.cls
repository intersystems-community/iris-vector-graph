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
// The typed readers. Each SQL function (CY_TYPED_ID, CY_SORT_ID, CY_TYPED_T, CY_PKIND_T, CY_PROPS_MAP_T, CY_RPROP_T,
// CY_RPROPS_MAP_T) is one call of its method here, so a value costs one call (spec 266 SC-005). Each method first
// checks SELECT on pTable, the table its globals stand for (4.6.0 R280: IRIS checks a global read against the
// database resource only); the %All test is RequireSelect's own, inline so a %All process makes no second call.
// ---------------------------------------------------------------------------------------------------------------

/// CY_TYPED_ID: row pId of pTable's value, marked as CY_TYPED marks it, "S" for a string its marker says is one.
/// The marker is looked up only for text that can carry one (iris_vector_graph.typed_kinds.node_guard).
ClassMethod TypedIdChecked(pId As %RawString, pTable As %String) As %RawString
{
	If '$ListFind($ListFromString($Roles), "%All") { Do ##class(Graph.KG.SqlPrivilege).RequireSelect(pTable) }
	Quit:pId="" ""
	Set tL = $Get(^||IVG.TypedRead("L", $Namespace, pTable))
	Set:tL="" tL = ..RowLayout(pTable)
	If $ListGet(tL, 1) = "" {
		Set tR = ..RowBySQL(pId, pTable)
	} Else {
		Set tR = $Get(@$ListGet(tL, 1)@(pId))
	}
	Set tV = $ListGet(tR, $ListGet(tL, 5)), tM = ""
	If (tV = $Char(0)) || (tV = "true") || (tV = "false") || ($Extract(tV) = "[") || ($Extract(tV) = "{") || ($Extract(tV) = $Char(1)) {
		Set tG = $ListGet(tR, $ListGet(tL, 2))
		Set tM = $Get(^IVG.PropType($Select(tG = "": $Char(0), 1: tG), $ListGet(tR, $ListGet(tL, 3)), $ListGet(tR, $ListGet(tL, 4))))
	}
	Quit:tV="" tV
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
ClassMethod SortIdChecked(pId As %RawString, pTable As %String) As %RawString
{
	If '$ListFind($ListFromString($Roles), "%All") { Do ##class(Graph.KG.SqlPrivilege).RequireSelect(pTable) }
	Quit:pId="" ""
	Set tL = $Get(^||IVG.TypedRead("L", $Namespace, pTable))
	Set:tL="" tL = ..RowLayout(pTable)
	If $ListGet(tL, 1) = "" {
		Set tR = ..RowBySQL(pId, pTable)
	} Else {
		Set tR = $Get(@$ListGet(tL, 1)@(pId))
	}
	Set tV = $ListGet(tR, $ListGet(tL, 5)), tM = ""
	If (tV = $Char(0)) || (tV = "true") || (tV = "false") || ($Extract(tV) = "[") || ($Extract(tV) = "{") || ($Extract(tV) = $Char(1)) {
		Set tG = $ListGet(tR, $ListGet(tL, 2))
		Set tM = $Get(^IVG.PropType($Select(tG = "": $Char(0), 1: tG), $ListGet(tR, $ListGet(tL, 3)), $ListGet(tR, $ListGet(tL, 4))))
	}
	If tM = "" {
		Quit:tV="" "z"
		Quit ##class(Graph.KG.funcCYSORTKEY).CYSORTKEY(tV, "x")
	}
	Quit ##class(Graph.KG.funcCYSORTT).CYSORTT(tV, tM)
}

/// CY_TYPED_T: CY_TYPED's marked text of stored value pV of node value (pGraph, pS, pKey), with the kind of its
/// marker when one exists. The translator calls it only behind typed_kinds.node_guard_sql.
ClassMethod TypedTChecked(pV As %RawString, pGraph As %RawString, pS As %RawString, pKey As %RawString, pTable As %String) As %RawString
{
	If '$ListFind($ListFromString($Roles), "%All") { Do ##class(Graph.KG.SqlPrivilege).RequireSelect(pTable) }
	Quit:pV="" pV
	If $Length(pV) < 40 {
		Set tT = $ASCII($ListBuild(pV), 2)
		Quit:(tT=8)||(tT=9) $Char(1)_"D"_pV
		Quit:(tT>3)&&(tT<8) $Char(1)_"N"_pV
	}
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
ClassMethod PKindChecked(pGraph As %RawString, pS As %RawString, pKey As %RawString, pTable As %String) As %String
{
	If '$ListFind($ListFromString($Roles), "%All") { Do ##class(Graph.KG.SqlPrivilege).RequireSelect(pTable) }
	Quit $Select((pS = "") || (pKey = ""): "", 1: $Get(^IVG.PropType($Select(pGraph = "": $Char(0), 1: pGraph), pS, pKey)))
}

/// CY_PROPS_MAP_T: CY_PROPS_MAP's property map of node pNid (rows of table pTbl, graph pGid, "" every graph's), each
/// value with the kind of its marker: a marked string is a JSON string. A refused read of pTbl is raised.
ClassMethod PropsMapChecked(pNid As %RawString, pTbl As %String, pGid As %RawString, pTable As %String) As %RawString
{
	If '$ListFind($ListFromString($Roles), "%All") { Do ##class(Graph.KG.SqlPrivilege).RequireSelect(pTable) }
	Quit:(pNid="")||(pNid=$Char(0)) "{}"
	Set tSQL = "SELECT ""key"", val"_$Select(pGid = "": ", graph_id", 1: "")_" FROM "_pTbl_" WHERE s = ?", tN = 0
	If pGid = "" {
		Set tRS = ##class(%SQL.Statement).%ExecDirect(, tSQL, pNid)
	} Else {
		Set tRS = ##class(%SQL.Statement).%ExecDirect(, tSQL_" AND COALESCE(graph_id, ?) = ?", pNid, pGid, pGid)
	}
	While tRS.%Next() {
		Set tK = tRS.%GetData(1), tV = tRS.%GetData(2), tM = "", tA = ##class(%Library.DynamicArray).%New()
		If (tK '= "") && ((tV = "true") || (tV = "false") || (tV = $Char(0)) || ($Extract(tV) = "[") || ($Extract(tV) = "{") || ($Extract(tV) = $Char(1))) {
			Set tG = $Select(pGid = "": tRS.%GetData(3), 1: pGid)
			Set tM = $Get(^IVG.PropType($Select(tG = "": $Char(0), 1: tG), pNid, tK))
		}
		If tM = "S" {
			Do tA.%Push(tV)
			Set tJ = $Extract(tA.%ToJSON(), 2, *-1)
		} ElseIf tV = $Char(0) {
			Set tJ = $Char(34, 34)
		} Else {
			Set tJ = ##class(Graph.KG.funcCYJSONNUM).CYJSONNUM(tV)
			Set:tJ="" tJ = ##class(Graph.KG.funcCYJSONLISTMAP).CYJSONLISTMAP(tV)
			If tJ = "" {
				If tV = "true" {
					Set tJ = "true"
				} ElseIf tV = "false" {
					Set tJ = "false"
				} Else {
					Do tA.%Push(tV)
					Set tJ = $Extract(tA.%ToJSON(), 2, *-1)
				}
			}
		}
		If '$Data(tKeys(tK)) {
			Set tN = tN + 1, tKeys(tK) = tN
		}
		Set tVals(tKeys(tK)) = tJ, tA = ##class(%Library.DynamicArray).%New()
		Do tA.%Push(tK)
		Set tVals(tKeys(tK), "k") = $Extract(tA.%ToJSON(), 2, *-1)
	}
	Do ##class(Graph.KG.SqlPrivilege).RaiseIfRefused(tRS.%SQLCODE, tRS.%Message, pTbl)
	Set tOut = "", tSep = ""
	For tI = 1:1:tN {
		Set tOut = tOut_tSep_tVals(tI, "k")_":"_tVals(tI), tSep = ","
	}
	Quit "{"_tOut_"}"
}

/// CY_RPROP_T: leaf pLf of relationship qualifiers pJ (row pGraph, pS, pP, pO, pEkey), marked as CY_TYPED marks it:
/// a number keeps its point, and a string the row's marker says is a string ("S") or a float ("F") is marked so.
ClassMethod RPropChecked(pJ As %RawString, pGraph As %RawString, pS As %RawString, pP As %RawString, pO As %RawString, pEkey As %RawString, pLf As %RawString, pTable As %String) As %RawString
{
	If '$ListFind($ListFromString($Roles), "%All") { Do ##class(Graph.KG.SqlPrivilege).RequireSelect(pTable) }
	Quit:(pJ="")||(pJ=$Char(0)) ""
	Set tObj = ##class(%Library.DynamicObject).%FromJSON(pJ), tT = tObj.%GetTypeOf(pLf), tVal = tObj.%Get(pLf)
	Quit:$IsObject(tVal) tVal.%ToJSON()
	If tT = "number" {
		Set tJT = tObj.%Get(pLf, , "json")
		Quit:($Find(tJT, ".") + $Find(tJT, "e") + $Find(tJT, "E"))=0 tJT
		Set tF = ""_(+tJT)
		If $Extract(tF) = "." {
			Set tF = "0"_tF
		} ElseIf $Extract(tF, 1, 2) = "-." {
			Set tF = "-0"_$Extract(tF, 2, *)
		}
		Set:'$Find(tF, ".") tF = tF_".0"
		Quit tF
	}
	Quit:tT="boolean" $Select(tVal: "true", 1: "false")
	If tT = "string" {
		Set tML = $Get(^IVG.QualType($Select(pGraph = "": $Char(0), 1: pGraph), pS, pP, pO, $Select(pEkey = "": $Char(0), 1: pEkey)))
		Set tMK = ""
		For tI = 1:2:$ListLength(tML) - 1 {
			If $ListGet(tML, tI) = pLf {
				Set tMK = $ListGet(tML, tI + 1)
				Quit
			}
		}
		Quit:tMK="S" $Char(1)_"S"_tVal
		Quit:tMK="F" $Char(1)_"D"_tVal
		Quit:tVal="" $Char(0)
	}
	Quit tVal_""
}

/// CY_RPROPS_MAP_T: the properties of relationship qualifiers pJ (row pGraph, pS, pP, pO, pEkey) as a JSON map, each
/// leaf with the kind of its marker; text that is not a JSON object is answered as it is.
ClassMethod RPropsMapChecked(pJ As %RawString, pGraph As %RawString, pS As %RawString, pP As %RawString, pO As %RawString, pEkey As %RawString, pTable As %String) As %RawString
{
	If '$ListFind($ListFromString($Roles), "%All") { Do ##class(Graph.KG.SqlPrivilege).RequireSelect(pTable) }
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
		Set:(tT="string")&&(tV=$Char(0))&&(tMT="") tV = ""
		If tMT = "S" {
			Set tA = ##class(%Library.DynamicArray).%New()
			Do tA.%Push(tV)
			Set tJV = $Extract(tA.%ToJSON(), 2, *-1)
		} ElseIf (tMT = "F") && ((tV = "NAN") || (tV = "INF") || (tV = "-INF")) {
			Set tJV = $Case(tV, "NAN": "NaN", "INF": "Infinity", : "-Infinity")
		} ElseIf tT = "number" {
			Set tJV = tObj.%Get(tK, , "json")
		} ElseIf tT = "boolean" {
			Set tJV = $Select(tV: "true", 1: "false")
		} ElseIf tT = "null" {
			Set tJV = "null"
		} ElseIf (tT = "object") || (tT = "array") {
			Set tJV = tV.%ToJSON()
		} ElseIf $Length(##class(Graph.KG.funcCYJSONLISTMAP).CYJSONLISTMAP(tV)) > 0 {
			Set tJV = tV
		} ElseIf tV = "true" {
			Set tJV = "true"
		} ElseIf tV = "false" {
			Set tJV = "false"
		} ElseIf $Match(tV, "-{0,1}(0|[1-9][0-9]*)([.][0-9]+){0,1}") {
			If (tV [ ".") || (tV [ "e") || (tV [ "E") {
				Set tJV = ##class(Graph.KG.funcCYFLOATTEXT).CYFLOATTEXT(""_(+tV))
			} Else {
				Set tA = ##class(%Library.DynamicArray).%New()
				Do tA.%Push(+tV, "number")
				Set tJV = $Extract(tA.%ToJSON(), 2, *-1)
			}
		} Else {
			Set tA = ##class(%Library.DynamicArray).%New()
			Do tA.%Push(tV)
			Set tJV = $Extract(tA.%ToJSON(), 2, *-1)
		}
		Set tA = ##class(%Library.DynamicArray).%New()
		Do tA.%Push(tK)
		Set tOut = tOut_tSep_$Extract(tA.%ToJSON(), 2, *-1)_":"_tJV, tSep = ","
	}
	Quit "{"_tOut_"}"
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
