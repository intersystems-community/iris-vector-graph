/// Spec 266: the type markers of stored property values, beside the tables (data-model.md, "Markers").
///
/// A value's bytes say its kind for almost every value (an IRIS integer, a $DOUBLE, a JSON number spelled with a
/// point). A marker is kept only for a value whose kind differs from what its bytes read as, keyed by the row's
/// natural key, never by row id:
///
///     ^IVG.PropType(graph_id, s, key)              = kind letter
///     ^IVG.QualType(graph_id, s, p, o_id, ekey)     = $ListBuild(leaf, kind, leaf, kind, ...), sorted by leaf
///
/// Kind letters: Z null, B boolean, I integer, F float, S string, L list, M map. Every subscript that is NULL or ''
/// (a class method gets "" for SQL NULL and $Char(0) for SQL '') is stored as $Char(0), so the default graph and a
/// NULL ekey are one subscript each, and no caller ever subscripts a column itself.
///
/// The AFTER UPDATE and AFTER DELETE triggers on rdf_props and rdf_edges (GraphSchema.TYPED_TRIGGERS) call the After*
/// methods, so any statement that touches a row, from any IVG release or any SQL caller, takes its marker away; only
/// %NOTRIGGER skips them. A typed UPDATE stages the row's marker first (StageProp, StageQual, from the SET expression
/// of the statement, per row); the AFTER UPDATE trigger moves the staged marker into place when the row's new bytes
/// are the staged ones. Inside a transaction (every statement IRIS runs in its default commit mode) the stage is a
/// journaled node of ^IVG.TypedStage($Job), so a statement that fails rolls its stage back with its row; outside
/// one (commit mode NONE) it is process-private (^||IVG.Stage). Flush kills both; the engine calls it after every
/// typed statement.
///
/// Pure ObjectScript (AGENTS.md hard rule 2): called from SQL functions, triggers and the Native API.
Class Graph.KG.TypedStore [ Abstract ]
{

/// The kind letters a marker may hold.
Parameter KINDS = "ZBIFSLM";

/// The text CheckDeployed raises, which the Python side maps to IVGSchemaError.
Parameter NOTDEPLOYED = "ivg_typed_classes_not_deployed: run initialize_schema()";

/// The subscript a column value is stored under: NULL or '' ("" or $Char(0)) is $Char(0).
ClassMethod Sub(pVal As %RawString = "") As %RawString [ CodeMode = expression ]
{
$Select((pVal = "") || (pVal = $Char(0)): $Char(0), 1: pVal)
}

/// Throws unless pKind is one kind letter.
ClassMethod RequireKind(pKind As %String) [ Private ]
{
	If ($Length(pKind) '= 1) || (..#KINDS '[ pKind) {
		Throw ##class(%Exception.General).%New("IVGTypedKind", 5001, , "not a kind letter (one of " _ ..#KINDS _ "): " _ pKind)
	}
}


/// Mark (pGraph, pS, pKey) as kind pKind; "" kills the marker. Answers 1.
ClassMethod SetProp(pGraph As %RawString = "", pS As %RawString = "", pKey As %RawString = "", pKind As %String = "") As %Integer
{
	If pKind = "" {
		Quit ..KillProp(pGraph, pS, pKey)
	}
	Do ..RequireKind(pKind)
	Set ^IVG.PropType(..Sub(pGraph), ..Sub(pS), ..Sub(pKey)) = pKind
	Quit 1
}

/// The kind letter of (pGraph, pS, pKey)'s marker, "" when it has none.
ClassMethod GetProp(pGraph As %RawString = "", pS As %RawString = "", pKey As %RawString = "") As %String [ CodeMode = expression ]
{
$Get(^IVG.PropType(..Sub(pGraph), ..Sub(pS), ..Sub(pKey)))
}

/// Kill (pGraph, pS, pKey)'s marker. Answers 1.
ClassMethod KillProp(pGraph As %RawString = "", pS As %RawString = "", pKey As %RawString = "") As %Integer
{
	Set tG = ..Sub(pGraph), tS = ..Sub(pS), tK = ..Sub(pKey)
	If $Data(^IVG.PropType(tG, tS, tK)) {
		Kill ^IVG.PropType(tG, tS, tK)
	}
	Quit 1
}

/// Kill the markers of the node keys in pJson, a JSON array of [s, key] pairs, in pGraph; answers how many there were.
/// For a writer that inserts rows without the triggers (BulkLoader's %NOTRIGGER insert).
ClassMethod KillPropKeys(pGraph As %RawString = "", pJson As %String = "") As %Integer
{
	Set tN = 0, tG = ..Sub(pGraph)
	Quit:'$Data(^IVG.PropType(tG)) 0
	Set tIt = ##class(%DynamicArray).%FromJSON(pJson).%GetIterator()
	While tIt.%GetNext(, .tPair) {
		Set tS = ..Sub(tPair.%Get(0)), tK = ..Sub(tPair.%Get(1))
		If $Data(^IVG.PropType(tG, tS, tK)) {
			Kill ^IVG.PropType(tG, tS, tK)
			Set tN = tN + 1
		}
	}
	Quit tN
}

/// Set or kill the markers of the node keys in pJson, a JSON array of [s, key, kind] triples, in pGraph (kind "" kills);
/// answers how many it set. For a bulk writer that inserts its rows first and marks them after (BulkLoader.load_nodes).
ClassMethod SetPropKeys(pGraph As %RawString = "", pJson As %String = "") As %Integer
{
	Set tN = 0
	Set tIt = ##class(%DynamicArray).%FromJSON(pJson).%GetIterator()
	While tIt.%GetNext(, .tRow) {
		Set tKind = tRow.%Get(2)
		Do ..SetProp(pGraph, tRow.%Get(0), tRow.%Get(1), tKind)
		Set:tKind'="" tN = tN + 1
	}
	Quit tN
}

/// Whether this namespace stores typed values: ^IVG.Typed("on"), which initialize_schema() sets (MarkTyped).
ClassMethod On() As %Integer [ CodeMode = expression ]
{
$Get(^IVG.Typed("on")) = 1
}

/// The marker a node string pText is stored with: "S" when 4.8.0 reads its bytes as another kind or value ('true',
/// 'false', the one-character $Char(0), JSON list or map text) or it begins with $Char(1); "" otherwise. The
/// ObjectScript writers' copy of iris_vector_graph.typed_kinds.node_marker for a string.
ClassMethod NodeMarker(pText As %RawString = "") As %String
{
	Quit:pText="" ""
	Quit:($Extract(pText)=$Char(1))||(pText="true")||(pText="false")||(pText=$Char(0)) "S"
	Set tEnds = $Extract(pText) _ $Extract(pText, *)
	Quit:($Length(pText)<2)||((tEnds'="[]")&&(tEnds'="{}")) ""
	Set tMark = ""
	Try {
		Set tObj = ##class(%DynamicAbstractObject).%FromJSON(pText)
		Set:$IsObject(tObj) tMark = "S"
	} Catch tEx {
		Set tMark = ""
	}
	Quit tMark
}


/// The marker pOverrides as a $ListBuild of (leaf, kind) pairs sorted by leaf; pOverrides is that $ListBuild in any
/// order, or a JSON object {"leaf": "kind", ...}. "" (or an empty object) is no marker. Throws on any other shape.
ClassMethod Overrides(pOverrides As %RawString = "") As %RawString
{
	If (pOverrides = "") || (pOverrides = $Char(0)) {
		Quit ""
	}
	If $Extract(pOverrides) = "{" {
		Try {
			Set tObj = ##class(%DynamicObject).%FromJSON(pOverrides)
		} Catch {
			Set tObj = ""
		}
		If $IsObject(tObj) {
			Set tIt = tObj.%GetIterator()
			While tIt.%GetNext(.tLeaf, .tKind) {
				Do ..RequireKind(tKind)
				Set tPairs(..Sub(tLeaf)) = tKind
			}
			Return ..Sorted(.tPairs)
		}
	}
	If '$ListValid(pOverrides) || ($ListLength(pOverrides) # 2) {
		Throw ##class(%Exception.General).%New("IVGTypedOverrides", 5001, , "a relationship marker is a $ListBuild of (leaf, kind) pairs or a JSON object of them")
	}
	Set tPtr = 0
	While $ListNext(pOverrides, tPtr, tLeaf) {
		If '$ListNext(pOverrides, tPtr, tKind) {
			Quit
		}
		Do ..RequireKind(tKind)
		Set tPairs(..Sub(tLeaf)) = tKind
	}
	Quit ..Sorted(.tPairs)
}

ClassMethod Sorted(ByRef pPairs) As %RawString [ Private ]
{
	Set tList = "", tLeaf = ""
	For {
		Set tLeaf = $Order(pPairs(tLeaf))
		Quit:tLeaf=""
		Set tList = tList _ $ListBuild(tLeaf, pPairs(tLeaf))
	}
	Quit tList
}

/// Mark the row (pGraph, pS, pP, pO, pEkey) with pOverrides (see Overrides); no overrides kill the marker. Answers 1.
ClassMethod SetQual(pGraph As %RawString = "", pS As %RawString = "", pP As %RawString = "", pO As %RawString = "", pEkey As %RawString = "", pOverrides As %RawString = "") As %Integer
{
	Set tList = ..Overrides(pOverrides)
	If tList = "" {
		Quit ..KillQual(pGraph, pS, pP, pO, pEkey)
	}
	Set ^IVG.QualType(..Sub(pGraph), ..Sub(pS), ..Sub(pP), ..Sub(pO), ..Sub(pEkey)) = tList
	Quit 1
}

/// SetQual with pJson, a JSON object {"leaf": "kind", ...} (a $ListBuild is awkward to build in SQL).
ClassMethod SetQualJson(pGraph As %RawString = "", pS As %RawString = "", pP As %RawString = "", pO As %RawString = "", pEkey As %RawString = "", pJson As %String = "") As %Integer
{
	If (pJson '= "") && ($Extract(pJson) '= "{") {
		Throw ##class(%Exception.General).%New("IVGTypedOverrides", 5001, , "SetQualJson takes a JSON object {""leaf"": ""kind""}")
	}
	Quit ..SetQual(pGraph, pS, pP, pO, pEkey, pJson)
}

/// SetQual for each row of pJson, a JSON array of [s, p, o_id, ekey, {"leaf": "kind", ...}], in pGraph; answers how
/// many rows it marked. For a bulk writer that inserts its rows first and marks them after (BulkLoader.load_edges).
ClassMethod SetQualKeys(pGraph As %RawString = "", pJson As %String = "") As %Integer
{
	Set tN = 0
	Set tIt = ##class(%DynamicArray).%FromJSON(pJson).%GetIterator()
	While tIt.%GetNext(, .tRow) {
		Set tMarks = tRow.%Get(4)
		Set tOverrides = $Select($IsObject(tMarks): tMarks.%ToJSON(), 1: "")
		Do ..SetQual(pGraph, tRow.%Get(0), tRow.%Get(1), tRow.%Get(2), tRow.%Get(3), tOverrides)
		Set:tOverrides'="" tN = tN + 1
	}
	Quit tN
}

/// Kill the markers at the natural keys a bulk load inserted, answering how many there were: pJson is [[s, key], ...]
/// for pStore "props" (KillPropKeys), [[s, p, o_id, ekey], ...] for "edges" (KillQualKeys). Throws for another store.
/// SQL callers reach it through the IVG Schema's Kill_Stale_Markers, which checks their INSERT first.
ClassMethod KillStaleMarkers(pStore As %String = "", pGraph As %RawString = "", pJson As %String = "") As %Integer
{
	Quit:pStore="props" ..KillPropKeys(pGraph, pJson)
	Quit:pStore="edges" ..KillQualKeys(pGraph, pJson)
	Throw ##class(%Exception.General).%New("IVGTypedStore", 5001, , "type markers: the store is props or edges, not "_pStore)
}

/// Set the markers of the values a bulk load inserted, answering how many it set: pJson is [[s, key, kind], ...] for
/// pStore "props" (SetPropKeys, only where the namespace stores typed values, On), [[s, p, o_id, ekey, {"leaf":
/// "kind"}], ...] for "edges" (SetQualKeys). Throws for another store. SQL callers reach it through Set_Markers.
ClassMethod SetMarkers(pStore As %String = "", pGraph As %RawString = "", pJson As %String = "") As %Integer
{
	If pStore = "props" {
		Quit:'..On() 0
		Quit ..SetPropKeys(pGraph, pJson)
	}
	Quit:pStore="edges" ..SetQualKeys(pGraph, pJson)
	Throw ##class(%Exception.General).%New("IVGTypedStore", 5001, , "type markers: the store is props or edges, not "_pStore)
}

/// The row's marker, $ListBuild(leaf, kind, ...) sorted by leaf, "" when it has none.
ClassMethod GetQual(pGraph As %RawString = "", pS As %RawString = "", pP As %RawString = "", pO As %RawString = "", pEkey As %RawString = "") As %RawString [ CodeMode = expression ]
{
$Get(^IVG.QualType(..Sub(pGraph), ..Sub(pS), ..Sub(pP), ..Sub(pO), ..Sub(pEkey)))
}

/// The kind letter the row's marker gives leaf pLeaf, "" when none.
ClassMethod GetQualLeaf(pGraph As %RawString = "", pS As %RawString = "", pP As %RawString = "", pO As %RawString = "", pEkey As %RawString = "", pLeaf As %RawString = "") As %String
{
	Set tList = $Get(^IVG.QualType(..Sub(pGraph), ..Sub(pS), ..Sub(pP), ..Sub(pO), ..Sub(pEkey)))
	Quit:tList="" ""
	Set tWant = ..Sub(pLeaf), tPtr = 0
	While $ListNext(tList, tPtr, tLeaf) {
		If '$ListNext(tList, tPtr, tKind) {
			Quit
		}
		If tLeaf = tWant {
			Return tKind
		}
	}
	Quit ""
}

/// The kind letters the markers of every row of (graph, s, p, o) give its leaves, whatever its ekey, as a JSON
/// object {"leaf": "kind", ...}; "{}" when it has none (ledger verify, replay.read_canonical).
ClassMethod QualKindsJson(pGraph As %RawString = "", pS As %RawString = "", pP As %RawString = "", pO As %RawString = "") As %String
{
	Set tG = ..Sub(pGraph), tS = ..Sub(pS), tP = ..Sub(pP), tO = ..Sub(pO)
	Set tOut = {}, tE = ""
	For {
		Set tE = $Order(^IVG.QualType(tG, tS, tP, tO, tE), 1, tList)
		Quit:tE=""
		Set tPtr = 0
		While $ListNext(tList, tPtr, tLeaf) {
			Quit:'$ListNext(tList, tPtr, tKind)
			Do tOut.%Set($Select(tLeaf=$Char(0): "", 1: tLeaf), tKind)
		}
	}
	Quit tOut.%ToJSON()
}

/// Kill the row's marker. Answers 1.
ClassMethod KillQual(pGraph As %RawString = "", pS As %RawString = "", pP As %RawString = "", pO As %RawString = "", pEkey As %RawString = "") As %Integer
{
	Set tG = ..Sub(pGraph), tS = ..Sub(pS), tP = ..Sub(pP), tO = ..Sub(pO), tE = ..Sub(pEkey)
	If $Data(^IVG.QualType(tG, tS, tP, tO, tE)) {
		Kill ^IVG.QualType(tG, tS, tP, tO, tE)
	}
	Quit 1
}

/// Kill the markers of the rows in pJson, a JSON array of [s, p, o_id, ekey], in pGraph; answers how many there were.
ClassMethod KillQualKeys(pGraph As %RawString = "", pJson As %String = "") As %Integer
{
	Set tN = 0, tG = ..Sub(pGraph)
	Quit:'$Data(^IVG.QualType(tG)) 0
	Set tIt = ##class(%DynamicArray).%FromJSON(pJson).%GetIterator()
	While tIt.%GetNext(, .tRow) {
		Set tS = ..Sub(tRow.%Get(0)), tP = ..Sub(tRow.%Get(1)), tO = ..Sub(tRow.%Get(2)), tE = ..Sub(tRow.%Get(3))
		If $Data(^IVG.QualType(tG, tS, tP, tO, tE)) {
			Kill ^IVG.QualType(tG, tS, tP, tO, tE)
			Set tN = tN + 1
		}
	}
	Quit tN
}


/// Kill every node and relationship marker of graph pGraph. Answers 1.
ClassMethod KillGraph(pGraph As %RawString = "") As %Integer
{
	Set tG = ..Sub(pGraph)
	Kill ^IVG.PropType(tG), ^IVG.QualType(tG)
	Quit 1
}

/// Kill every marker of the namespace (an emptied table: TRUNCATE skips the triggers). Answers 1.
ClassMethod KillAll() As %Integer
{
	Kill ^IVG.PropType, ^IVG.QualType, ^IVG.EdgePropType
	Quit 1
}


/// The stage node of a key: journaled (^IVG.TypedStage, rolled back with a failed statement) inside a transaction,
/// process-private outside one.
ClassMethod StageRef(pStore As %String) As %String [ CodeMode = expression, Private ]
{
$Select($TLevel > 0: $Name(^IVG.TypedStage($Job, pStore)), 1: $Name(^||IVG.Stage(pStore)))
}

/// Stage a node marker for the typed UPDATE of row (pGraph, pS, pKey) writing pVal: the AFTER UPDATE trigger moves it
/// into place when the row's new val is pVal. pKind "" stages "no marker". Call it from the statement's SET
/// expression, before the row is filed. Answers 1.
ClassMethod StageProp(pGraph As %RawString = "", pS As %RawString = "", pKey As %RawString = "", pKind As %String = "", pVal As %RawString = "") As %Integer
{
	If pKind '= "" {
		Do ..RequireKind(pKind)
	}
	Set tRef = ..StageRef("p")
	Set @tRef@(..Sub(pGraph), ..Sub(pS), ..Sub(pKey)) = $ListBuild(pKind, pVal)
	Quit 1
}

/// Stage a relationship marker (pOverrides, see Overrides) for the typed UPDATE of its row writing pQuals.
ClassMethod StageQual(pGraph As %RawString = "", pS As %RawString = "", pP As %RawString = "", pO As %RawString = "", pEkey As %RawString = "", pOverrides As %RawString = "", pQuals As %RawString = "") As %Integer
{
	Set tList = ..Overrides(pOverrides)
	Set tRef = ..StageRef("q")
	Set @tRef@(..Sub(pGraph), ..Sub(pS), ..Sub(pP), ..Sub(pO), ..Sub(pEkey)) = $ListBuild(tList, pQuals)
	Quit 1
}

/// Kill every stage of this process. Answers 1.
ClassMethod Flush() As %Integer
{
	Kill ^||IVG.Stage
	If $Data(^IVG.TypedStage($Job)) {
		Kill ^IVG.TypedStage($Job)
	}
	Quit 1
}

/// 1 when this process holds a stage (for tests and checks).
ClassMethod Staged() As %Integer [ CodeMode = expression ]
{
($Data(^||IVG.Stage) > 0) || ($Data(^IVG.TypedStage($Job)) > 0)
}

/// Take the stage of a key out of both places: $ListBuild(marker, bytes) when one was there, else "".
ClassMethod Unstage(pStore As %String, pG, pS, pA, pB = "", pC = "") As %RawString [ Private ]
{
	Set tStage = ""
	If pStore = "p" {
		If $Data(^||IVG.Stage("p", pG, pS, pA), tStage) {
			Kill ^||IVG.Stage("p", pG, pS, pA)
		}
		If $Data(^IVG.TypedStage($Job, "p", pG, pS, pA), tStage) {
			Kill ^IVG.TypedStage($Job, "p", pG, pS, pA)
		}
	} Else {
		If $Data(^||IVG.Stage("q", pG, pS, pA, pB, pC), tStage) {
			Kill ^||IVG.Stage("q", pG, pS, pA, pB, pC)
		}
		If $Data(^IVG.TypedStage($Job, "q", pG, pS, pA, pB, pC), tStage) {
			Kill ^IVG.TypedStage($Job, "q", pG, pS, pA, pB, pC)
		}
	}
	Quit tStage
}


/// rdf_props AFTER UPDATE: kill the old key's marker and any at the new key, then move a stage for the new key into
/// place when the row's new val is the staged one.
ClassMethod AfterUpdateProp(pOG As %RawString = "", pOS As %RawString = "", pOK As %RawString = "", pNG As %RawString = "", pNS As %RawString = "", pNK As %RawString = "", pNVal As %RawString = "")
{
	Set tOG = ..Sub(pOG), tOS = ..Sub(pOS), tOK = ..Sub(pOK)
	Set tNG = ..Sub(pNG), tNS = ..Sub(pNS), tNK = ..Sub(pNK)
	If $Data(^IVG.PropType(tOG, tOS, tOK)) {
		Kill ^IVG.PropType(tOG, tOS, tOK)
	}
	If $Data(^IVG.PropType(tNG, tNS, tNK)) {
		Kill ^IVG.PropType(tNG, tNS, tNK)
	}
	If '..Staged() {
		Quit
	}
	Set tStage = ..Unstage("p", tNG, tNS, tNK)
	If ($ListGet(tStage, 1) '= "") && ($ListGet(tStage, 2) = pNVal) {
		Set ^IVG.PropType(tNG, tNS, tNK) = $ListGet(tStage, 1)
	}
}

/// rdf_props AFTER DELETE: kill the row's marker and any stage for it.
ClassMethod AfterDeleteProp(pG As %RawString = "", pS As %RawString = "", pK As %RawString = "")
{
	Set tG = ..Sub(pG), tS = ..Sub(pS), tK = ..Sub(pK)
	If $Data(^IVG.PropType(tG, tS, tK)) {
		Kill ^IVG.PropType(tG, tS, tK)
	}
	If ..Staged() {
		Do ..Unstage("p", tG, tS, tK)
	}
}

/// rdf_edges AFTER UPDATE: as AfterUpdateProp, for the row's relationship marker and its new qualifiers.
ClassMethod AfterUpdateQual(pOG As %RawString = "", pOS As %RawString = "", pOP As %RawString = "", pOO As %RawString = "", pOE As %RawString = "", pNG As %RawString = "", pNS As %RawString = "", pNP As %RawString = "", pNO As %RawString = "", pNE As %RawString = "", pNQuals As %RawString = "")
{
	Set tOG = ..Sub(pOG), tOS = ..Sub(pOS), tOP = ..Sub(pOP), tOO = ..Sub(pOO), tOE = ..Sub(pOE)
	Set tNG = ..Sub(pNG), tNS = ..Sub(pNS), tNP = ..Sub(pNP), tNO = ..Sub(pNO), tNE = ..Sub(pNE)
	If $Data(^IVG.QualType(tOG, tOS, tOP, tOO, tOE)) {
		Kill ^IVG.QualType(tOG, tOS, tOP, tOO, tOE)
	}
	If $Data(^IVG.QualType(tNG, tNS, tNP, tNO, tNE)) {
		Kill ^IVG.QualType(tNG, tNS, tNP, tNO, tNE)
	}
	If '..Staged() {
		Quit
	}
	Set tStage = ..Unstage("q", tNG, tNS, tNP, tNO, tNE)
	If ($ListGet(tStage, 1) '= "") && ($ListGet(tStage, 2) = pNQuals) {
		Set ^IVG.QualType(tNG, tNS, tNP, tNO, tNE) = $ListGet(tStage, 1)
	}
}

/// rdf_edges AFTER DELETE: kill the row's marker and any stage for it.
ClassMethod AfterDeleteQual(pG As %RawString = "", pS As %RawString = "", pP As %RawString = "", pO As %RawString = "", pE As %RawString = "")
{
	Set tG = ..Sub(pG), tS = ..Sub(pS), tP = ..Sub(pP), tO = ..Sub(pO), tE = ..Sub(pE)
	If $Data(^IVG.QualType(tG, tS, tP, tO, tE)) {
		Kill ^IVG.QualType(tG, tS, tP, tO, tE)
	}
	If ..Staged() {
		Do ..Unstage("q", tG, tS, tP, tO, tE)
	}
}


/// 1 when initialize_schema() turned typed storage on with the classes now deployed: ^IVG.Typed("on") and the
/// fingerprint it recorded equal to the deploy's (a 4.8.0 initialize_schema() reinstalls its own classes and records
/// their fingerprint, and leaves this class in place).
ClassMethod Deployed() As %Integer [ CodeMode = expression ]
{
($Get(^IVG.Typed("on")) = 1) && ($Get(^IVG.Typed("fingerprint")) = $Get(^IVG.Deploy("fingerprint")))
}

/// Throws NOTDEPLOYED (as SQLCODE -400) unless Deployed(). A typed write calls it first.
ClassMethod CheckDeployed()
{
	If '..Deployed() {
		Throw ##class(%Exception.SQL).CreateFromSQLCODE(-400, ..#NOTDEPLOYED)
	}
}

/// Turn typed storage on for the classes now deployed (initialize_schema(), after the deploy and the triggers).
ClassMethod MarkTyped() As %Integer
{
	Set ^IVG.Typed("fingerprint") = $Get(^IVG.Deploy("fingerprint"))
	Set ^IVG.Typed("on") = 1
	Quit 1
}

}
