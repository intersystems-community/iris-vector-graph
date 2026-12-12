/// Server-side helpers for save_snapshot and restore_snapshot: read and write one node of a vector-index global that
/// the Native API cannot carry. The class has no method that takes a file path or loads code (4.9.0: the unused
/// file, export and import helpers took any path and were callable with the graph_reader role).
Class Graph.KG.Snapshot Extends %RegisteredObject
{

/// The value at pGlobal(the subscripts in the JSON array pSubsJSON) as JSON, for save_snapshot; "" when the node has
/// no value. A $vector is {"vec": its type, "v": [its elements]}, a $List whose elements are all $vectors (PLAID's
/// docPacked) {"list": [those]}, anything else {"v": the value as a string}. The Native API reads neither of the
/// first two: its getters raise <LIST ERROR> (type 16) on a $vector (4.6.0 R302).
ClassMethod NodeValueJSON(pGlobal As %String, pSubsJSON As %String) As %String
{
	Set tRef = ..NodeRef(pGlobal, pSubsJSON)
	Quit:($Data(@tRef)#10)=0 ""
	Quit ..Encode(@tRef).%ToJSON()
}

/// Write back a value NodeValueJSON read: pValueJSON is one of its three forms.
ClassMethod SetNodeJSON(pGlobal As %String, pSubsJSON As %String, pValueJSON As %String)
{
	Set tRef = ..NodeRef(pGlobal, pSubsJSON)
	Set @tRef = ..Decode(##class(%DynamicObject).%FromJSON(pValueJSON))
}

/// The global reference $Name gives for pGlobal and the subscripts; pGlobal must be one of the vector-index globals
/// save_snapshot reads here (snapshot.py VECTOR_VALUE_GLOBALS), so these methods read and write nothing else.
ClassMethod NodeRef(pGlobal As %String, pSubsJSON As %String) As %String [ Private ]
{
	If '$ListFind($ListBuild("^IVF", "^PLAID", "^VecIdx"), pGlobal) {
		$$$ThrowStatus($$$ERROR($$$GeneralError, "not a vector-index global: "_pGlobal))
	}
	Set tRef = pGlobal
	Set tIter = ##class(%DynamicArray).%FromJSON(pSubsJSON).%GetIterator()
	While tIter.%GetNext(.tKey, .tSub) {
		Set tRef = $Name(@tRef@(tSub))
	}
	Quit tRef
}

ClassMethod IsVector(pVal) As %Boolean [ Private ]
{
	// $IsVector("") is 1
	Quit (pVal'="") && $IsVector(pVal)
}

ClassMethod Encode(pVal) As %DynamicObject [ Private ]
{
	If ..IsVector(pVal) {
		Set tElems = []
		For tI = 1:1:$VectorOp("length", pVal) {
			If $VectorDefined(pVal, tI) {
				Do tElems.%Push($Vector(pVal, tI))
			} Else {
				Do tElems.%Push("", "null")
			}
		}
		Quit {"vec": ($VectorOp("type", pVal)), "v": (tElems)}
	}
	If (pVal'="") && $ListValid(pVal) {
		Set tElems = []
		Set tPtr = 0
		Set tAllVectors = 1
		While $ListNext(pVal, tPtr, tElem) {
			If '$Data(tElem) || '..IsVector(tElem) {
				Set tAllVectors = 0
				Quit
			}
			Do tElems.%Push(..Encode(tElem))
		}
		Quit:tAllVectors {"list": (tElems)}
	}
	Quit {"v": (pVal_"")}
}

ClassMethod Decode(pObj As %DynamicObject) [ Private ]
{
	If pObj.%IsDefined("vec") {
		Set tType = pObj.vec
		Set tVec = ""
		Set tIter = pObj.v.%GetIterator()
		While tIter.%GetNext(.tKey, .tElem) {
			Continue:pObj.v.%GetTypeOf(tKey)="null"
			Set $Vector(tVec, tKey + 1, tType) = tElem
		}
		Quit tVec
	}
	If pObj.%IsDefined("list") {
		Set tList = ""
		Set tIter = pObj.list.%GetIterator()
		While tIter.%GetNext(.tKey, .tElem) {
			Set tList = tList_$ListBuild(..Decode(tElem))
		}
		Quit tList
	}
	Quit pObj.v
}

}
