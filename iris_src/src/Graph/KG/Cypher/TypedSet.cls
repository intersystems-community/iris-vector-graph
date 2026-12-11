/// A Cypher SET whose value is an expression over the row (spec 266), worked out per row as typed text: the marked
/// text CY_TYPED_ID and CY_RPROP_T answer and iris_vector_graph.prop_values.decode_typed_text reads. $Char(1) "N" and
/// digits is an integer, "D" and its text a float (NAN, INF, -INF), "S" and its text a string, "J" and JSON a boolean,
/// list or map; text with no mark is a node's stored bytes, read as 4.8.0 reads them; "" (SQL NULL) is null.
///
/// The SQL functions CY_TMARK_X, CY_TARITH_X, CY_TLIST_X, CY_PVAL_X, CY_PLETTER_X, CY_QSET_X and CY_QWRITES_X are one
/// call each into this class. None reads a table or a global, so none checks a privilege: each answers from its
/// arguments alone. Their Python twins are iris_vector_graph.typed_set, which tests/unit/test_266_typed_set.py holds
/// to openCypher and tests/e2e/test_266_typed_set_udfs_e2e.py holds these to. A new class, so a 4.8.0 redeploy leaves
/// it in place (FR-026).
Class Graph.KG.Cypher.TypedSet Extends %RegisteredObject [ Final ]
{

/// Kind of typed text pT, and in pVal its value: an integer or float as an IRIS number ($DOUBLE for a float), a
/// string its text, a boolean 1 or 0, a list or map a dynamic entity, null "". Kinds: null, integer, float, string,
/// boolean, list, map.
ClassMethod Decode(pT As %RawString, Output pVal As %RawString) As %String
{
	Set pVal = ""
	Quit:pT="" "null"
	Set tLB = $Select($ListBuild(pT) = $ListBuild(pT _ ""): 1, 1: $ASCII($ListBuild(pT), 2))
	If (tLB = 8) || (tLB = 9) {
		Set pVal = pT
		Quit "float"
	}
	If (tLB = 4) || (tLB = 5) {
		Set pVal = pT
		Quit "integer"
	}
	If (tLB = 6) || (tLB = 7) {
		If ("" _ pT) [ "." {
			Set pVal = $DOUBLE(pT)
			Quit "float"
		}
		Set pVal = pT
		Quit "integer"
	}
	If ($Extract(pT) = $Char(1)) && ($Length(pT) > 1) && ("NDSJ" [ $Extract(pT, 2)) {
		Set tTag = $Extract(pT, 2), tText = $Extract(pT, 3, *)
		If tTag = "S" {
			Set pVal = tText
			Quit "string"
		}
		If tTag = "D" {
			Set pVal = $DOUBLE(tText)
			Quit "float"
		}
		If tTag = "N" {
			If (tText [ ".") || (tText [ "e") || (tText [ "E") {
				Set pVal = $DOUBLE(tText)
				Quit "float"
			}
			Set pVal = +tText
			Quit "integer"
		}
		Quit ..DecodeJson(tText, .pVal)
	}
	// text with no mark: a node's stored bytes, as 4.8.0 reads them (typed_kinds.node_reading_480)
	If (pT = "true") || (pT = "false") {
		Set pVal = (pT = "true")
		Quit "boolean"
	}
	If pT = $Char(0) {
		Set pVal = ""
		Quit "string"
	}
	If ("[{" [ $Extract(pT)) && ($Length(##class(Graph.KG.funcCYJSONLISTMAP).CYJSONLISTMAP(pT)) > 0) {
		Quit ..DecodeJson(pT, .pVal)
	}
	Set pVal = pT
	Quit "string"
}

/// Kind and value (Decode's) of JSON text pJ: a scalar or a list or map.
ClassMethod DecodeJson(pJ As %String, Output pVal As %RawString) As %String [ Private ]
{
	Set tA = ##class(%Library.DynamicArray).%FromJSON("[" _ pJ _ "]")
	Set tT = tA.%GetTypeOf(0), pVal = tA.%Get(0)
	Quit:tT="null" "null"
	Quit:tT="boolean" "boolean"
	Quit:tT="string" "string"
	Quit:tT="array" "list"
	Quit:tT="object" "map"
	Set tJ = tA.%Get(0, , "json")
	If (tJ [ ".") || (tJ [ "e") || (tJ [ "E") {
		Set pVal = $DOUBLE(tJ)
		Quit "float"
	}
	Set pVal = +tJ
	Quit "integer"
}

/// The text of float pV that typed text carries: NAN, INF, -INF, or digits that read back as pV.
ClassMethod FloatText(pV As %Double) As %String
{
	Set tS = "" _ $DOUBLE(pV)
	Quit:(tS="NAN")||(tS="INF")||(tS="-INF") tS
	Set:$Extract(tS)="." tS = "0" _ tS
	Set:$Extract(tS, 1, 2)="-." tS = "-0" _ $Extract(tS, 2, *)
	Quit tS
}

/// The JSON of float pV in a relationship leaf: a number with a point or an exponent, NaN and the infinities the
/// strings "NAN", "INF", "-INF" (typed_kinds.rel_stored).
ClassMethod FloatJson(pV As %Double) As %String
{
	Set tS = ..FloatText(pV)
	Quit:(tS="NAN")||(tS="INF")||(tS="-INF") $Char(34) _ tS _ $Char(34)
	Set:(($Find(tS, ".") + $Find(tS, "e") + $Find(tS, "E")) = 0) tS = tS _ ".0"
	Quit tS
}

/// Typed text of kind pKind and value pVal (Decode's), NaN inside a list or map refused.
ClassMethod Encode(pKind As %String, pVal As %RawString) As %RawString
{
	Quit:pKind="null" ""
	Quit:pKind="integer" $Char(1) _ "N" _ (+pVal)
	Quit:pKind="float" $Char(1) _ "D" _ ..FloatText(pVal)
	Quit:pKind="string" $Char(1) _ "S" _ pVal
	Quit:pKind="boolean" $Char(1) _ "J" _ $Select(pVal: "true", 1: "false")
	Quit $Char(1) _ "J" _ pVal.%ToJSON()
}

/// CY_TMARK_X: typed text of native SQL value pV of an expression of kind pKind (string, boolean, integer, float,
/// number, list, map), or of no fixed kind for "": an IRIS number is its kind, text a node's bytes.
ClassMethod TMark(pV As %RawString, pKind As %String) As %RawString
{
	Quit:pV="" ""
	If pKind = "string" {
		Set tLB = $Select($ListBuild(pV) = $ListBuild(pV _ ""): 1, 1: $ASCII($ListBuild(pV), 2))
		Quit:(tLB=8)||(tLB=9) $Char(1) _ "S" _ ##class(Graph.KG.funcCYTOSTRING).CYTOSTRING(pV)
		Quit $Char(1) _ "S" _ pV
	}
	If pKind = "boolean" {
		Quit:(pV="true")||(pV=1) $Char(1) _ "Jtrue"
		Quit:(pV="false")||(pV=0) $Char(1) _ "Jfalse"
		Throw ##class(%Exception.General).%New("TypeError", 5001, , "TypeError: not a boolean: " _ pV)
	}
	If (pKind = "integer") || (pKind = "float") || (pKind = "number") {
		Set tLB = $Select($ListBuild(pV) = $ListBuild(pV _ ""): 1, 1: $ASCII($ListBuild(pV), 2)), tF = 0
		If (tLB = 8) || (tLB = 9) {
			Set tF = 1
		} ElseIf ((tLB = 4) || (tLB = 5)) = 0 {
			Set tU = $ZConvert(pV, "U")
			Set:(tU="NAN")||(tU="INF")||(tU="-INF")||(pV[".")||(pV["e")||(pV["E") tF = 1
		}
		Set:pKind="integer" tF = 0
		Set:pKind="float" tF = 1
		Quit:tF $Char(1) _ "D" _ ..FloatText($DOUBLE(pV))
		Quit $Char(1) _ "N" _ ((+pV) \ 1)
	}
	Quit:(pKind="list")||(pKind="map") $Char(1) _ "J" _ pV
	Set tLB = $Select($ListBuild(pV) = $ListBuild(pV _ ""): 1, 1: $ASCII($ListBuild(pV), 2))
	Quit:(tLB=8)||(tLB=9) $Char(1) _ "D" _ ..FloatText(pV)
	Quit:(tLB=4)||(tLB=5) $Char(1) _ "N" _ pV
	Quit:((tLB=6)||(tLB=7))&&(("" _ pV)[".") $Char(1) _ "D" _ ..FloatText($DOUBLE(pV))
	Quit:(tLB=6)||(tLB=7) $Char(1) _ "N" _ pV
	Quit pV
}

/// A number's text as openCypher's + joins it to a string (toString).
ClassMethod NumText(pKind As %String, pV As %RawString) As %String [ Private ]
{
	Quit:pKind="integer" "" _ (+pV)
	Quit ##class(Graph.KG.funcCYTOSTRING).CYTOSTRING($DOUBLE(pV))
}

/// CY_TARITH_X: openCypher's pA pOp pB over typed texts (pOp +, -, *, /, %, ^, or neg for minus pA), as typed text.
/// A TypeError where openCypher raises one, and an ArithmeticError for an integer divided by integer zero.
ClassMethod Arith(pA As %RawString, pOp As %String, pB As %RawString) As %RawString
{
	Set tKA = ..Decode(pA, .tX)
	If pOp = "neg" {
		Quit:tKA="null" ""
		If (tKA '= "integer") && (tKA '= "float") {
			Throw ##class(%Exception.General).%New("TypeError", 5001, , "TypeError: InvalidArgumentType: - needs a number")
		}
		Quit:tKA="integer" ..Encode("integer", 0 - tX)
		Quit ..Encode("float", $DOUBLE(-1) * tX)
	}
	Set tKB = ..Decode(pB, .tY)
	Quit:(tKA="null")||(tKB="null") ""
	Set tNA = (tKA = "integer") || (tKA = "float"), tNB = (tKB = "integer") || (tKB = "float")
	If pOp = "+" {
		If (tKA = "list") || (tKB = "list") {
			If (tKA = "map") || (tKB = "map") {
				Throw ##class(%Exception.General).%New("TypeError", 5001, , "TypeError: InvalidArgumentType: + of a list and a map")
			}
			Set tL = ##class(%Library.DynamicArray).%New()
			Do ..Push(tL, tKA, tX, 1)
			Do ..Push(tL, tKB, tY, 1)
			Quit ..Encode("list", tL)
		}
		Quit:(tKA="string")&&(tKB="string") ..Encode("string", tX _ tY)
		Quit:(tKA="string")&&tNB ..Encode("string", tX _ ..NumText(tKB, tY))
		Quit:tNA&&(tKB="string") ..Encode("string", ..NumText(tKA, tX) _ tY)
	}
	If (tNA && tNB) = 0 {
		Throw ##class(%Exception.General).%New("TypeError", 5001, , "TypeError: InvalidArgumentType: " _ pOp _ " needs two numbers and got a value that is not one")
	}
	Set tInt = (tKA = "integer") && (tKB = "integer")
	Quit:pOp="^" ..Encode("float", $DOUBLE(tX) ** $DOUBLE(tY))
	If (pOp = "+") || (pOp = "-") || (pOp = "*") {
		If tInt {
			Quit:pOp="+" ..Encode("integer", tX + tY)
			Quit:pOp="-" ..Encode("integer", tX - tY)
			Quit ..Encode("integer", tX * tY)
		}
		Set tX = $DOUBLE(tX), tY = $DOUBLE(tY)
		Quit:pOp="+" ..Encode("float", tX + tY)
		Quit:pOp="-" ..Encode("float", tX - tY)
		Quit ..Encode("float", tX * tY)
	}
	If (pOp = "/") || (pOp = "%") {
		If tInt {
			If tY = 0 {
				Throw ##class(%Exception.General).%New("ArithmeticError", 5001, , "ArithmeticError: / by zero")
			}
			// \ truncates toward zero, as Java's integer division does; % takes the dividend's sign
			Set tQ = tX \ tY
			Quit:pOp="/" ..Encode("integer", tQ)
			Quit ..Encode("integer", tX - (tQ * tY))
		}
		Set tX = $DOUBLE(tX), tY = $DOUBLE(tY)
		If tY = 0 {
			Quit:(pOp="%")||(tX=0)||(("" _ tX)="NAN") ..Encode("float", $DOUBLE("NAN"))
			Set tNeg = ((tX < 0) '= ($Extract("" _ tY) = "-"))
			Quit ..Encode("float", $DOUBLE($Select(tNeg: "-INF", 1: "INF")))
		}
		Quit:pOp="/" ..Encode("float", tX / tY)
		Set tQ = tX / tY
		Set tQ = $Select(tQ < 0: 0 - ((0 - tQ) \ 1), 1: tQ \ 1)
		Quit ..Encode("float", tX - (tQ * tY))
	}
	Throw ##class(%Exception.General).%New("SyntaxError", 5001, , "SyntaxError: unknown operator " _ pOp)
}

/// Push value pV of kind pKind onto dynamic array pL; a list itself is spread when pSpread (openCypher's + of lists).
ClassMethod Push(pL As %DynamicArray, pKind As %String, pV As %RawString, pSpread As %Boolean = 0) [ Private ]
{
	If pSpread && (pKind = "list") {
		Set tIt = pV.%GetIterator()
		While tIt.%GetNext(.tI, .tE, .tT) {
			// a nested list or map takes no type argument (<ILLEGAL VALUE>): it is pushed as itself
			If $IsObject(tE) {
				Do pL.%Push(tE)
			} Else {
				Do pL.%Push(tE, tT)
			}
		}
		Quit
	}
	If pKind = "null" {
		Do pL.%Push("", "null")
	} ElseIf pKind = "boolean" {
		Do pL.%Push(pV, "boolean")
	} ElseIf pKind = "integer" {
		Do pL.%Push(+pV, "number")
	} ElseIf pKind = "float" {
		Set tS = ..FloatText(pV)
		If (tS = "NAN") || (tS = "INF") || (tS = "-INF") {
			Throw ##class(%Exception.General).%New("TypeError", 5001, , "a list or map holding NaN or an infinity cannot be stored")
		}
		Do pL.%Push(..FloatJson(pV), "number")
	} ElseIf pKind = "string" {
		Do pL.%Push(pV, "string")
	} Else {
		Do pL.%Push(pV)
	}
}

/// CY_TLIST_X: typed text list pAcc ("" for none yet) with typed text pE appended ("" a null element).
ClassMethod ListAdd(pAcc As %RawString, pE As %RawString) As %RawString
{
	Set tKA = ..Decode(pAcc, .tL)
	Set:tKA'="list" tL = ##class(%Library.DynamicArray).%New()
	Set tKE = ..Decode(pE, .tV)
	Do ..Push(tL, tKE, tV, 0)
	Quit ..Encode("list", tL)
}

/// Whether typed text pT has a mark (Decode reads unmarked text as a node's stored bytes).
ClassMethod Marked(pT As %RawString) As %Boolean [ CodeMode = expression ]
{
($Extract(pT) = $Char(1)) && ($Length(pT) > 1) && ("NDSJ" [ $Extract(pT, 2)) && ($ListBuild(pT) = $ListBuild(pT _ ""))
}

/// CY_PVAL_X: what a node SET stores in rdf_props.val for typed text pT (typed_kinds.node_stored): an integer or a
/// float as an IRIS number, a boolean 'true' / 'false', a list or map its JSON, a string its text ('' as $Char(0));
/// unmarked bytes as they are, so the value reads as it read; "" (no row) for null.
ClassMethod PVal(pT As %RawString) As %RawString
{
	Quit:pT="" ""
	Quit:'..Marked(pT) pT
	Set tK = ..Decode(pT, .tV)
	Quit:tK="null" ""
	Quit:tK="integer" +tV
	Quit:tK="float" $DOUBLE(tV)
	Quit:tK="boolean" $Select(tV: "true", 1: "false")
	Quit:(tK="list")||(tK="map") tV.%ToJSON()
	Quit:tV="" $Char(0)
	Quit tV
}

/// CY_PLETTER_X: the marker letter a node SET stores for typed text pT (typed_kinds.node_marker): "S" for a string
/// whose stored bytes 4.8.0 reads as another kind or value, else "".
ClassMethod PLetter(pT As %RawString) As %String
{
	Quit:(pT="")||('..Marked(pT)) ""
	Quit:$Extract(pT, 2)'="S" ""
	Set tV = $Extract(pT, 3, *)
	Quit:tV="" ""
	Quit:(tV="true")||(tV="false")||(tV=$Char(0))||($Extract(tV)=$Char(1)) "S"
	Quit:("[{" [ $Extract(tV))&&($Length(##class(Graph.KG.funcCYJSONLISTMAP).CYJSONLISTMAP(tV))>0) "S"
	Quit ""
}

/// The JSON a relationship leaf holds for typed text pT (typed_kinds.rel_stored).
ClassMethod LeafJson(pT As %RawString) As %String [ Private ]
{
	Set tK = ..Decode(pT, .tV)
	Quit:tK="float" ..FloatJson(tV)
	Quit:tK="integer" "" _ (+tV)
	Quit:tK="boolean" $Select(tV: "true", 1: "false")
	Quit:(tK="list")||(tK="map") tV.%ToJSON()
	Quit:tK="null" "null"
	Set tA = ##class(%Library.DynamicArray).%New()
	Do tA.%Push(tV, "string")
	Quit $Extract(tA.%ToJSON(), 2, *-1)
}

/// CY_QSET_X: relationship qualifiers JSON pJ with leaf pLf set to typed text pT as typed_kinds.rel_stored spells it,
/// in its place when pLf is there and last otherwise, or removed for null ("").
ClassMethod QSet(pJ As %RawString, pLf As %String, pT As %RawString) As %String
{
	If (pJ = "") || (pJ = $Char(0)) {
		Set tObj = ##class(%Library.DynamicObject).%New()
	} Else {
		Set tObj = ##class(%Library.DynamicObject).%FromJSON(pJ)
	}
	Set tNV = $Select(pT = "": "", 1: ..LeafJson(pT))
	Set tOut = "", tSep = "", tDone = 0, tIt = tObj.%GetIterator()
	While tIt.%GetNext(.tK, .tV) {
		If tK = pLf {
			Set tDone = 1
			Continue:tNV=""
		}
		Set tA = ##class(%Library.DynamicArray).%New()
		Do tA.%Push(tK)
		Set tOut = tOut _ tSep _ $Extract(tA.%ToJSON(), 2, *-1) _ ":" _ $Select(tK = pLf: tNV, 1: tObj.%Get(tK, , "json")), tSep = ","
	}
	If (tDone = 0) && (tNV '= "") {
		Set tA = ##class(%Library.DynamicArray).%New()
		Do tA.%Push(pLf)
		Set tOut = tOut _ tSep _ $Extract(tA.%ToJSON(), 2, *-1) _ ":" _ tNV
	}
	Quit "{" _ tOut _ "}"
}

/// CY_QWRITES_X: the writes map CY_QMERGE_T merges into the row's marker for leaf pLf set to typed text pT, its
/// letter as typed_kinds.rel_marker gives it ("F" for NaN or an infinity, "S" for a string 4.8.0 reads as another
/// kind), "" for none.
ClassMethod QWrites(pLf As %String, pT As %RawString) As %String
{
	Set tL = ""
	If pT '= "" {
		Set tK = ..Decode(pT, .tV)
		If tK = "float" {
			Set tS = ..FloatText(tV)
			Set:(tS="NAN")||(tS="INF")||(tS="-INF") tL = "F"
		} ElseIf tK = "string" {
			If (tV = "true") || (tV = "false") || (tV = $Char(0)) || ($Extract(tV) = $Char(1)) {
				Set tL = "S"
			} ElseIf ("[{" [ $Extract(tV)) && (tV '= "") && ($Length(##class(Graph.KG.funcCYJSONLISTMAP).CYJSONLISTMAP(tV)) > 0) {
				Set tL = "S"
			} ElseIf $Match(tV, "-{0,1}(0|[1-9][0-9]*)([.][0-9]+){0,1}") {
				Set tL = "S"
			}
		}
	}
	Set tO = ##class(%Library.DynamicObject).%New()
	Do tO.%Set(pLf, tL)
	Quit tO.%ToJSON()
}

}
