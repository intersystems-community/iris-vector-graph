/// Spec 266 US5: what a namespace's type markers say about themselves, for status(), verify_graph() and the export.
///
/// Reads ^IVG.PropType and ^IVG.QualType (Graph.KG.TypedStore's globals, data-model.md "Markers") and the rows they
/// mark. Counts answers the markers per graph (one per node value, one per relationship leaf). Check holds each marker
/// of one graph against its row (data-model.md "Validation"):
///
///   marker_without_row         no row holds the marker's key;
///   marker_contradicts_value   the row's bytes cannot hold the marker's kind: F over text that is no number, nan, inf
///                              or -inf; I over text that is no integer; B over text other than true and false; L or M
///                              over text that is no JSON array or object; Z over a value; an unknown letter; a
///                              relationship leaf marked S or F whose JSON is no string (F: no number either, or a
///                              string other than NAN, INF, -INF), or a leaf the qualifiers do not hold.
///
/// With pRepair it kills each marker it reports. Drift adds both kinds, and classes_not_typed (^IVG.Typed's
/// fingerprint is not the deployed classes'), to Graph.KG.GraphVerify's report.
///
/// Pure ObjectScript (AGENTS.md hard rule 2).
Class Graph.KG.TypedAdmin [ Abstract ]
{

/// The repair verify_graph() names for the first two kinds.
Parameter PRUNE = "engine.prune_type_markers(graph, dry_run=False) kills them";

/// The number of markers per graph, as JSON {"<graph>": n} ("" for the default graph).
ClassMethod Counts() As %String
{
	Set tOut = {}
	For tGlobal = "^IVG.PropType", "^IVG.QualType" {
		Set tG = ""
		For {
			Set tG = $Order(@tGlobal@(tG))
			Quit:tG=""
			Set tName = $Select(tG = $Char(0): "", 1: tG)
			Set tN = +tOut.%Get(tName)
			Set tRef = $Name(@tGlobal@(tG))
			Set tQ = $Query(@tRef)
			While (tQ '= "") && ($QSubscript(tQ, 1) = tG) && ($QLength(tQ) > 1) {
				If tGlobal = "^IVG.PropType" {
					Set tN = tN + 1
				} Else {
					Set tN = tN + ($ListLength(@tQ) \ 2)
				}
				Set tQ = $Query(@tQ)
			}
			Do tOut.%Set(tName, tN, "number")
		}
	}
	Quit tOut.%ToJSON()
}

/// The markers of one node's values, as JSON {"<key>": "<letter>"}.
ClassMethod PropMarkers(pGraph As %RawString = "", pS As %RawString = "") As %String
{
	Set tOut = {}
	Set tG = ##class(Graph.KG.TypedStore).Sub(pGraph)
	Quit:pS="" tOut.%ToJSON()
	Set tK = ""
	For {
		Set tK = $Order(^IVG.PropType(tG, pS, tK), 1, tL)
		Quit:tK=""
		Do tOut.%Set($Select(tK = $Char(0): "", 1: tK), tL)
	}
	Quit tOut.%ToJSON()
}

/// The marked leaves of one relationship row, as JSON {"<leaf>": "<letter>"}.
ClassMethod QualMarkers(pGraph As %RawString = "", pS As %RawString = "", pP As %RawString = "", pO As %RawString = "", pEkey As %RawString = "") As %String
{
	Set tOut = {}
	Quit:(pS="")||(pP="")||(pO="") tOut.%ToJSON()
	Set tG = ##class(Graph.KG.TypedStore).Sub(pGraph), tE = ##class(Graph.KG.TypedStore).Sub(pEkey)
	Set tL = $Get(^IVG.QualType(tG, pS, pP, pO, tE))
	For tI = 1:2:$ListLength(tL) {
		Do tOut.%Set($ListGet(tL, tI), $ListGet(tL, tI + 1))
	}
	Quit tOut.%ToJSON()
}

/// Whether stored node text pV can hold kind pLetter.
ClassMethod NodeHolds(pLetter As %String, pV As %RawString) As %Boolean
{
	If pLetter = "S" {
		Return 1
	}
	If pLetter = "F" {
		Return (pV = "nan") || (pV = "inf") || (pV = "-inf") || ($IsValidNum(pV) && (pV '= ""))
	}
	If pLetter = "I" {
		Return pV?.1"-"1.N
	}
	If pLetter = "B" {
		Return (pV = "true") || (pV = "false")
	}
	If (pLetter = "L") || (pLetter = "M") {
		Set tFirst = $Select(pLetter = "L": "[", 1: "{")
		Return:$Extract(pV)'=tFirst 0
		Try {
			Set tJ = ##class(%DynamicAbstractObject).%FromJSON(pV)
			Set tOk = $Select(pLetter = "L": tJ.%IsA("%Library.DynamicArray"), 1: tJ.%IsA("%Library.DynamicObject"))
		} Catch {
			Set tOk = 0
		}
		Return tOk
	}
	If pLetter = "Z" {
		Return pV = ""
	}
	Return 0
}

/// Whether leaf pLeaf of qualifiers object pQ (or "" when they are no JSON object) can hold kind pLetter.
ClassMethod LeafHolds(pLetter As %String, pQ, pLeaf As %String) As %Boolean
{
	Return:'$IsObject(pQ) 0
	Set tType = pQ.%GetTypeOf(pLeaf)
	Return:tType="unassigned" 0
	If pLetter = "S" {
		Return tType = "string"
	}
	If pLetter = "F" {
		If tType = "number" {
			Return 1
		}
		Set tV = pQ.%Get(pLeaf)
		Return (tType = "string") && ((tV = "NAN") || (tV = "INF") || (tV = "-INF"))
	}
	If pLetter = "I" {
		Return tType = "number"
	}
	If pLetter = "B" {
		Return tType = "boolean"
	}
	If pLetter = "L" {
		Return tType = "array"
	}
	If pLetter = "M" {
		Return tType = "object"
	}
	If pLetter = "Z" {
		Return tType = "null"
	}
	Return 0
}

/// Hold every marker of graph pGraph against its row; with pRepair kill the ones reported. Answers JSON
/// {"marker_contradicts_value": n, "marker_without_row": m, "by_store": {"^IVG.PropType": {...}, "^IVG.QualType":
/// {...}}}: the totals count node values and relationship leaves, by_store the same two counts per marker global.
ClassMethod Check(pGraph As %RawString = "", pRepair As %Boolean = 0) As %String
{
	Set tG = ##class(Graph.KG.TypedStore).Sub(pGraph)
	Set tBad = 0, tGone = 0
	// node values
	Set tS = ""
	For {
		Set tS = $Order(^IVG.PropType(tG, tS))
		Quit:tS=""
		Set tK = ""
		For {
			Set tK = $Order(^IVG.PropType(tG, tS, tK), 1, tLetter)
			Quit:tK=""
			Set tKey = tK, tV = ""
			&sql(SELECT val INTO :tV FROM Graph_KG.rdf_props WHERE graph_id = :tG AND s = :tS AND "key" = :tKey)
			If SQLCODE = 100 {
				Set tGone = tGone + 1
				Kill:pRepair ^IVG.PropType(tG, tS, tK)
			} ElseIf SQLCODE < 0 {
				$$$ThrowStatus($$$ERROR($$$GeneralError, "TypedAdmin.Check: rdf_props read failed with SQLCODE "_SQLCODE_" "_$Get(%msg)))
			} ElseIf '..NodeHolds(tLetter, tV) {
				Set tBad = tBad + 1
				Kill:pRepair ^IVG.PropType(tG, tS, tK)
			}
		}
	}
	Set tBadN = tBad, tGoneN = tGone
	// relationship rows
	Set tS = ""
	For {
		Set tS = $Order(^IVG.QualType(tG, tS))
		Quit:tS=""
		Set tP = ""
		For {
			Set tP = $Order(^IVG.QualType(tG, tS, tP))
			Quit:tP=""
			Set tO = ""
			For {
				Set tO = $Order(^IVG.QualType(tG, tS, tP, tO))
				Quit:tO=""
				Set tE = ""
				For {
					Set tE = $Order(^IVG.QualType(tG, tS, tP, tO, tE), 1, tL)
					Quit:tE=""
					Set tLeaves = $ListLength(tL) \ 2
					Set tQ = ""
					If tE = $Char(0) {
						&sql(SELECT qualifiers INTO :tQ FROM Graph_KG.rdf_edges WHERE graph_id = :tG AND s = :tS AND p = :tP AND o_id = :tO AND ekey IS NULL)
					} Else {
						Set tEkey = tE
						&sql(SELECT qualifiers INTO :tQ FROM Graph_KG.rdf_edges WHERE graph_id = :tG AND s = :tS AND p = :tP AND o_id = :tO AND ekey = :tEkey)
					}
					If SQLCODE = 100 {
						Set tGone = tGone + tLeaves
						Kill:pRepair ^IVG.QualType(tG, tS, tP, tO, tE)
						Continue
					}
					If SQLCODE < 0 {
						$$$ThrowStatus($$$ERROR($$$GeneralError, "TypedAdmin.Check: rdf_edges read failed with SQLCODE "_SQLCODE_" "_$Get(%msg)))
					}
					Set tObj = ""
					Try {
						Set tObj = ##class(%DynamicAbstractObject).%FromJSON(tQ)
						Set:'tObj.%IsA("%Library.DynamicObject") tObj = ""
					} Catch {
						Set tObj = ""
					}
					Set tKeep = ""
					For tI = 1:2:$ListLength(tL) {
						If ..LeafHolds($ListGet(tL, tI + 1), tObj, $ListGet(tL, tI)) {
							Set tKeep = tKeep _ $ListBuild($ListGet(tL, tI), $ListGet(tL, tI + 1))
						} Else {
							Set tBad = tBad + 1
						}
					}
					If pRepair && (tKeep '= tL) {
						If tKeep = "" {
							Kill ^IVG.QualType(tG, tS, tP, tO, tE)
						} Else {
							Set ^IVG.QualType(tG, tS, tP, tO, tE) = tKeep
						}
					}
				}
			}
		}
	}
	Set tBy = {}
	Do tBy.%Set("^IVG.PropType", {"marker_contradicts_value": (tBadN), "marker_without_row": (tGoneN)})
	Do tBy.%Set("^IVG.QualType", {"marker_contradicts_value": (tBad - tBadN), "marker_without_row": (tGone - tGoneN)})
	Quit {"marker_contradicts_value": (tBad), "marker_without_row": (tGone), "by_store": (tBy)}.%ToJSON()
}

/// Kill every marker in every graph that no row holds, which a step that rebuilt rows under new keys (the legacy
/// rdf_edges rescue, the 4.0.0 re-key) leaves behind. initialize_schema() calls it in its typed-storage step, once the
/// tables have this release's shape. Answers how many it killed.
ClassMethod PruneOrphans() As %Integer
{
	Set tN = 0
	Kill tGraphs
	For tGlobal = "^IVG.PropType", "^IVG.QualType" {
		Set tG = ""
		For {
			Set tG = $Order(@tGlobal@(tG))
			Quit:tG=""
			Set tGraphs(tG) = ""
		}
	}
	Set tG = ""
	For {
		Set tG = $Order(tGraphs(tG))
		Quit:tG=""
		Set tBefore = ..Check(tG, 0)
		Set tGone = {}.%FromJSON(tBefore).%Get("marker_without_row")
		Continue:tGone=0
		Set tN = tN + tGone
		Do ..KillOrphans(tG)
	}
	Quit tN
}

/// Kill the markers of graph subscript pG whose row is gone, and only those.
ClassMethod KillOrphans(pG As %RawString) [ Private ]
{
	Set tS = ""
	For {
		Set tS = $Order(^IVG.PropType(pG, tS))
		Quit:tS=""
		Set tK = ""
		For {
			Set tK = $Order(^IVG.PropType(pG, tS, tK))
			Quit:tK=""
			Set tKey = tK
			&sql(SELECT 1 INTO :tX FROM Graph_KG.rdf_props WHERE graph_id = :pG AND s = :tS AND "key" = :tKey)
			Kill:SQLCODE=100 ^IVG.PropType(pG, tS, tK)
		}
	}
	Set tS = ""
	For {
		Set tS = $Order(^IVG.QualType(pG, tS))
		Quit:tS=""
		Set tP = ""
		For {
			Set tP = $Order(^IVG.QualType(pG, tS, tP))
			Quit:tP=""
			Set tO = ""
			For {
				Set tO = $Order(^IVG.QualType(pG, tS, tP, tO))
				Quit:tO=""
				Set tE = ""
				For {
					Set tE = $Order(^IVG.QualType(pG, tS, tP, tO, tE))
					Quit:tE=""
					If tE = $Char(0) {
						&sql(SELECT 1 INTO :tX FROM Graph_KG.rdf_edges WHERE graph_id = :pG AND s = :tS AND p = :tP AND o_id = :tO AND ekey IS NULL)
					} Else {
						Set tEkey = tE
						&sql(SELECT 1 INTO :tX FROM Graph_KG.rdf_edges WHERE graph_id = :pG AND s = :tS AND p = :tP AND o_id = :tO AND ekey = :tEkey)
					}
					Kill:SQLCODE=100 ^IVG.QualType(pG, tS, tP, tO, tE)
				}
			}
		}
	}
}

/// Whether typed storage is on for other classes than the deployed ones.
ClassMethod ClassesNotTyped() As %Boolean [ CodeMode = expression ]
{
($Get(^IVG.Typed("on")) = 1) && ($Get(^IVG.Typed("fingerprint")) '= $Get(^IVG.Deploy("fingerprint")))
}

/// Add this graph's marker drift, and classes_not_typed, to a Graph.KG.GraphVerify report's drift array.
ClassMethod Drift(pDrift As %DynamicArray, pGraph As %RawString = "") As %Status
{
	Set tSC = $$$OK
	Set tBy = {}.%FromJSON(..Check(pGraph, 0)).%Get("by_store")
	// one entry per marker global: ^IVG.PropType holds node markers, ^IVG.QualType relationship leaf markers
	For tStore = "^IVG.PropType", "^IVG.QualType" {
		Set tCounts = tBy.%Get(tStore)
		If tCounts."marker_contradicts_value" > 0 {
			Do pDrift.%Push({"store": (tStore), "kind": "marker_contradicts_value", "count": (tCounts."marker_contradicts_value"), "detail": ("type markers whose kind the stored value cannot hold; repair: "_..#PRUNE)})
		}
		If tCounts."marker_without_row" > 0 {
			Do pDrift.%Push({"store": (tStore), "kind": "marker_without_row", "count": (tCounts."marker_without_row"), "detail": ("type markers at a key no row holds; repair: "_..#PRUNE)})
		}
	}
	If ..ClassesNotTyped() {
		Do pDrift.%Push({"store": "^IVG.Typed", "kind": "classes_not_typed", "count": 1, "detail": "typed storage is on for other classes than the deployed ones (another release's initialize_schema() replaced them), so typed writes refuse; repair: run initialize_schema()"})
	}
	Quit tSC
}

}
