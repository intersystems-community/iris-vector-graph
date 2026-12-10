/// openCypher's comparison of two values for a typed namespace (spec 266 US3, FR-012, SC-002): the one definition the
/// SQL twin Graph_KG.CY_JCMP_T and the native executor's typed plans (Graph.KG.Cypher.Exec, "typed": 1) both call.
///
/// An operand is text with a type tag, as CY_JCMP takes it: "j" JSON text, "n" a number, "b" a boolean, "s" a string
/// ($Char(0) is ''), and "v" / "w" a stored value read by its bytes (an IRIS number is a number; under "v" 'true' and
/// 'false' are booleans; text starting [ or { is its JSON when it parses; anything else a string). Text starting
/// $Char(1) is marked, whatever the tag: $Char(1), a letter and the stored text; a marker letter as the tag marks the
/// text with it (a node row's val with its CY_PKIND_T). S is a string ($Char(0) the
/// one-character string), J, B, L, M JSON text, N, I a number, D, F a float (FloatText: nan, inf and -inf are NaN and
/// the infinities), Z null. "" is null.
///
/// Numbers compare by value whatever their kind (1 = 1.0, -0.0 = 0.0); NaN equals nothing and every ordering of it
/// against a number is false; strings by code point; false before true; lists element by element; maps only for
/// equality; values of two kinds are unequal and unordered; a null makes the answer null, unless another element pair
/// of a list or map is unequal. A duration is unmarked duration text (Graph_KG.CY_SORT_KEY's "k" key) under tag "s" (a
/// temporal value is its ISO text in SQL): against it, unmarked duration text equals it when months, days and
/// nanoseconds agree, any other string (a string marked S or JSON included, whatever it spells) is unequal, and nothing
/// orders. Strings with no duration under "s" on either side compare as strings. Two unmarked stored texts (tags "v",
/// "w"), one spelling a temporal value, compare as Graph_KG.CY_CMP compares them: by their sort keys, unequal and
/// unordered across temporal types, a duration equal by its fields and ordered against nothing.
/// A new class, so a 4.8.0 redeploy leaves it in place (FR-026).
Class Graph.KG.Cypher.TypedCmp Extends %RegisteredObject [ Final ]
{

/// pA pOp pB: 1, 0 or "" (null) for pOp =, <>, <, <=, >, >=; for pOp "c", the order character (< = > ? n, where ?
/// orders nothing and n is NaN against a number) followed by the equality character (T F ?).
ClassMethod Cmp(pA As %String, pTA As %String, pB As %String, pTB As %String, pOp As %String) As %String
{
	Set ka = ..Operand(pA, pTA, .x, .sa), kb = ..Operand(pB, pTB, .y, .sb), o = "?", e = "F"
	If (ka = "null") || (kb = "null") {
		Set e = "?"
	} ElseIf ka = kb {
		If ka = "number" {
			// a $DOUBLE ($ListBuild types 8 and 9) against a decimal: both as $DOUBLE, so a float parameter 0.95 equals
			// the $DOUBLE a float was stored as (IRIS compares a $DOUBLE with a decimal exactly)
			If ($Select($ListBuild(x) = $ListBuild(x _ ""): 1, 1: $ASCII($ListBuild(x), 2)) > 7) || ($Select($ListBuild(y) = $ListBuild(y _ ""): 1, 1: $ASCII($ListBuild(y), 2)) > 7) {
				Set x = $Double(x), y = $Double(y)
			}
			If (x '= x) || (y '= y) {
				Set o = "n"
			} Else {
				Set o = $Select(x < y: "<", x > y: ">", 1: "="), e = $Select(o = "=": "T", 1: "F")
			}
		} ElseIf ka = "boolean" {
			Set o = $Select(x < y: "<", x > y: ">", 1: "="), e = $Select(o = "=": "T", 1: "F")
		} ElseIf ka = "string" {
			// a duration (unmarked duration text under tag "s", a temporal value's ISO text): equal to unmarked duration
			// text with the same fields, unequal to any other string (marked S or JSON included), unordered
			Set kx = $Select(sa: "", 1: ##class(Graph.KG.Cypher.SortKey).Key(x, "x")), dx = ($Extract(kx) = "k")
			Set ky = $Select(sb: "", 1: ##class(Graph.KG.Cypher.SortKey).Key(y, "x")), dy = ($Extract(ky) = "k")
			// two unmarked stored texts, one of them a temporal value's text (a date, time, datetime or duration): no
			// marker tells it from a string that spells one, so both are read as 4.8.0's Graph_KG.CY_CMP read them, by
			// their sort keys' ranks: two ranks are unequal and unordered, two durations equal by their fields
			Set tw = ((pTA = "v") || (pTA = "w")) && ((pTB = "v") || (pTB = "w")) && (kx '= "") && (ky '= "")
			Set tw = tw && (("fghijk" [ $Extract(kx)) || ("fghijk" [ $Extract(ky)))
			If tw && ($Extract(kx) '= $Extract(ky)) {
				Set o = "?", e = "F"
			} ElseIf tw && dx {
				Set e = "T"
				For f = "months", "days", "nanoseconds" {
					Set:##class(Graph.KG.funcCYDURATIONFIELD).CYDURATIONFIELD(x, f)'=##class(Graph.KG.funcCYDURATIONFIELD).CYDURATIONFIELD(y, f) e = "F"
				}
			} ElseIf tw {
				Set o = $Select(kx = ky: "=", kx ] ky: ">", 1: "<"), e = $Select(o = "=": "T", 1: "F")
			} ElseIf (dx && (pTA = "s")) || (dy && (pTB = "s")) {
				If dx && dy {
					Set e = "T"
					For f = "months", "days", "nanoseconds" {
						Set:##class(Graph.KG.funcCYDURATIONFIELD).CYDURATIONFIELD(x, f)'=##class(Graph.KG.funcCYDURATIONFIELD).CYDURATIONFIELD(y, f) e = "F"
					}
				}
			} Else {
				Set o = $Select(x = y: "=", x ] y: ">", 1: "<"), e = $Select(o = "=": "T", 1: "F")
			}
		} ElseIf ka = "array" {
			Set n = x.%Size(), m = y.%Size(), o = "", e = $Select(n = m: "T", 1: "F")
			For k = 0:1:$Select(n < m: n, 1: m) - 1 {
				Set c = ..Cmp(x.%Get(k, , "json"), "j", y.%Get(k, , "json"), "j", "c")
				Set:(o="")&&($Extract(c)'="=") o = $Extract(c)
				If $Extract(c, 2) = "F" {
					Set e = "F"
				} ElseIf ($Extract(c, 2) = "?") && (e = "T") {
					Set e = "?"
				}
			}
			Set:o="" o = $Select(n < m: "<", n > m: ">", 1: "=")
		} ElseIf ka = "object" {
			Set n = 0, m = 0, e = "T", it = x.%GetIterator()
			While it.%GetNext(.k) {
				Set n = n + 1
				If 'y.%IsDefined(k) {
					Set e = "F"
				} Else {
					Set c = $Extract(..Cmp(x.%Get(k, , "json"), "j", y.%Get(k, , "json"), "j", "c"), 2)
					If c = "F" {
						Set e = "F"
					} ElseIf (c = "?") && (e = "T") {
						Set e = "?"
					}
				}
			}
			Set it = y.%GetIterator()
			While it.%GetNext(.k) { Set m = m + 1 }
			Set:n'=m e = "F"
		}
	}
	Quit:pOp="c" o_e
	Quit:pOp="=" $Select(e = "?": "", 1: e = "T")
	Quit:pOp="<>" $Select(e = "?": "", 1: e = "F")
	Quit:o="?" ""
	Quit:o="n" 0
	Quit $Case(pOp, "<": o = "<", "<=": o '= ">", ">": o = ">", : o '= "<")
}

/// The sort key of value pV of kind pK, the one Graph_KG.CY_SORT_T writes and the native executor's typed sort
/// (Exec.TKey) reads: Graph_KG.CY_SORT_KEY's ranks and value encodings. Text starting $Char(1) is marked, whatever
/// pK: $Char(1), a letter (S B I F L M Z, or a row reader's J N D) and the text, where an S of no text is the empty
/// string. A marker letter as pK marks text pV with it (a node row's val with its CY_PKIND_T); "v" reads a stored
/// value by its bytes, as Cmp's tag "v" does (string text that spells a number, at any magnitude, or 'NaN', is a string); any other pK
/// reads pV as CY_SORT_KEY does (a computed value). "" is null. A float's nan, inf and -inf (FloatText) are NaN and
/// the infinities. "d" is the DISTINCT key (Graph_KG.CY_SORT_T(x, 'd'), Exec.DistinctKey): "v"'s key, equal for two
/// values exactly when DISTINCT keeps them as one row, so text read as a time or datetime also keeps its spelling.
ClassMethod SortKey(pV As %String, pK As %String) As %String
{
	Set tD = (pK = "d")
	Set:tD pK = "v"
	// a marker letter as the kind: pV is a row's stored text with that marker (it may itself start with $Char(1))
	Set:(pV'="")&&($Length(pK)=1)&&("SNIDFZJBLM"[pK) pV = $Char(1)_pK_pV
	If $Extract(pV) = $Char(1) {
		Set pK = $Extract(pV, 2), pV = $Extract(pV, 3, *)
		Quit:(pK="S")&&(pV="") "l"
	}
	// a row reader's letters: J the JSON of a boolean, list or map, N an integer, D a float
	Set:pK="J" pK = $Select((pV = "true") || (pV = "false"): "B", $Extract(pV) = "[": "L", $Extract(pV) = "{": "M", 1: "")
	Set:pK="N" pK = "I"
	Set:pK="D" pK = "F"
	Quit:(pV="")||(pK="Z") "z"
	Quit:pK="S" "l"_pV
	// DISTINCT: a list keys each element by its kind (DListKey), a string element as the string
	If tD && ((pK = "L") || (pK = "v")) && ($Extract(pV) = "[") {
		Set tB = $Select((pV [ "NaN") || (pV [ "Infinity"): ..Bare(pV), 1: ""), tA = ""
		Try {
			Set tA = ##class(%Library.DynamicArray).%FromJSON($Select(tB '= "": tB, 1: pV))
		} Catch {
			Set tA = ""
		}
		Quit:$IsObject(tA) ..DListKey(tA)
	}
	// a list holding NaN or an infinity (Python's JSON spells them NaN, Infinity), which no IRIS JSON parse reads
	If ((pK = "L") || (pK = "v")) && ($Extract(pV) = "[") && ((pV [ "NaN") || (pV [ "Infinity")) {
		Set tB = ..Bare(pV)
		Quit:tB'="" ..BareKey(tB)
	}
	Quit:pK="B" "m"_(pV = "true")
	Quit:pK="M" "a"_pV
	Quit:pK="L" ##class(Graph.KG.Cypher.SortKey).Key(pV, "array")
	Quit:pK="I" ##class(Graph.KG.Cypher.SortKey).Key(pV, "number")
	// DISTINCT reads a float's text as its $DOUBLE, which a written float's bytes hold (SortKey.Key spells the two apart)
	Quit:pK="F" ##class(Graph.KG.Cypher.SortKey).Key($Select(tD || ($ZConvert(pV, "L") [ "n"): $Double(pV), 1: pV), "number")
	Quit:(pK="v")&&($ListBuild(pV) = $ListBuild(pV _ ""))&&($IsValidNum(pV)||(pV="NaN")||(pV?.1(1"-",1"+")1(1.N.1(1".".N),1"."1.N).1(1(1"E",1"e").1(1"+",1"-")1.N))) "l"_pV
	Set tKey = ##class(Graph.KG.Cypher.SortKey).Key(pV, "x")
	// DISTINCT: a time or datetime keys by its instant, and two spellings of one instant are two rows
	Quit:tD&&("fgij"[$Extract(tKey)) tKey_$Char(1)_pV
	Quit tKey
}

/// The kind of operand pV under tag pT (null, number, boolean, string, array, object) and, in pX, its value: a
/// number or boolean as an ObjectScript number, a string as its text, a list or map as a dynamic entity. pS is 1 for
/// a string that is one by its marker S or its JSON (never a duration).
ClassMethod Operand(pV As %String, pT As %String, Output pX, Output pS As %Boolean) As %String [ Private ]
{
	Set pX = "", pS = 0
	// a marker letter as the tag: pV is a row's stored text with that marker (CY_JCMP_T(val, CY_PKIND_T(...), ...))
	Set:(pV'="")&&($Length(pT)=1)&&("SNIDFZJBLM"[pT) pV = $Char(1)_pT_pV
	If $Extract(pV) = $Char(1) {
		Set tL = $Extract(pV, 2), pV = $Extract(pV, 3, *)
		Quit:tL="Z" "null"
		If tL = "S" { Set pX = pV, pS = 1  Quit "string" }
		Quit:"NI"[tL ..Number(pV, 0, .pX)
		Quit:"DF"[tL ..Number(pV, 1, .pX)
		Set tK = ..JSON(pV, .pX), pS = (tK = "string")
		Quit tK
	}
	Quit:pV="" "null"
	If pT = "j" {
		// a JSON string is a string (a parameter, a list element): never a duration
		Set tK = ..JSON(pV, .pX), pS = (tK = "string")
		Quit tK
	}
	Quit:pT="n" ..Number(pV, 0, .pX)
	If pT = "b" { Set pX = (pV = 1) || (pV = "true")  Quit "boolean" }
	If (pT = "v") || (pT = "w") {
		// an IRIS number ($ListBuild types 4 to 9: integers, decimals, $DOUBLE) says its kind
		Set tB = $Select($ListBuild(pV) = $ListBuild(pV _ ""): 1, 1: $ASCII($ListBuild(pV), 2))
		If (tB > 3) && (tB < 10) { Set pX = pV  Quit "number" }
		If (pT = "v") && ((pV = "true") || (pV = "false")) { Set pX = (pV = "true")  Quit "boolean" }
		If "[{"[$Extract(pV) {
			Set tK = ..JSON(pV, .pX, 1)
			Quit:tK'="" tK
		}
	}
	Set pX = $Select(pV = $Char(0): "", 1: pV)
	Quit "string"
}

/// A number's text pV as an ObjectScript number in pX: a float (pFloat) or a text with an exponent as a $DOUBLE, so
/// the text a $DOUBLE was stored as compares equal to the decimal a parameter spells (0.95).
ClassMethod Number(pV As %String, pFloat As %Boolean, Output pX) As %String [ Private ]
{
	Set pX = $Select(pFloat || ($ZConvert(pV, "L") [ "e") || ($ZConvert(pV, "L") [ "n"): $Double(pV), 1: +pV)
	Quit "number"
}

/// JSON text pV's kind and value; with pSoft, "" for text that is no JSON list or map (it is then a string).
ClassMethod JSON(pV As %String, Output pX, pSoft As %Boolean = 0) As %String [ Private ]
{
	Set pX = ""
	Try {
		Set tA = ##class(%Library.DynamicArray).%FromJSON("[" _ pV _ "]")
	} Catch {
		Set tA = ""
	}
	If '$IsObject(tA) && (pV '= "") && ("[{" [ $Extract(pV)) && ((pV [ "NaN") || (pV [ "Infinity")) {
		// a list or map holding NaN or an infinity, its JSON as Python spells it: each one as Bare's marked string
		Set tB = ..Bare(pV)
		If tB '= "" {
			Try {
				Set tA = ##class(%Library.DynamicArray).%FromJSON("[" _ tB _ "]")
			} Catch {
				Set tA = ""
			}
		}
	}
	If '$IsObject(tA) || (tA.%Size() '= 1) {
		Quit:pSoft ""
		Set pX = pV
		Quit "string"
	}
	Set tK = tA.%GetTypeOf(0)
	Quit:pSoft&&(tK'="array")&&(tK'="object") ""
	Set pX = tA.%Get(0)
	If (tK = "string") && ((pX = ($Char(1, 2) _ "NAN")) || (pX = ($Char(1, 2) _ "INF")) || (pX = ($Char(1, 2) _ "-INF"))) {
		// an element Bare marked: the float
		Set pX = $Double($Extract(pX, 3, *))
		Quit "number"
	}
	Quit:tK="boolean" "boolean"
	Quit:tK="number" ..Number(pX, 0, .pX)
	Quit:tK="null" "null"
	Quit tK
}

/// JSON text pV with each NaN, Infinity and -Infinity outside its strings (Python's spelling, which no IRIS JSON parse
/// reads) as the JSON string of $Char(1, 2) and NAN, INF or -INF, which JSON and SortKey read as that float; "" when
/// pV holds none. A stored string beginning $Char(1, 2) NAN reads as NaN inside such a list only.
ClassMethod Bare(pV As %String) As %String [ Private ]
{
	Set tOut = "", tIn = 0, tHit = 0, tI = 1, tL = $Length(pV)
	While tI <= tL {
		Set tC = $Extract(pV, tI)
		If tIn {
			If tC = "\" {
				Set tOut = tOut _ $Extract(pV, tI, tI + 1), tI = tI + 2
				Continue
			}
			Set:tC="""" tIn = 0
			Set tOut = tOut _ tC, tI = tI + 1
			Continue
		}
		If tC = """" {
			Set tIn = 1, tOut = tOut _ tC, tI = tI + 1
			Continue
		}
		Set tW = $Select($Extract(pV, tI, tI + 2) = "NaN": "NaN", $Extract(pV, tI, tI + 7) = "Infinity": "Infinity", $Extract(pV, tI, tI + 8) = "-Infinity": "-Infinity", 1: "")
		If tW '= "" {
			Set tOut = tOut _ """\u0001\u0002" _ $Case(tW, "NaN": "NAN", "Infinity": "INF", : "-INF") _ """"
			Set tI = tI + $Length(tW), tHit = 1
			Continue
		}
		Set tOut = tOut _ tC, tI = tI + 1
	}
	Quit $Select(tHit: tOut, 1: "")
}

/// The sort key of list JSON pB that Bare wrote: SortKey.Key's list key, each marked element the float it marks.
/// The DISTINCT key of list pA (SortKey kind "d"), one $ListBuild item an element: a string the string ("l" and its
/// text; Bare's NaN and infinity marks the floats), a number by its value (1 and 1.0 one key), a boolean, null, a
/// nested list its own key, a map its JSON text.
ClassMethod DListKey(pA As %DynamicArray) As %String [ Private ]
{
	Set tK = "d", tIt = pA.%GetIterator()
	While tIt.%GetNext(.tI, .tE, .tT) {
		If tT = "array" {
			Set tE = ..DListKey(tE)
		} ElseIf tT = "object" {
			Set tE = "a" _ tE.%ToJSON()
		} ElseIf tT = "boolean" {
			Set tE = "m" _ $Select(tE: 1, 1: 0)
		} ElseIf tT = "null" {
			Set tE = "z"
		} ElseIf tT = "string" {
			Set tE = $Select((tE = ($Char(1, 2) _ "NAN")) || (tE = ($Char(1, 2) _ "INF")) || (tE = ($Char(1, 2) _ "-INF")): ..SortKey($ZConvert($Extract(tE, 3, *), "L"), "F"), 1: "l" _ tE)
		} Else {
			Set tE = ..SortKey(tE, "I")
		}
		Set tK = tK _ $ListBuild(tE)
	}
	Quit tK
}

ClassMethod BareKey(pB As %String) As %String [ Private ]
{
	Set tA = ""
	Try {
		Set tA = ##class(%Library.DynamicArray).%FromJSON(pB)
	} Catch {
		Set tA = ""
	}
	Quit:'$IsObject(tA) ##class(Graph.KG.Cypher.SortKey).Key(pB, "x")
	Set tK = "d", tIt = tA.%GetIterator()
	While tIt.%GetNext(.tI, .tE, .tT) {
		If (tT = "string") && ((tE = ($Char(1, 2) _ "NAN")) || (tE = ($Char(1, 2) _ "INF")) || (tE = ($Char(1, 2) _ "-INF"))) {
			Set tK = tK _ ##class(Graph.KG.Cypher.SortKey).Key($Double($Extract(tE, 3, *)), "number") _ $Char(1)
			Continue
		}
		If tT = "array" {
			Set tK = tK _ ..BareKey(tE.%ToJSON()) _ $Char(1)
			Continue
		}
		If tT = "object" {
			Set tE = tE.%ToJSON()
		} ElseIf tT = "boolean" {
			Set tE = $Select(tE: 1, 1: 0)
		}
		Set tK = tK _ ##class(Graph.KG.Cypher.SortKey).Key(tE, $Select(tT = "string": "x", 1: tT)) _ $Char(1)
	}
	Quit tK
}

/// Whether pV is text, at any length and either width ('' too): false for an integer, a decimal and a $DOUBLE, which
/// concatenation turns into their text. The second byte of $ListBuild(pV) is its type only while the item's header
/// is one byte; a string of 255+ bytes has a longer header, whose second byte is its length. Hot paths inline this
/// text (iris_vector_graph.typed_kinds.TEXT_OS; tests/unit/test_266_listbuild_probe.py holds each copy to it).
ClassMethod IsText(pV As %RawString) As %Boolean [ CodeMode = expression ]
{
($ListBuild(pV) = $ListBuild(pV _ ""))
}

/// The $ListBuild type of pV: 1 for text (IsText), else a number's type byte (4 and 5 an integer, 6 and 7 a decimal,
/// 8 and 9 a $DOUBLE), which a number's one-byte header always holds (typed_kinds.LB_TYPE_OS).
ClassMethod LBType(pV As %RawString) As %Integer [ CodeMode = expression ]
{
$Select($ListBuild(pV) = $ListBuild(pV _ ""): 1, 1: $ASCII($ListBuild(pV), 2))
}

}
