/// The native Cypher executor (spec 253): runs a plan from iris_vector_graph.cypher.native_plan in one call, next to
/// the data, and keeps the rows for the caller to read in pages.
///
/// Rows live in ^||IVG.CypherOut(tag, n) as JSON arrays, one per row: a result is never one string, which stops at
/// about 3.6 MB (FR-015). Python reads them with ReadPage and frees them with Drop. Any error is thrown to the caller,
/// which answers the query on the SQL path instead (FR-007).
///
/// A plan is either family A ({"family": "A", ...}, see RunA) or a list of plumbing-test operators: "range" (rows
/// [0] .. [n-1]) and "rows" (literal rows).
Class Graph.KG.Cypher.Exec Extends %RegisteredObject
{

/// The plan format this executor reads; iris_vector_graph.cypher.native_plan.PLAN_VERSION must equal it. A family A
/// plan of another version is refused, never run: a field this executor predates would be ignored, and a plan from an
/// older package lacks what this executor expects.
Parameter PLANVERSION = 3;

/// The engine asks this once before it runs any plan here.
ClassMethod PlanVersion() As %Integer
{
	Quit ..#PLANVERSION
}

/// When this class was compiled: part of the stamp of every plan compiled against it (Graph.KG.Cypher.Gen).
ClassMethod BuiltAt() As %String [ CodeMode = objectgenerator ]
{
	Do %code.WriteLine(" Quit """_$ZDateTime($ZTimestamp, 3, 1, 6)_"""")
	Quit $$$OK
}

/// Run pPlan (JSON) with pParams (JSON object); returns Head's {"tag", "count"[, "rows"]}.
ClassMethod Run(pPlan As %String, pParams As %String = "{}") As %String
{
	Set tPlan = ##class(%Library.DynamicObject).%FromJSON(pPlan)
	Set tTag = $Increment(^||IVG.CypherOut)
	Kill ^||IVG.CypherOut(tTag)
	Set tCount = 0
	If tPlan.%Get("family") = "A" {
		If tPlan.%Get("v") '= ..#PLANVERSION {
			$$$ThrowStatus($$$ERROR($$$GeneralError, "plan version "_tPlan.%Get("v")_", executor "_..#PLANVERSION_": redeploy the classes"))
		}
		Do ##class(Graph.KG.Cypher.Props).Begin()
		Try {
			Set tCount = ..RunA(tPlan, tTag, .tWorkers, , , , .tAnchor)
		} Catch tEx {
			Do ##class(Graph.KG.Cypher.Props).End()
			Kill ^||IVG.CypherOut(tTag)
			Throw tEx
		}
		Do ##class(Graph.KG.Cypher.Props).End()
		Quit ..Head(tTag, tCount, tWorkers, tAnchor)
	}
	Set tOps = tPlan.%Get("ops")
	Set tIter = tOps.%GetIterator()
	While tIter.%GetNext(.tI, .tOp) {
		Set tOpName = tOp.%Get("op")
		If tOpName = "range" {
			For tJ = 0:1:(tOp.%Get("n") - 1) {
				Set ^||IVG.CypherOut(tTag, $Increment(tCount)) = "["_tJ_"]"
			}
		} ElseIf tOpName = "rows" {
			Set tRowIter = tOp.%Get("rows").%GetIterator()
			While tRowIter.%GetNext(.tK, .tRow) {
				Set ^||IVG.CypherOut(tTag, $Increment(tCount)) = tRow.%ToJSON()
			}
		} Else {
			Kill ^||IVG.CypherOut(tTag)
			$$$ThrowStatus($$$ERROR($$$GeneralError, "Graph.KG.Cypher.Exec: unknown operator "_tOpName))
		}
	}
	Quit ..Head(tTag, tCount)
}

/// Run's answer: {"tag", "count"[, "workers"][, "anchor"]}, plus the rows themselves ("rows") when they fit one page, in which case the
/// result is already freed and the caller makes no further call.
ClassMethod Head(pTag As %Integer, pCount As %Integer, pWorkers As %Integer = 0, pAnchor As %String = "") As %String [ Private ]
{
	Set tHead = "{""tag"":"_pTag_",""count"":"_pCount_$Select(pWorkers: ",""workers"":"_pWorkers, 1: "")
	// the label a choice between alternative anchors settled on (Smallest)
	Set:pAnchor'="" tHead = tHead_",""anchor"":"""_$ZConvert(pAnchor, "O", "JSON")_""""
	If pCount <= 1000 {
		Set tHead = tHead_",""rows"":"_..ReadPage(pTag, 1, pCount)
		Kill ^||IVG.CypherOut(pTag)
	}
	Quit tHead_"}"
}

/// Families A and B (spec 253 T021, T031): a chain of hops from an anchor, at most one of them variable-length, and
/// either a projection or grouped aggregates. Returns the number of rows written under pTag.
///
/// The plan is compiled into local arrays once (pQ), so the walk's inner loops touch no %DynamicObject:
///   pQ("n", i, "labels") = $ListBuild(label, ...)      pQ("n", i, "props") = $ListBuild($ListBuild(key, value), ...)
///   pQ("n", i, "cmp") = $ListBuild($ListBuild(key, op, value), ...), the other comparisons (<> < <= > >=)
///   pQ("n", i, "lab") = the labels, defined only when they are node i's only checks
///   pQ("n", i, "id") = the node's id, defined only when the plan names it ({id: ..} or {node_id: ..})
///   pQ("h", k) = $ListBuild(from, to, dir, $ListBuild(type, ...), unique)   pQ("hops") = number of hops
///     (unique: another hop could match the same relationship, so the match keeps its relationships' identity)
///   pQ("mult") = whether parallel relationships each make a match (not under DISTINCT / count(DISTINCT))
///   pQ("acc") = whether an anchor's matches all fall in one group (plain counts keyed by the anchor alone)
///   pQ("h", k, "vl") = $ListBuild(min, max, types JSON), for a variable-length hop
///   pQ("ret") = $ListBuild($ListBuild(var, key), ...)  pQ("ord") = $ListBuild($ListBuild(var, key, desc), ...)
///     (key "__id": the node's id, its binding, which `x.node_id` reads; PLANVERSION 3)
///   pQ("agg") = whether the RETURN aggregates; then pQ("ret") is the grouping keys, pQ("kvars") the nodes they read,
///   pQ("aggs") = $ListBuild($ListBuild("count" | "count_distinct", var), ...)
///   pQ("cols") = $ListBuild($ListBuild("k" | "a", index), ...), the RETURN columns
///   pQ("ord") = $ListBuild($ListBuild(column, "", desc), ...)
/// pWorkers: how many worker processes ran the walk (Parallel), else 0. A worker runs RunA with pParts > 1 over every
/// pParts-th node, from position pPart, of the label scan, of the variable-length hop's ends or of the first hop's
/// neighbours (the plan's "split"), and exports its groups, or writes its rows (Out), to ^IRIS.Temp.IVG.Cypher(pShare).
ClassMethod RunA(pPlan As %DynamicObject, pTag As %Integer, Output pWorkers As %Integer, pPart As %Integer = 0, pParts As %Integer = 1, pShare As %String = "", Output pAnchor As %String) As %Integer [ Private ]
{
	Set tScoped = (pPlan.%GetTypeOf("graph") = "string")
	Set tGraph = $Select(tScoped: pPlan.%Get("graph"), 1: "")
	Set pWorkers = 0, (tLabel, pAnchor) = ..Smallest(pPlan, tScoped, tGraph)
	Do ..Compile(pPlan, .tQ)
	Set tAnchor = pPlan.%Get("anchor")
	Set tQ("limit") = $Select(pPlan.%GetTypeOf("limit") = "number": pPlan.%Get("limit"), 1: -1)
	Set tQ("ordered") = ($ListLength(tQ("ord")) > 0), tQ("distinct") = pPlan.%Get("distinct")
	Set tQ("count") = 0, tQ("seq") = 0, tQ("tag") = pTag
	// ORDER BY .. LIMIT k without DISTINCT: no row past the k-th in sort order is ever written, so whenever the sort tree
	// holds 2k + 64 rows (^||IVG.CypherTrimAt overrides that in this process only) TrimSorted cuts it back to k
	Set tQ("trimat") = 0
	If tQ("ordered") && (tQ("limit") >= 0) && 'tQ("distinct") {
		Set tQ("trimat") = $Get(^||IVG.CypherTrimAt, (2 * tQ("limit")) + 64), tQ("sfiled") = 0
		Set tQ("sdesc") = $List($List(tQ("ord"), 1), 3)
	}
	// a LIMIT without ORDER BY can end the walk early (an ordered query collects every row first): only then is the
	// count checked against it, per anchor and per neighbour
	Set (tMayFill, tQ("mayfill")) = 'tQ("ordered") && (tQ("limit") >= 0)
	// with no hop the anchor is the match: Walk would only Emit it, which adds 1 to accw
	Set tAcc0 = tQ("acc") && (tQ("hops") = 0)
	// the direct property reader's globals (Graph.KG.Cypher.Props, checked once by Begin), read inline by NodeOK's
	// comparisons and KeyValues: a call per property was most of a label scan's cost per node
	Set tQ("pd") = ($Get(^||IVG.CypherProps("run")) = 1)
	Set:tQ("pd") tQ("pdata") = ^||IVG.CypherProps("data"), tQ("pidx") = ^||IVG.CypherProps("index"), tQ("pslot") = ^||IVG.CypherProps("slot")
	Do ..CrossFilters(pPlan, .tQ, tAnchor)
	// a worker's share (Part): every pParts-th node of the label scan ("scan"), end of the variable-length hop ("vl")
	// or neighbour on the anchor's first fixed hop ("h1"); a worker's rows and groups go to the shared pShare
	Set tQ("split") = $Select(pParts > 1: pPlan.%Get("split"), 1: ""), tQ("part") = pPart, tQ("parts") = pParts
	Set tQ("share") = pShare
	// a scan's share as key ranges, where one graph key is scanned: Parallel cuts the label into 8 chunks a worker
	// (Bounds), and worker p reads chunks p, p + pParts, ... as (lo, hi], instead of the whole label for every pParts-th
	// member; dealt round robin, a run of busy anchors is shared out as the stride shared it. Otherwise one chunk, all.
	Set tQ("ranged") = (tQ("split") = "scan") && pPlan.%IsDefined("bounds"), tQ("chunks") = 1, tQ("chunk", 1) = $ListBuild("", "")
	If tQ("ranged") {
		Set tBd = pPlan.%Get("bounds"), tLast = tBd.%Size(), tQ("chunks") = 0
		For tC = pPart:pParts:tLast {
			Set tQ("chunk", $Increment(tQ("chunks"))) = $ListBuild($Select(tC = 0: "", 1: tBd.%Get(tC - 1)), $Select(tC = tLast: "", 1: tBd.%Get(tC)))
		}
	}
	// the node the shares are split on: no two workers bind it to the same node
	Set tQ("splitvar") = $Case(tQ("split"), "scan": tAnchor, "vl": $List(tQ("h", 1), 2), : "")
	// a walk of one hop or more compiled to a class of its own (spec 257), whose Walk1 replaces Walk from the first
	// hop; a worker runs in its coordinator's mode. A process that cannot record the shape (a role that may only
	// read the database, a read-only database) is interpreted: the read must not fail for the cache's sake
	Set tQ("genmode") = pPlan.%Get("genmode")
	Try {
		Set tGen = ##class(Graph.KG.Cypher.Gen).For(.tQ, tAnchor)
	} Catch tEx {
		// logged by the coordinator (a worker repeats its error), once a process for each kind of error
		Set tGen = ""
		If (pShare = "") && '$Data(^||IVG.CypherGenFailed(tEx.Name)) {
			Set ^||IVG.CypherGenFailed(tEx.Name) = 1
			Do ##class(%SYS.System).WriteToConsoleLog("IVG native plans not compiled in this process, interpreted instead: "_tEx.DisplayString(), 0, 1)
		}
	}
	// counted for the tests (spec 257): which runs walked compiled
	Do:tGen'="" $Increment(^||IVG.CypherCompiledRuns)
	// ^||IVG.CypherRun: the walk's scratch (candidates, distinct keys, the sort tree), killed before and after
	Kill ^||IVG.CypherRun
	Set tSpec = pPlan.%Get("nodes").%Get(tAnchor)
	If (tSpec.%Get("props").%Size() > 0) || tSpec.%IsDefined("id") {
		// an id or a property lookup: its few candidates are collected first (Anchors), then each is walked
		Do ..Anchors(tSpec, tScoped, tGraph)
		// with two anchors, one end may be reached from both, so in two workers' shares: their sets are not disjoint
		Set:$Order(^||IVG.CypherRun("cand", ""), -1)>1 tQ("splitvar") = ""
		Set tQ("vlcount") = ..LoneEndsCount(.tQ)
		If (pParts = 1) && ..ParallelWantedVL(pPlan, .tQ) {
			// the variable-length hop's ends are shared out among workers, each walking on from its share
			Set pWorkers = ..Parallel(pPlan, "", .tQ, "vl")
			Kill ^||IVG.CypherRun("cand")
		} ElseIf (pParts = 1) && ..ParallelWantedH1(pPlan, .tQ) {
			// the first hop's neighbours are shared out
			Set pWorkers = ..Parallel(pPlan, "", .tQ, "h1")
			Kill ^||IVG.CypherRun("cand")
		}
		Set tC = ""
		For {
			Set tC = $Order(^||IVG.CypherRun("cand", tC), 1, tCand)
			Quit:tC=""
			Quit:tMayFill&&(tQ("count")>=tQ("limit"))
			Set tKey = $List(tCand, 1), tGName = $List(tCand, 2), tS = $List(tCand, 3)
			Continue:'..NodeOK(.tQ, tAnchor, tKey, tGName, tS)
			Kill tB
			Set tB(tAnchor) = tS, tQ("accw") = 0
			If tAcc0 {
				Set tQ("accw") = 1
			} ElseIf tGen '= "" {
				Do $ClassMethod(tGen, "Walk1", .tQ, tKey, tGName, .tB)
			} Else {
				Do ..Walk(.tQ, 1, tKey, tGName, .tB, ",")
			}
			// every match of this anchor falls in one group: Emit summed them into tQ("accw"), grouped once here
			Do:tQ("acc")&&(tQ("accw")>0) ..Group(.tQ, tGName, .tB, tQ("accw"))
		}
	} Else {
		// a label scan reads the label's index in place, and a node with no check but labels is checked inline
		Set:tLabel="" tLabel = pPlan.%Get("scan_label")
		Set:tLabel="" tLabel = tSpec.%Get("labels").%Get(0)
		If (pParts = 1) && ..ParallelWanted(pPlan, .tQ, tScoped, tGraph, tLabel) {
			Set pWorkers = ..Parallel(pPlan, tLabel, .tQ, "scan")
		} Else {
			Set tLabOnly = $Data(tQ("n", tAnchor, "lab"), tLab), tStride = (tQ("split") = "scan") && 'tQ("ranged")
			// grouped counts of the scanned node alone (BI01's shape) are counted by ScanGroups' one loop
			Set tFast = tAcc0 && tQ("agg") && tQ("pd") && ($Get(tQ("n", tAnchor, "x")) = "") && (tQ("n", tAnchor, "props") = "")
			If tFast {
				For tJ = 1:1:$ListLength(tQ("aggs")) { Set:$List($List(tQ("aggs"), tJ), 1)'="count" tFast = 0 }
				// a node key makes every node its own group: nothing to count together
				For tJ = 1:1:$ListLength(tQ("ret")) { Set:($List($List(tQ("ret"), tJ), 1)'=tAnchor)||($List($List(tQ("ret"), tJ), 2)="__node") tFast = 0 }
			}
			Do ..GraphKeys(tScoped, tGraph, .tKeys)
			Set g = "", tPos = -1
			For {
				Set g = $Order(tKeys(g))
				Quit:g=""
				Set tGName = $Select(g = 0: "", 1: g)
				If tFast {
					Do ..ScanGroups(.tQ, tAnchor, g, tGName, tLabel, .tPos, pPart, pParts)
					Continue
				}
				For tCh = 1:1:tQ("chunks") {
					Quit:tMayFill&&(tQ("count")>=tQ("limit"))
					Set $ListBuild(tS, tHi) = tQ("chunk", tCh)
					For {
						Set tS = $Order(^KG("label", g, tLabel, tS))
						Quit:tS=""
						Quit:(tHi'="")&&(tS]]tHi)
						Quit:tMayFill&&(tQ("count")>=tQ("limit"))
						Set tPos = tPos + 1
						Continue:tStride&&((tPos#pParts)'=pPart)
						If tLabOnly {
							Set tOK = 1
							For tJ = 1:1:$ListLength(tLab) {
								If '$Data(^KG("label", g, $List(tLab, tJ), tS)) {
									Set tOK = 0
									Quit
								}
							}
							Continue:'tOK
						} Else {
							Continue:'..NodeOK(.tQ, tAnchor, g, tGName, tS, , tLabel)
						}
						Kill tB
						Set tB(tAnchor) = tS, tQ("accw") = 0
						If tAcc0 {
							Set tQ("accw") = 1
						} ElseIf tGen '= "" {
							Do $ClassMethod(tGen, "Walk1", .tQ, g, tGName, .tB)
						} Else {
							Do ..Walk(.tQ, 1, g, tGName, .tB, ",")
						}
						Do:tQ("acc")&&(tQ("accw")>0) ..Group(.tQ, tGName, .tB, tQ("accw"))
					}
				}
			}
		}
	}
	// a worker's compiled-walk count(DISTINCT) members, kept in the run's arrays, go where Export reads them; nothing
	// else reads them (EmitGroups reads the counts), so a run with no share leaves them (BI04: 75 ms to move them)
	Do:(pShare'="")&&$Data(tQ("cgd")) ..SpillDistinct(.tQ)
	If (pShare '= "") && tQ("agg") {
		Do ..Export(.tQ, pShare)
	} ElseIf tQ("agg") {
		Do:pPlan.%IsDefined("stage2") ..Stage2(pPlan.%Get("stage2"), .tQ)
		Do ..EmitGroups(.tQ)
	} ElseIf tQ("ordered") {
		Do ..EmitSorted(.tQ, $Name(^||IVG.CypherRun("sort")), 1)
	}
	Kill ^||IVG.CypherRun
	Quit tQ("count")
}

/// Whether a label scan is worth splitting: more than one CPU and an estimated work of at least the plan's
/// parallel_min (0 always, negative never). The estimate is the label's members x the matches of the first two hops
/// from each, sampled from the first 16 members (and, for the second hop, 8 of their neighbours); with no hop, a
/// tenth per member. Counting stops once the estimate is reached.
ClassMethod ParallelWanted(pPlan As %DynamicObject, ByRef pQ, pScoped As %Boolean, pGraph As %String, pLabel As %String) As %Boolean [ Private ]
{
	Set tMin = pPlan.%Get("parallel_min")
	Quit:(tMin="")||(tMin<0) 0
	Quit:##class(Graph.KG.VarLength).CPUs()<2 0
	Quit:tMin=0 1
	Do ..GraphKeys(pScoped, pGraph, .tKeys)
	If pQ("hops") = 0 {
		// no hop: an anchor is one match, costing its checks only (a tenth of a hop's walk)
		Set tN = 0, g = ""
		For {
			Set g = $Order(tKeys(g))
			Quit:g=""
			Set tS = ""
			For {
				Set tS = $Order(^KG("label", g, pLabel, tS))
				Quit:tS=""
				Return:$Increment(tN)>=(tMin*10) 1
			}
		}
		Quit 0
	}
	Set tAnchor = $List(pQ("h", 1), 1), tFar = $List(pQ("h", 1), 2)
	Set tFrom2 = $Select(pQ("hops") > 1: $List(pQ("h", 2), 1), 1: "")
	Set tN = 0, tWork = 0, g = ""
	For {
		Set g = $Order(tKeys(g))
		Quit:g=""
		Set tS = ""
		For {
			Set tS = $Order(^KG("label", g, pLabel, tS))
			Quit:tS=""
			Set tN = tN + 1
			If tN <= 16 {
				Set tW = ..Fanout(.pQ, 1, g, tS, .tSome)
				If tFrom2 = tFar {
					// the second hop leaves the first's far node: its fan-out, averaged over a few of them
					Set tD2 = 0
					For tI = 1:1:tSome {
						Set tD2 = tD2 + ..Fanout(.pQ, 2, g, tSome(tI), .tNone)
					}
					Set:tSome tW = tW * $Select(tD2 > tSome: tD2 / tSome, 1: 1)
				} ElseIf tFrom2 = tAnchor {
					Set tD2 = ..Fanout(.pQ, 2, g, tS, .tNone), tW = tW * $Select(tD2 > 1: tD2, 1: 1)
				}
				Set tWork = tWork + $Select(tW > 1: tW, 1: 1)
			}
			// the estimate so far: the members counted x the mean work of the sampled ones
			Return:(tN*tWork/$Select(tN>16:16,1:tN))>=tMin 1
		}
	}
	Quit 0
}

/// Whether an anchored query whose first hop is a fixed one is worth splitting over that hop's neighbours (never a lone
/// tallied hop): the plan's parallel_min (0 always, negative never), more than one CPU, and the candidates' first-hop neighbours x the second
/// hop's fan-out (sampled from 8 of them, over the first 16 candidates) of at least parallel_min.
ClassMethod ParallelWantedH1(pPlan As %DynamicObject, ByRef pQ) As %Boolean [ Private ]
{
	Set tMin = pPlan.%Get("parallel_min")
	Quit:(tMin="")||(tMin<0) 0
	Quit:##class(Graph.KG.VarLength).CPUs()<2 0
	Quit:pQ("hops")<1 0
	Quit:$Data(pQ("h", 1, "vl")) 0
	// one hop whose matches are only tallied costs a $Order an edge: workers cost more than they share (DRKG's D_Q1,
	// 23,866 edges of one hub: 26 ms split against 9 in one process)
	Quit:(pQ("hops")=1)&&$Data(pQ("h",1,"tally")) 0
	Quit:'$Data(^||IVG.CypherRun("cand", 1)) 0
	Quit:tMin=0 1
	Set tNested = (pQ("hops") > 1) && ($List(pQ("h", 2), 1) = $List(pQ("h", 1), 2)), tWork = 0, tC = ""
	For tI = 1:1:16 {
		Set tC = $Order(^||IVG.CypherRun("cand", tC), 1, tCand)
		Quit:tC=""
		Set tW = ..Fanout(.pQ, 1, $List(tCand, 1), $List(tCand, 3), .tSome)
		If tNested && tSome {
			Set tD2 = 0
			For tJ = 1:1:tSome {
				Set tD2 = tD2 + ..Fanout(.pQ, 2, $List(tCand, 1), tSome(tJ), .tNone)
			}
			Set tW = tW * $Select(tD2 > tSome: tD2 / tSome, 1: 1)
		}
		Set tWork = tWork + tW
	}
	Quit tWork >= tMin
}

/// Whether an anchored query whose first hop is variable-length is worth splitting over that hop's ends (never an
/// aggregate with no hop after it): the
/// plan's parallel_min (0 always, negative never), more than one CPU, and the first candidate's ends x the second hop's
/// fan-out (sampled from 8 ends) of at least parallel_min.
ClassMethod ParallelWantedVL(pPlan As %DynamicObject, ByRef pQ) As %Boolean [ Private ]
{
	Set tMin = pPlan.%Get("parallel_min")
	Quit:(tMin="")||(tMin<0) 0
	Quit:##class(Graph.KG.VarLength).CPUs()<2 0
	Quit:'$Data(pQ("h", 1, "vl"), tVL) 0
	// an aggregate with no hop after it costs an end only its checks and a count, while every worker walks the
	// variable-length hop again: on DRKG's D_Q2, 1.9 s split against 0.9 in one process (whose walk splits its own last
	// level, VarLength.LastLevel). A projection reads each end's properties, which the split does share (SNB IC1 at
	// SF1, 89 against 97 ms).
	Quit:(pQ("hops")<2)&&pQ("agg") 0
	Quit:'$Data(^||IVG.CypherRun("cand", 1), tCand) 0
	Quit:tMin=0 1
	Set tKey = $List(tCand, 1), tGName = $List(tCand, 2), tS = $List(tCand, 3)
	// named ends (NamedEnds) are few by construction, and a walk to find out would be the cost they avoid
	If '..NamedEnds(.pQ, $List(pQ("h", 1), 2), tS, tVL, $List(pQ("h", 1), 3), tGName, , .tEnds) {
		Do ##class(Graph.KG.VarLength).EndsInto(tS, $List(tVL, 3), $List(pQ("h", 1), 3), $List(tVL, 1), $List(tVL, 2), 0, tGName, .tEnds)
	}
	// kept for the walk, which would otherwise compute the same ends again when the query runs here after all
	Merge pQ("vlends", $ListBuild(tGName, tS)) = tEnds
	// with no hop after it, an end costs its checks and its projection
	Set tD = 0.1
	If pQ("hops") > 1 {
		Set tD = 0, tK = $Select(tEnds < 8: tEnds, 1: 8)
		For tI = 1:1:tK {
			Set tD = tD + ..Fanout(.pQ, 2, tKey, $List(tEnds(tI), 1), .tNone)
		}
		Set tD = $Select(tD > tK: tD / tK, 1: 1)
	}
	Quit (tEnds * tD) >= tMin
}

/// The neighbours of pS along fixed hop pH (its direction and types): their number, and the first 8 in pSome(1..8).
/// A variable-length hop counts 1.
ClassMethod Fanout(ByRef pQ, pH As %Integer, pKey, pS As %String, Output pSome) As %Integer [ Private ]
{
	Kill pSome
	Set pSome = 0
	Quit:$Data(pQ("h", pH, "vl")) 1
	Set tHop = pQ("h", pH), tDir = $List(tHop, 3), tTypes = $List(tHop, 4), tN = 0
	For tSub = "out", "in" {
		Continue:(tDir'="both")&&(tDir'=tSub)
		Set tTI = 0, tP = ""
		For {
			If $ListLength(tTypes) > 0 {
				Set tTI = tTI + 1
				Quit:tTI>$ListLength(tTypes)
				Set tP = $List(tTypes, tTI)
			} Else {
				Set tP = $Order(^KG(tSub, pKey, pS, tP))
				Quit:tP=""
			}
			Set tM = ""
			For {
				Set tM = $Order(^KG(tSub, pKey, pS, tP, tM))
				Quit:tM=""
				Set tN = tN + 1
				Set:pSome<8 pSome = pSome + 1, pSome(pSome) = tM
			}
		}
	}
	Quit tN
}

/// Run the walk in worker processes (%SYSTEM.WorkMgr), each over every n-th node (Part) of the label scan (pSplit
/// "scan", of label pLabel), of the variable-length hop's ends ("vl") or of the first hop's neighbours ("h1"), and read
/// their groups back into this process's ^||IVG.CypherRun("g"), so EmitGroups sorts and writes them as if one process
/// had walked; a projection's rows are written here.
/// Counts are summed; a count(DISTINCT) member is counted by the worker that first adds it to the shared set (Export),
/// so either total is read as it stands. Returns the workers.
ClassMethod Parallel(pPlan As %DynamicObject, pLabel As %String, ByRef pQ, pSplit As %String) As %Integer [ Private ]
{
	Set tN = ##class(Graph.KG.VarLength).CPUs()
	Set:tN>8 tN = 8
	Set tShare = $Increment(^IRIS.Temp.IVG.Cypher)
	Kill ^IRIS.Temp.IVG.Cypher(tShare)
	// the workers run the plan as this process chose it: its anchor and the label it scans
	Do pPlan.%Set("alts", ##class(%Library.DynamicArray).%New()), pPlan.%Set("scan_label", pLabel), pPlan.%Set("split", pSplit)
	Do pPlan.%Set("genmode", ##class(Graph.KG.Cypher.Gen).ModeOf(.pQ))
	If pSplit = "scan" {
		// one graph key scanned: each worker gets key ranges of the label (Bounds, RunA), not every tN-th member of all of it
		Set tScoped = (pPlan.%GetTypeOf("graph") = "string")
		Do ..GraphKeys(tScoped, $Select(tScoped: pPlan.%Get("graph"), 1: ""), .tKeys)
		Set tKey = $Order(tKeys(""))
		If (tKey '= "") && ($Order(tKeys(tKey)) = "") {
			Set tChunks = 8 * tN, tBounds = ..Bounds(tKey, pLabel, tChunks)
			// exactly tChunks - 1 cuts, or two chunks would start at the label's first member
			Do:$IsObject(tBounds)&&(tBounds.%Size()=(tChunks-1)) pPlan.%Set("bounds", tBounds)
		}
	}
	Set tJSON = pPlan.%ToJSON(), tWQ = $System.WorkMgr.%New(, tN)
	Try {
		For tI = 0:1:(tN - 1) {
			$$$ThrowOnError(tWQ.Queue("##class(Graph.KG.Cypher.Exec).Part", tJSON, tShare, tI, tN))
		}
		$$$ThrowOnError(tWQ.WaitForComplete())
	} Catch tEx {
		Kill ^IRIS.Temp.IVG.Cypher(tShare)
		Throw tEx
	}
	If 'pQ("agg") {
		// a projection: each worker kept its own LIMIT; the rows merge in order (or arrival), DISTINCT across workers
		If pQ("ordered") {
			Do ..EmitSorted(.pQ, $Name(^IRIS.Temp.IVG.Cypher(tShare, "sort")), 1)
		} Else {
			Set tK = ""
			For {
				Set tK = $Order(^IRIS.Temp.IVG.Cypher(tShare, "rows", tK), 1, tRow)
				Quit:tK=""
				Quit:..LimitMet(.pQ)
				Continue:..Seen(.pQ, tRow)
				Do ..Out(.pQ, tRow)
			}
		}
		Kill ^IRIS.Temp.IVG.Cypher(tShare)
		Quit tN
	}
	Set tAggs = pQ("aggs"), tK = ""
	For {
		Set tK = $Order(^IRIS.Temp.IVG.Cypher(tShare, "k", tK), 1, tStored)
		Quit:tK=""
		Set tG = $Increment(^||IVG.CypherRun("g")), ^||IVG.CypherRun("g", tG) = tStored
		For tJ = 1:1:$ListLength(tAggs) {
			If $Data(^IRIS.Temp.IVG.Cypher(tShare, "c", tK, tJ), tC) {
				Set ^||IVG.CypherRun("g", tG, tJ) = tC
			}
		}
	}
	Kill ^IRIS.Temp.IVG.Cypher(tShare)
	Quit tN
}

/// pN - 1 members of label pLabel in graph key pKey that cut it into pN ranges of about equal size, in $Order order,
/// as a %DynamicArray of strings; "" when the label has fewer than pN members. Remembered per process (Recall), so the
/// label is walked twice only now and then. A stale answer can only unbalance the workers: the ranges (lo, hi] still
/// cover every member once.
ClassMethod Bounds(pKey, pLabel As %String, pN As %Integer) As %Library.DynamicArray [ Private ]
{
	Set tSig = $ListBuild($Namespace, "bounds", pKey, pLabel, pN)
	Quit:..Recall(tSig, .tJSON, .tTok) ##class(%Library.DynamicArray).%FromJSON(tJSON)
	Set tC = 0, tS = ""
	For {
		Set tS = $Order(^KG("label", pKey, pLabel, tS))
		Quit:tS=""
		Set tC = tC + 1
	}
	Quit:tC<pN ""
	Set tB = ##class(%Library.DynamicArray).%New(), tI = 0, tK = 1, tAt = tC * tK \ pN, tS = ""
	For {
		Set tS = $Order(^KG("label", pKey, pLabel, tS))
		Quit:tS=""
		Set tI = tI + 1
		Continue:tI<tAt
		Do tB.%Push(tS_"", "string")
		Set tK = tK + 1
		Quit:tK>=pN
		Set tAt = tC * tK \ pN
	}
	Do ..Remember(tSig, tTok, tB.%ToJSON())
	Quit tB
}

/// A worker's part of Parallel: RunA over its share, exporting its groups or rows.
ClassMethod Part(pPlan As %String, pShare As %Integer, pPart As %Integer, pParts As %Integer) As %Status
{
	Set tSC = $$$OK
	// already one of a work queue's workers: a variable-length walk here does not split again (VarLength.SplitLast)
	Set ^||IVG.VLWorker = 1
	Do ##class(Graph.KG.Cypher.Props).Begin()
	Try {
		Do ..RunA(##class(%Library.DynamicObject).%FromJSON(pPlan), "", , pPart, pParts, pShare)
	} Catch tEx {
		Set tSC = tEx.AsStatus()
	}
	Do ##class(Graph.KG.Cypher.Props).End()
	Kill ^||IVG.VLWorker
	Quit tSC
}

/// A worker's groups, keyed by their keys' JSON: ("k", keys) = the group as Group stored it, ("c", keys, j) aggregate
/// j's total (counts added; for
/// count(DISTINCT), members new to the shared set ("d", keys, j, node), or, of the node the shares are split on, the
/// worker's own count, since no other worker binds those nodes).
ClassMethod Export(ByRef pQ, pShare As %Integer) [ Private ]
{
	Set tAggs = pQ("aggs"), tG = ""
	For {
		Set tG = $Order(^||IVG.CypherRun("g", tG), 1, tK)
		Quit:tG=""
		// keyed by the keys' JSON, which the workers share; the value is the group as stored (its values), so the merged
		// group writes its row as one process would: the JSON alone wrote a whole $DOUBLE 5.0 as 5 (4.6.0 R273)
		// a typed plan's by its values' grouping key (GroupKey), so two workers' 1 and 1.0 merge as one process's do
		Set tStored = tK, tK = $Select($Get(pQ("typed")) && ($Extract(tK) = $Char(1)): "d"_..GroupKey(.pQ, $Extract(tK, 2, *)), 1: ..KeysJSON(.pQ, tK))
		Set ^IRIS.Temp.IVG.Cypher(pShare, "k", tK) = tStored
		For tJ = 1:1:$ListLength(tAggs) {
			Set tA = $List(tAggs, tJ)
			// count(DISTINCT) of any node but the split one: two workers may hold the same member
			If ($List(tA, 1) = "count_distinct") && ($List(tA, 2) '= pQ("splitvar")) {
				Set tM = ""
				For {
					Set tM = $Order(^||IVG.CypherRun("gd", tG, tJ, tM))
					Quit:tM=""
					// $Increment is atomic: the one worker that first adds a member counts it
					Do:$Increment(^IRIS.Temp.IVG.Cypher(pShare, "d", tK, tJ, tM))=1 $Increment(^IRIS.Temp.IVG.Cypher(pShare, "c", tK, tJ))
				}
			} ElseIf $Data(^||IVG.CypherRun("g", tG, tJ), tC) {
				// a count, or count(DISTINCT) of the split node, whose workers' sets are disjoint: the totals add up
				Do $Increment(^IRIS.Temp.IVG.Cypher(pShare, "c", tK, tJ), tC)
			}
		}
	}
}

/// Give each cross filter ([i, key, op, j, key2]: node i's key op node j's key2) to whichever of its two nodes this
/// walk binds later, as pQ("n", later, "x") = $ListBuild($ListBuild(key, op, other, other's key), ...), the op turned
/// round where the later node is j; that node is then checked by its labels and properties no longer inline.
ClassMethod CrossFilters(pPlan As %DynamicObject, ByRef pQ, pAnchor As %Integer) [ Private ]
{
	Quit:pPlan.%GetTypeOf("cross")'="array"
	Set tPos(pAnchor) = 0, tP = 0
	For tH = 1:1:pQ("hops") {
		Set tTo = $List(pQ("h", tH), 2)
		Set:'$Data(tPos(tTo)) tPos(tTo) = $Increment(tP)
	}
	Set tIter = pPlan.%Get("cross").%GetIterator()
	While tIter.%GetNext(.tI, .tC) {
		Set tA = tC.%Get(0), tB = tC.%Get(3), tOp = tC.%Get(2)
		If tPos(tA) > tPos(tB) {
			Set tLater = tA, tX = $ListBuild(tC.%Get(1), tOp, tB, tC.%Get(4))
		} Else {
			Set tOp = $Case(tOp, "<": ">", ">": "<", "<=": ">=", ">=": "<=", : tOp)
			Set tLater = tB, tX = $ListBuild(tC.%Get(4), tOp, tA, tC.%Get(1))
		}
		Set pQ("n", tLater, "x") = $Get(pQ("n", tLater, "x"))_$ListBuild(tX)
		Kill pQ("n", tLater, "lab")
	}
}

ClassMethod Compile(pPlan As %DynamicObject, Output pQ) [ Private ]
{
	Kill pQ
	// spec 266: a typed namespace's engine sends "typed": 1, and the node checks compare by kind (TypedOK); a plan
	// without it (a 4.8.0 engine's) compares stored text as 4.8.0 did
	Set pQ("typed") = (pPlan.%Get("typed") = 1)
	Set tIter = pPlan.%Get("nodes").%GetIterator()
	While tIter.%GetNext(.tI, .tNode) {
		Set pQ("n", tI, "labels") = ..ToList(tNode.%Get("labels"))
		Set pQ("n", tI, "props") = ..Pairs(tNode.%Get("props")), pQ("n", tI, "cmp") = ""
		Set:tNode.%IsDefined("id") pQ("n", tI, "id") = tNode.%Get("id").%Get("v")
		Set tCmp = tNode.%Get("cmp").%GetIterator()
		While tCmp.%GetNext(.tJ, .tC) {
			Set pQ("n", tI, "cmp") = pQ("n", tI, "cmp")_$ListBuild($ListBuild(tC.%Get(0), tC.%Get(1), tC.%Get(2).%Get("v")))
		}
		// labels only: Neighbours checks them inline, without a call per neighbour
		Set:(pQ("n",tI,"props")="")&&(pQ("n",tI,"cmp")="")&&'$Data(pQ("n",tI,"id")) pQ("n", tI, "lab") = pQ("n", tI, "labels")
	}
	Set pQ("hops") = 0, tIter = pPlan.%Get("hops").%GetIterator()
	While tIter.%GetNext(.tI, .tHop) {
		Set tTypes = ..ToList(tHop.%Get("types"))
		Set pQ("h", $Increment(pQ("hops"))) = $ListBuild(tHop.%Get("from"), tHop.%Get("to"), tHop.%Get("dir"), tTypes, ''tHop.%Get("unique"))
		If tHop.%IsDefined("min") {
			// variable length: its bounds and its types as the JSON Graph.KG.VarLength.EndsInto takes
			Set pQ("h", pQ("hops"), "vl") = $ListBuild(tHop.%Get("min"), tHop.%Get("max"), tHop.%Get("types").%ToJSON())
		}
		Set:tHop.%Get("tally") pQ("h", pQ("hops"), "tally") = ""
	}
	Set pQ("mult") = ''pPlan.%Get("multiplicity"), pQ("acc") = ''pPlan.%Get("acc")
	Set pQ("agg") = (pPlan.%GetTypeOf("agg") = "object"), pQ("ret") = "", pQ("ord") = "", pQ("kvars") = ""
	If pQ("agg") {
		// grouping: the keys project as a row does; the columns interleave keys and aggregates in RETURN order
		Set tAgg = pPlan.%Get("agg"), tRet = tAgg.%Get("keys")
		Set pQ("aggs") = "", tIter = tAgg.%Get("aggs").%GetIterator()
		While tIter.%GetNext(.tI, .tA) { Set pQ("aggs") = pQ("aggs")_$ListBuild($ListBuild(tA.%Get("kind"), tA.%Get("var"))) }
		Set pQ("cols") = "", tIter = tAgg.%Get("cols").%GetIterator()
		While tIter.%GetNext(.tI, .tC) { Set pQ("cols") = pQ("cols")_$ListBuild($ListBuild(tC.%Get(0), tC.%Get(1))) }
		Set tIter = tAgg.%Get("order").%GetIterator()
		While tIter.%GetNext(.tI, .tO) { Set pQ("ord") = pQ("ord")_$ListBuild($ListBuild(tO.%Get(0), "", ''tO.%Get(1))) }
	} Else {
		Set tRet = pPlan.%Get("returns"), tIter = pPlan.%Get("order").%GetIterator()
		While tIter.%GetNext(.tI, .tO) {
			Set pQ("ord") = pQ("ord")_$ListBuild($ListBuild(tO.%Get(0), tO.%Get(1), ''tO.%Get(2)))
		}
	}
	Set tIter = tRet.%GetIterator()
	While tIter.%GetNext(.tI, .tR) {
		// a key may carry a function of the property: [var, key, ["substring", start, length]]
		Set tFn = ""
		If tR.%GetTypeOf(2) = "array" {
			Set tF = tR.%Get(2), tFn = $ListBuild(tF.%Get(0), tF.%Get(1), tF.%Get(2))
		}
		Set tVar = tR.%Get(0), pQ("ret") = pQ("ret")_$ListBuild($ListBuild(tVar, tR.%Get(1), tFn))
		Set:pQ("agg")&&'$ListFind(pQ("kvars"),tVar) pQ("kvars") = pQ("kvars")_$ListBuild(tVar)
	}
}

/// The plan's [key, {"v": value}] pairs, as $ListBuild($ListBuild(key, value), ...).
ClassMethod Pairs(pArray As %DynamicArray) As %List [ Private ]
{
	Set tList = "", tIter = pArray.%GetIterator()
	While tIter.%GetNext(.tI, .tPair) { Set tList = tList_$ListBuild($ListBuild(tPair.%Get(0), tPair.%Get(1).%Get("v"))) }
	Quit tList
}

/// The strings of a %DynamicArray, as a $List.
ClassMethod ToList(pArray As %DynamicArray) As %List [ Private ]
{
	Set tList = "", tIter = pArray.%GetIterator()
	While tIter.%GetNext(.tI, .tItem) { Set tList = tList_$ListBuild(tItem) }
	Quit tList
}

/// Whether the LIMIT is met by the rows written so far.
ClassMethod LimitMet(ByRef pQ) As %Boolean [ Private ]
{
	Quit (pQ("limit") >= 0) && (pQ("count") >= pQ("limit"))
}

/// Where the plan offers alternative anchors (labelled nodes, no property to look up), make the cheapest the plan's
/// anchor and hops, and answer its label; otherwise "". Every start gives the same answer; this only decides the cost.
/// Where every alternative is one fixed hop, a start costs N(1 + 2a) + E.s(1 + 2b + c): N its label's members and E
/// their relationships of the hop's type and direction (LabelStats), a and b the filters on the anchor and the far node,
/// s the share of a sample of the anchors passing theirs, c 3 where each match is grouped on its own and 0 where matches
/// are counted per anchor (acc). The smaller label, the rule before, lost there where the other end counts per anchor or
/// carries the filters (BI_forum_members 234 against 94 ms, BI02 140 against 105). Over longer chains the smaller label
/// is kept: it was the faster start on every SNB query measured.
ClassMethod Smallest(pPlan As %DynamicObject, pScoped As %Boolean, pGraph As %String) As %String [ Private ]
{
	Set tAlts = pPlan.%Get("alts")
	Quit:'$IsObject(tAlts) ""
	Quit:tAlts.%Size()<2 ""
	Do ..GraphKeys(pScoped, pGraph, .tKeys)
	Set tNodes = pPlan.%Get("nodes"), tBest = "", tBestW = "", tOneHop = 1, tIter = tAlts.%GetIterator()
	While tIter.%GetNext(.tA, .tAlt) {
		Set:(tAlt.%Get("hops").%Size()'=1)||tAlt.%Get("hops").%Get(0).%IsDefined("min") tOneHop = 0
	}
	Set tIter = tAlts.%GetIterator()
	While tIter.%GetNext(.tA, .tAlt) {
		Set tSpec = tNodes.%Get(tAlt.%Get("anchor")), tLabels = ..ToList(tSpec.%Get("labels")), tCmp = tSpec.%Get("cmp")
		Set (tDir, tTypes) = ""
		If tOneHop {
			Set tHop = tAlt.%Get("hops").%Get(0), tDir = tHop.%Get("dir"), tTypes = ..ToList(tHop.%Get("types"))
			// per anchor: its own filters; per match: the far node's, and a group update unless counted per anchor
			Set tPerNode = 1 + (2 * tCmp.%Size())
			Set tPerEdge = 1 + (2 * tNodes.%Get(tHop.%Get("to")).%Get("cmp").%Size()) + $Select(tAlt.%Get("acc"): 0, 1: 3)
		}
		For tLI = 1:1:$ListLength(tLabels) {
			Set tL = $List(tLabels, tLI), tStats = ..LabelStats(.tKeys, tL, tDir, tTypes), tW = $List(tStats, 1)
			If tOneHop {
				Set tW = (tW * tPerNode) + ($List(tStats, 2) * ..Passing($List(tStats, 3), tLabels, tLI, tCmp) * tPerEdge)
			}
			If (tBestW = "") || (tW < tBestW) {
				Set tBestW = tW, tBest = $ListBuild(tA, tL)
			}
		}
	}
	Set tAlt = tAlts.%Get($List(tBest, 1))
	Do pPlan.%Set("anchor", tAlt.%Get("anchor")), pPlan.%Set("hops", tAlt.%Get("hops")), pPlan.%Set("acc", tAlt.%Get("acc"))
	Quit $List(tBest, 2)
}

/// The share of the sampled members pSample ($List of $ListBuild(graph key, id)) that hold the anchor's other labels
/// (pLabels but the pLI-th) and pass its comparisons pCmp; one is added to both counts, so a filter no sampled member
/// passes still counts a little.
ClassMethod Passing(pSample As %List, pLabels As %List, pLI As %Integer, pCmp As %DynamicArray) As %Numeric [ Private ]
{
	Quit:($ListLength(pLabels)<2)&&(pCmp.%Size()=0) 1
	Set tPass = 0
	For tI = 1:1:$ListLength(pSample) {
		Set $ListBuild(g, tS) = $List(pSample, tI), tGName = $Select(g = 0: "", 1: g), tOK = 1
		For tJ = 1:1:$ListLength(pLabels) {
			Continue:tJ=pLI
			If '$Data(^KG("label", g, $List(pLabels, tJ), tS)) { Set tOK = 0 Quit }
		}
		For tJ = 0:1:(pCmp.%Size() - 1) {
			Quit:'tOK
			Set tC = pCmp.%Get(tJ), tVal = ##class(Graph.KG.Cypher.Props).Get(tGName, tS, tC.%Get(0), .tFound)
			Set:('tFound)||('..Holds(tVal, tC.%Get(1), tC.%Get(2).%Get("v"))) tOK = 0
		}
		Set:tOK tPass = tPass + 1
	}
	Quit (tPass + 1) / ($ListLength(pSample) + 1)
}

/// $ListBuild(members, relationships, sample) of label pLabel over the graph keys pKeys, in one walk of the label:
/// relationships of types pTypes (every type when "") in direction pDir ("out", "in", "both"; none counted when "")
/// counted at every member up to 2,048 and at every 64th after, then scaled; sample, about 32 members spread over the
/// label, as a $List of $ListBuild(graph key, id). Remembered per process (Recall).
ClassMethod LabelStats(ByRef pKeys, pLabel As %String, pDir As %String, pTypes As %List) As %List [ Private ]
{
	Set tSig = $ListBuild($Namespace, "stats", pLabel, pDir, pTypes), g = ""
	For {
		Set g = $Order(pKeys(g))
		Quit:g=""
		Set tSig = tSig_$ListBuild(g)
	}
	Quit:..Recall(tSig, .tStats, .tTok) tStats
	Set tN = 0, tEach = 0, tEvery = 0, tPick = 0, g = ""
	For {
		Set g = $Order(pKeys(g))
		Quit:g=""
		Set tS = ""
		For {
			Set tS = $Order(^KG("label", g, pLabel, tS))
			Quit:tS=""
			Set tN = tN + 1
			Set:tN#64=1 tPick($Increment(tPick)) = $ListBuild(g, tS)
			Continue:(pDir="")||((tN>2048)&&(tN#64'=0))
			Set tD = 0
			For tSub = "out", "in" {
				Continue:(pDir'="both")&&(pDir'=tSub)
				Set tTI = 0, tP = ""
				For {
					If pTypes '= "" {
						Set tTI = tTI + 1
						Quit:tTI>$ListLength(pTypes)
						Set tP = $List(pTypes, tTI)
					} Else {
						Set tP = $Order(^KG(tSub, g, tS, tP))
						Quit:tP=""
					}
					Set tM = ""
					For {
						Set tM = $Order(^KG(tSub, g, tS, tP, tM))
						Quit:tM=""
						Set tD = tD + 1
					}
				}
			}
			If tN <= 2048 { Set tEach = tEach + tD } Else { Set tEvery = tEvery + tD }
		}
	}
	// past 2,048 one member in 64 was counted; the sample takes every k-th of the picked members, about 32
	Set tSample = "", tStep = $Select(tPick > 32: tPick \ 32, 1: 1)
	For tI = 1:tStep:tPick {
		Set tSample = tSample_$ListBuild(tPick(tI))
	}
	Set tStats = $ListBuild(tN, tEach + (tEvery * 64), tSample)
	Do ..Remember(tSig, tTok, tStats)
	Quit tStats
}

/// Whether this process remembers a value (pValue) for signature pSig still to be trusted: the graph's version token
/// (pTok, read now) has not moved, or it was taken under 10 s ago. A stale value can only cost speed.
ClassMethod Recall(pSig As %List, Output pValue, Output pTok) As %Boolean [ Private ]
{
	Set pTok = +$Get(^KG("__version")), pValue = "", tMemo = $Get(^||IVG.CypherMemo($ZCRC(pSig, 7)))
	Quit:(tMemo="")||($List(tMemo,1)'=pSig) 0
	Set tAge = $ZHorolog - $List(tMemo, 3)
	Quit:($List(tMemo,2)'=pTok)&&((tAge<0)||(tAge>=10)) 0
	Set pValue = $List(tMemo, 4)
	Quit 1
}

/// Remember value pValue for signature pSig, taken at version token pTok (see Recall).
ClassMethod Remember(pSig As %List, pTok As %Integer, pValue) [ Private ]
{
	Set ^||IVG.CypherMemo($ZCRC(pSig, 7)) = $ListBuild(pSig, pTok, $ZHorolog, pValue)
}

/// The graph keys a label scan reads: the plan's graph, or every graph's.
ClassMethod GraphKeys(pScoped As %Boolean, pGraph As %String, Output pKeys) [ Private ]
{
	Kill pKeys
	If pScoped {
		Set pKeys(##class(Graph.KG.GraphKey).ForIndex(pGraph)) = ""
		Quit
	}
	Set g = ""
	For {
		Set g = $Order(^KG("label", g))
		Quit:g=""
		Set pKeys(g) = ""
	}
}

/// An id or property-lookup anchor's candidates: ^||IVG.CypherRun("cand", n) = $ListBuild(graph key, graph name, node).
ClassMethod Anchors(pSpec As %DynamicObject, pScoped As %Boolean, pGraph As %String) [ Private ]
{
	Set tN = 0
	If pSpec.%IsDefined("id") {
		// a node named by its id: in each graph, the node itself where it holds the first label (NodeOK checks it all again)
		Set tId = pSpec.%Get("id").%Get("v"), tL = pSpec.%Get("labels").%Get(0)
		Quit:tId=""
		If tL = "" {
			// no label: the node's row in Graph_KG.nodes, in each graph that holds one (as the SQL path reads it), so a
			// node with no label and no relationship, which has no ^KG entry at all, is found too (4.6.0 R246)
			Set tSQL = "SELECT graph_id FROM Graph_KG.nodes WHERE node_id = ?", tArgs = 1, tArgs(1) = tId
			If pScoped {
				Set tSQL = tSQL_" AND COALESCE(graph_id, '') = COALESCE(?, '')", tArgs = 2
				Set tArgs(2) = $Select(pGraph = "": $Char(0), 1: pGraph)
			}
			Set tRS = ##class(%SQL.Statement).%ExecDirect(, tSQL, tArgs...)
			If tRS.%SQLCODE < 0 {
				$$$ThrowStatus($$$ERROR($$$GeneralError, "Cypher anchor SQLCODE "_tRS.%SQLCODE_": "_tRS.%Message))
			}
			While tRS.%Next() {
				Set tGName = $Translate(tRS.%GetData(1), $Char(0), "")
				Set ^||IVG.CypherRun("cand", $Increment(tN)) = $ListBuild(##class(Graph.KG.GraphKey).ForIndex(tGName), tGName, tId)
			}
			Quit
		}
		Do ..GraphKeys(pScoped, pGraph, .tKeys)
		Set g = ""
		For {
			Set g = $Order(tKeys(g))
			Quit:g=""
			Set:$Data(^KG("label", g, tL, tId)) ^||IVG.CypherRun("cand", $Increment(tN)) = $ListBuild(g, $Select(g = 0: "", 1: g), tId)
		}
		Quit
	}
	Set tPair = pSpec.%Get("props").%Get(0), tPropKey = tPair.%Get(0), tVal = tPair.%Get(1).%Get("v")
	// the plan's values are strings (native_plan._value): "" is the string '', stored and bound as $Char(0); bound as
	// "" it is NULL and matched no row (4.6.0 R295)
	Set:tVal="" tVal = $Char(0)
	Set tSQL = "SELECT graph_id, s FROM Graph_KG.rdf_props WHERE ""key"" = ? AND val = ?"
	Set tArgs = 2, tArgs(1) = tPropKey, tArgs(2) = tVal
	If ##class(%Dictionary.CompiledProperty).%ExistsId("Graph.KG.rdfprops||valkey") {
		// the indexed prefix, so the lookup is an index read rather than a scan of the key's rows
		Set tSQL = tSQL_" AND val_key = ?", tArgs = 3, tArgs(3) = $Extract(tVal, 1, 128)
	}
	If pScoped {
		Set tSQL = tSQL_" AND COALESCE(graph_id, '') = COALESCE(?, '')", tArgs = tArgs + 1
		Set tArgs(tArgs) = $Select(pGraph = "": $Char(0), 1: pGraph)
	}
	Set tRS = ##class(%SQL.Statement).%ExecDirect(, tSQL, tArgs...)
	If tRS.%SQLCODE < 0 {
		$$$ThrowStatus($$$ERROR($$$GeneralError, "Cypher anchor SQLCODE "_tRS.%SQLCODE_": "_tRS.%Message))
	}
	While tRS.%Next() {
		Set tGName = $Translate(tRS.%GetData(1), $Char(0), "")
		Set ^||IVG.CypherRun("cand", $Increment(tN)) = $ListBuild(##class(Graph.KG.GraphKey).ForIndex(tGName), tGName, tRS.%GetData(2))
	}
}

/// Whether node pS of graph pKey carries node pI's labels and properties.
/// pB: the bindings so far, which a cross filter (a comparison with another node's property) reads.
ClassMethod NodeOK(ByRef pQ, pI As %Integer, pKey, pGName As %String, pS As %String, ByRef pB, pScanned As %String = "") As %Boolean [ Private ]
{
	// an id names one node: any other fails before a label is read
	Return:$Data(pQ("n",pI,"id"),tId)&&(pS'=tId) 0
	// pScanned: the label a label scan found pS under, which needs no check
	Set tL = pQ("n", pI, "labels")
	For tJ = 1:1:$ListLength(tL) {
		Continue:$List(tL, tJ)=pScanned
		Return:'$Data(^KG("label", pKey, $List(tL, tJ), pS)) 0
	}
	Return:$Get(pQ("typed")) ..TypedOK(.pQ, pI, pGName, pS, .pB)
	Set tP = pQ("n", pI, "props")
	For tJ = 1:1:$ListLength(tP) {
		Set tPair = $List(tP, tJ)
		Set tVal = ##class(Graph.KG.Cypher.Props).Get(pGName, pS, $List(tPair, 1), .tFound)
		Return:('tFound)||(tVal '= $List(tPair, 2)) 0
	}
	// a comparison with a missing property is null, which filters the row out (the SQL path's three-valued logic);
	// a range orders as SQL compares rdf_props.val, which is sorts-after (]]): canonical numbers first, numerically
	// the value read is remembered for the node (pQ("pv")), so a grouping key on the same property does not read it
	// again (KeyValues)
	Set tX = pQ("n", pI, "cmp")
	For tJ = 1:1:$ListLength(tX) {
		Set tC = $List(tX, tJ), tProp = $List(tC, 1), tOp = $List(tC, 2), tArg = $List(tC, 3)
		If pQ("pd") {
			Set tId = $Order(@pQ("pidx")@($Select(pGName = "": $Char(0), 1: pGName), pS, tProp, ""))
			Return:tId="" 0
			Set tVal = $ListGet($Get(@pQ("pdata")@(tId)), pQ("pslot"))
			Set:tVal=$Char(0) tVal = ""  // a stored '' (Props.Get)
		} Else {
			Set tVal = ##class(Graph.KG.Cypher.Props).Get(pGName, pS, tProp, .tFound)
			Return:'tFound 0
		}
		Set pQ("pv", pI, tProp) = $ListBuild(pGName, pS, tVal)
		// Holds, inline
		Return:'$Case(tOp, "=": tVal = tArg, "<>": tVal '= tArg, "<": tArg ]] tVal, ">": tVal ]] tArg, "<=": '(tVal ]] tArg), : '(tArg ]] tVal)) 0
	}
	// cross filters: this node's property against a node bound earlier in the walk (RunA assigns each to the later)
	Set tX = $Get(pQ("n", pI, "x"))
	For tJ = 1:1:$ListLength(tX) {
		Set tC = $List(tX, tJ), tProp = $List(tC, 1), tOp = $List(tC, 2), tOtherProp = $List(tC, 4)
		Set tVal = ##class(Graph.KG.Cypher.Props).Get(pGName, pS, tProp, .tFound)
		Return:'tFound 0
		Set tOther = pB($List(tC, 3))
		Set tArg = ##class(Graph.KG.Cypher.Props).Get(pGName, tOther, tOtherProp, .tFound)
		Return:'tFound 0
		If (tOp = "=") || (tOp = "<>") {
			Set tOK = ..Holds(tVal, tOp, tArg)
		} Else {
			// two stored values of either kind: the SQL path's CY_CMP (Cypher orderability; null across kinds), over
			// sort keys kept per node for the run, since one node meets many others
			Set tR = ..CmpKeys(..SortKey(pGName, pS, tProp, tVal), ..SortKey(pGName, tOther, tOtherProp, tArg))
			Set tOK = $Case(tOp, "<": tR = -1, "<=": (tR = -1) || (tR = 0), ">": tR = 1, : (tR = 1) || (tR = 0))
		}
		Return:'tOK 0
	}
	Quit 1
}

/// NodeOK's property checks for a typed plan ("typed": 1): node pS's inline map, comparisons and cross filters, each
/// value read by its marker (TypedVal) and compared by Graph.KG.Cypher.TypedCmp.Cmp, the comparison the SQL twin
/// Graph_KG.CY_JCMP_T makes (spec 266 US3). A plan's arguments are strings (native_plan._value); a missing property,
/// or a comparison openCypher answers null, filters the row out.
ClassMethod TypedOK(ByRef pQ, pI As %Integer, pGName As %String, pS As %String, ByRef pB) As %Boolean [ Private ]
{
	Set tP = pQ("n", pI, "props")
	For tJ = 1:1:$ListLength(tP) {
		Set tPair = $List(tP, tJ)
		Return:'..TypedVal(pGName, pS, $List(tPair, 1), .tVal) 0
		Return:'##class(Graph.KG.Cypher.TypedCmp).Cmp(tVal, "v", $Char(1)_"S"_$List(tPair, 2), "v", "=") 0
	}
	Set tX = pQ("n", pI, "cmp")
	For tJ = 1:1:$ListLength(tX) {
		Set tC = $List(tX, tJ), tProp = $List(tC, 1)
		Return:'..TypedVal(pGName, pS, tProp, .tVal, .tRaw) 0
		// the value as Props.Get answers it, for a grouping key on the same property (KeyValues)
		Set pQ("pv", pI, tProp) = $ListBuild(pGName, pS, tRaw)
		Return:'##class(Graph.KG.Cypher.TypedCmp).Cmp(tVal, "v", $Char(1)_"S"_$List(tC, 3), "v", $List(tC, 2)) 0
	}
	Set tX = $Get(pQ("n", pI, "x"))
	For tJ = 1:1:$ListLength(tX) {
		Set tC = $List(tX, tJ)
		Return:'..TypedVal(pGName, pS, $List(tC, 1), .tVal) 0
		Return:'..TypedVal(pGName, pB($List(tC, 3)), $List(tC, 4), .tArg) 0
		Return:'##class(Graph.KG.Cypher.TypedCmp).Cmp(tVal, "v", tArg, "v", $List(tC, 2)) 0
	}
	Quit 1
}

/// Whether node pS has property pKey, with, in pVal, its value as TypedCmp reads an operand: Typed's marked form for
/// text the row readers' guard admits, a stored '' as $Char(0), anything else as it is stored. pRaw: Props.Get's
/// answer. A value marked Z (null) is no value.
ClassMethod TypedVal(pGName As %String, pS As %String, pKey As %String, Output pVal As %String, Output pRaw As %String) As %Boolean [ Private ]
{
	Set (tVal, pRaw) = ##class(Graph.KG.Cypher.Props).Get(pGName, pS, pKey, .tFound)
	Quit:'tFound 0
	If $Case($Extract(tVal), "": 1, "[": 1, "{": 1, $Char(1): 1, $Char(0): (tVal = $Char(0)), "t": (tVal = "true"), "f": (tVal = "false"), "n": (tVal = "nan"), "i": (tVal = "inf"), "-": (((tVal = "-inf") || (($Find("0123456789", $Extract(tVal, 2)) > 1) && ($Find(tVal, ".") + $Find(tVal, "e")))) && ($ListBuild(tVal) = $ListBuild(tVal _ ""))), : (($Find("0123456789", $Extract(tVal)) > 1) && ($Find(tVal, ".") + $Find(tVal, "e")) && ($ListBuild(tVal) = $ListBuild(tVal _ "")))) {
		Set tVal = ..Typed(pGName, pS, pKey, tVal, .tFound)
		Quit:'tFound 0
	}
	Set pVal = $Select(tVal = "": $Char(0), 1: tVal)
	Quit 1
}

/// CYSORTKEY(pVal, "x") of node pS's property pKey, computed once per run (^||IVG.CypherRun("sk")).
ClassMethod SortKey(pGName As %String, pS As %String, pKey As %String, pVal As %String) As %String [ Private ]
{
	Set tNode = $ListBuild(pGName, pS, pKey)
	Quit:$Data(^||IVG.CypherRun("sk", tNode), tK) tK
	Set tK = ##class(Graph.KG.Cypher.SortKey).Key(pVal, "x"), ^||IVG.CypherRun("sk", tNode) = tK
	Quit tK
}

/// Graph_KG.CY_CMP over two sort keys: -1, 0 or 1, 2 for NaN against a number, "" (null) for a null, different kinds,
/// or two durations (openCypher CIP2015-08-06: durations are not comparable; only ORDER BY orders them, 4.6.0 R307).
ClassMethod CmpKeys(pA As %String, pB As %String) As %String [ Private ]
{
	Quit:(pA="z")||(pB="z") ""
	Set tRa = $Extract(pA), tRb = $Extract(pB)
	Quit:(tRa="o")&&((tRb="o")||(tRb="n")) 2
	Quit:(tRb="o")&&(tRa="n") 2
	Quit:tRa'=tRb ""
	Quit:"abcek"[tRa ""
	Quit:pA=pB 0
	Quit $Select(pA ] pB: 1, 1: -1)
}

/// Whether pVal op pArg holds, ordered as SQL compares rdf_props.val: equality as strings, a range by sorts-after (]]).
ClassMethod Holds(pVal As %String, pOp As %String, pArg As %String) As %Boolean [ Private ]
{
	// a stored '' is SQL's $Char(0), a string argument '' is "" (4.6.0 R307: '' = '' was false, '' > '' true)
	Set:pVal=$Char(0) pVal = "" Set:pArg=$Char(0) pArg = ""
	Quit $Case(pOp, "=": pVal = pArg, "<>": pVal '= pArg, "<": pArg ]] pVal, ">": pVal ]] pArg, "<=": '(pVal ]] pArg), : '(pArg ]] pVal))
}

/// Bind hops pH on; at the end of the chain, emit the row. pUsed holds the edges this match has used (",id,id,"):
/// a relationship appears once per match.
ClassMethod Walk(ByRef pQ, pH As %Integer, pKey, pGName As %String, ByRef pB, pUsed As %String) [ Private ]
{
	If pH > pQ("hops") {
		Do ..Emit(.pQ, pGName, .pB)
		Quit
	}
	Set tHop = pQ("h", pH), tFrom = $List(tHop, 1), tTo = $List(tHop, 2), tDir = $List(tHop, 3), tTypes = $List(tHop, 4)
	Set tS = pB(tFrom)
	If $Data(pQ("h", pH, "vl"), tVL) {
		// each end once, in this match's graph (the planner allows this only where paths cannot be told apart)
		If $Data(pQ("vlends", $ListBuild(pGName, tS))) {
			Merge tEnds = pQ("vlends", $ListBuild(pGName, tS))
		} ElseIf '..NamedEnds(.pQ, tTo, tS, tVL, tDir, pGName, .pB, .tEnds) {
			Do ##class(Graph.KG.VarLength).EndsInto(tS, $List(tVL, 3), tDir, $List(tVL, 1), $List(tVL, 2), 0, pGName, .tEnds)
		}
		// a lone variable-length hop counted by count(DISTINCT end): the walk's ends are distinct already, so the count
		// is the number of them that pass the end's checks, with no row emitted or grouped per end (DRKG's D_Q2 did that
		// for 45,993 unchecked ends; SNB IC3, a label and a <> on each of 5,000 ends, spent 30 of its 35 ms there)
		If $Get(pQ("vlcount")) && (pQ("split") = "") {
			// counted for the tests (spec 253): which walks were counted from their ends
			Set ^||IVG.CypherEndsCount = $Get(^||IVG.CypherEndsCount) + 1
			If ..Unchecked(.pQ, tTo, .pB) {
				Set tPass = tEnds
			} Else {
				Set tPass = 0
				For tI = 1:1:tEnds {
					Set:..NodeOK(.pQ, tTo, pKey, pGName, $List(tEnds(tI), 1), .pB) tPass = tPass + 1
				}
			}
			Do:tPass>0 ..GroupCount(.pQ, tPass)
			Quit
		}
		For tI = 1:1:tEnds {
			Quit:pQ("mayfill")&&(pQ("count")>=pQ("limit"))
			// a worker walks its share of the ends; every worker computes them in the same order
			Continue:(pQ("split")="vl")&&(((tI-1)#pQ("parts"))'=pQ("part"))
			Set tM = $List(tEnds(tI), 1)
			Continue:'..NodeOK(.pQ, tTo, pKey, pGName, tM, .pB)
			Set pB(tTo) = tM
			Do ..Walk(.pQ, pH + 1, pKey, pGName, .pB, pUsed)
			Kill pB(tTo)
		}
		Quit
	}
	// a tallied hop (the last, its far node read by nothing but count): its matches are counted, then emitted once
	Set tTally = $Data(pQ("h", pH, "tally"))
	Set:tTally pQ("w") = 0
	// outgoing, its far node checked for nothing, every parallel edge a match: the count is the out-degree, read from
	// Graph.KG.Adj's cache where it holds for the source (DRKG's D_Q1: 23,866 entries walked in 9 ms, 0.1 ms read).
	// A stale or missing entry walks: a read does not fill the cache (Degree would: a lock probe and a store)
	If tTally && (tDir = "out") && pQ("mult") && ..Unchecked(.pQ, tTo, .pB) && '((pH = 1) && (pQ("split") = "h1")) && 'pQ("mayfill") {
		Set tW = 0
		If $ListLength(tTypes) = 0 {
			Set tW = ##class(Graph.KG.Adj).Cached(pKey, tS)
		} Else {
			For tTI = 1:1:$ListLength(tTypes) {
				Set tD = ##class(Graph.KG.Adj).Cached(pKey, tS, $List(tTypes, tTI))
				If tD = "" {
					Set tW = ""
					Quit
				}
				Set tW = tW + tD
			}
		}
		If tW '= "" {
			// counted for the tests (spec 253): which tallies the cache answered
			Set ^||IVG.CypherDegreeTally = $Get(^||IVG.CypherDegreeTally) + 1
			Do:tW>0 ..Emit(.pQ, pGName, .pB, tW)
			Quit
		}
	}
	For tSub = "out", "in" {
		Continue:(tDir '= "both")&&(tDir '= tSub)
		If $ListLength(tTypes) > 0 {
			For tTI = 1:1:$ListLength(tTypes) {
				// a node with no such relationship costs no call (most of a sparse hop's anchors)
				Continue:'$Data(^KG(tSub, pKey, tS, $List(tTypes, tTI)))
				Do ..Neighbours(.pQ, pH, tSub, tDir, pKey, pGName, tS, $List(tTypes, tTI), tTo, .pB, pUsed)
			}
			Continue
		}
		Set tP = ""
		For {
			Set tP = $Order(^KG(tSub, pKey, tS, tP))
			Quit:tP=""
			Do ..Neighbours(.pQ, pH, tSub, tDir, pKey, pGName, tS, tP, tTo, .pB, pUsed)
		}
	}
	Do:tTally&&(pQ("w")>0) ..Emit(.pQ, pGName, .pB, pQ("w"))
}

/// A variable-length hop's ends, when its far node pTo is filtered by an equality (IC1's `f.firstName = $name`) that few
/// nodes hold: those nodes, by the value's index, checked against pS's neighbourhood (VarLength.NamedEnds), rather than
/// every node in reach walked and then filtered. Only where the answer cannot depend on the order ends arrive in (an
/// ORDER BY, an aggregate, or no LIMIT), the walk is not shared out, its minimum is at most 1 and pS is not one of
/// them (its own end needs the walk). 1 when pEnds was filled.
ClassMethod NamedEnds(ByRef pQ, pTo As %Integer, pS As %String, pVL As %List, pDir As %String, pGName As %String, ByRef pB, Output pEnds) As %Boolean [ Private ]
{
	Quit:(pQ("n",pTo,"props")="")||($List(pVL,1)>1)||($Get(pQ("split"))'="")||($Get(pB(pTo))'="") 0
	Quit:'(pQ("ordered")||pQ("agg")||(pQ("limit")<0)) 0
	Set tPair = $List(pQ("n", pTo, "props"), 1), tKey = $List(tPair, 1), tVal = $List(tPair, 2)
	Set:tVal="" tVal = $Char(0)  // the string '', as the anchor binds it
	Set tSQL = "SELECT TOP 1001 s FROM Graph_KG.rdf_props WHERE ""key"" = ? AND val = ?"
	Set tArgs = 2, tArgs(1) = tKey, tArgs(2) = tVal
	If ##class(%Dictionary.CompiledProperty).%ExistsId("Graph.KG.rdfprops||valkey") {
		Set tSQL = tSQL_" AND val_key = ?", tArgs = 3, tArgs(3) = $Extract(tVal, 1, 128)
	}
	// the default graph's rows hold "" or $Char(0), as the install wrote them
	Set tSQL = tSQL_" AND COALESCE(graph_id, '') IN (?, ?)", tArgs = tArgs + 2
	Set tArgs(tArgs - 1) = pGName, tArgs(tArgs) = $Select(pGName = "": $Char(0), 1: pGName)
	Set tRS = ##class(%SQL.Statement).%ExecDirect(, tSQL, tArgs...)
	Quit:tRS.%SQLCODE<0 0
	Set tN = 0
	While tRS.%Next() {
		Set tC = tRS.%GetData(1)
		Return:tC=pS 0
		Set tN = tN + 1, tCands(tN) = tC
	}
	Quit:tN>1000 0
	Do ##class(Graph.KG.VarLength).NamedEnds(pS, $List(pVL, 3), pDir, $List(pVL, 1), $List(pVL, 2), pGName, .tCands, .pEnds)
	// counted for the tests (spec 253): which walks were answered from their named ends
	Set ^||IVG.CypherNamedEnds = $Get(^||IVG.CypherNamedEnds) + 1
	Quit 1
}

/// Whether the plan is one variable-length hop whose RETURN is only count(DISTINCT) of its end, from candidates each in
/// a graph of its own: then each candidate's ends are distinct from every other's (a node is (graph, id)), and a
/// candidate's count is its number of ends.
ClassMethod LoneEndsCount(ByRef pQ) As %Boolean [ Private ]
{
	Quit:(pQ("hops")'=1)||'$Data(pQ("h",1,"vl"))||'pQ("agg")||(pQ("ret")'="") 0
	Set tEnd = $List(pQ("h", 1), 2), tAggs = pQ("aggs")
	For tJ = 1:1:$ListLength(tAggs) {
		Set tA = $List(tAggs, tJ)
		Return:($List(tA,1)'="count_distinct")||($List(tA,2)'=tEnd) 0
	}
	Set tC = ""
	For {
		Set tC = $Order(^||IVG.CypherRun("cand", tC), 1, tCand)
		Quit:tC=""
		Return:$Data(tKeys($List(tCand,1))) 0
		Set tKeys($List(tCand, 1)) = ""
	}
	Quit 1
}

/// Add pN distinct members to every aggregate of the one group a keyless aggregate has (Group's, by count).
ClassMethod GroupCount(ByRef pQ, pN As %Integer) [ Private ]
{
	Set tG = $Get(pQ("g0"))
	If tG = "" {
		Set tG = $Increment(^||IVG.CypherRun("g")), ^||IVG.CypherRun("g", tG) = "[]", pQ("g0") = tG
		Set ^||IVG.CypherRun("grp", $ZCRC("[]", 7), "[]") = tG
	}
	For tJ = 1:1:$ListLength(pQ("aggs")) {
		Do $Increment(^||IVG.CypherRun("g", tG, tJ), pN)
	}
}

/// Whether node pI of the chain is checked for nothing (Graph.KG.Cypher.Gen.Unchecked keeps a copy in step): no label, property, comparison, cross filter or id, and not
/// bound already (a hop closing a cycle on it).
ClassMethod Unchecked(ByRef pQ, pI As %Integer, ByRef pB) As %Boolean [ Private ]
{
	Quit:$Get(pB(pI))'="" 0
	Quit:$Data(pQ("n",pI,"id")) 0
	Quit (pQ("n", pI, "labels") = "") && (pQ("n", pI, "props") = "") && (pQ("n", pI, "cmp") = "") && ($Get(pQ("n", pI, "x")) = "")
}

ClassMethod Neighbours(ByRef pQ, pH, pSub, pDir, pKey, pGName, pS, pP, pTo, ByRef pB, pUsed) [ Private ]
{
	Set tUnique = $List(pQ("h", pH), 5), tTally = $Data(pQ("h", pH, "tally")), tM = ""
	Set tLabOnly = $Data(pQ("n", pTo, "lab"), tLab)
	// a hop that closes the chain on a node it bound already (a cycle) only checks the edge to it
	Set tBound = $Get(pB(pTo)), tOnce = (tBound '= "")
	For {
		If tOnce {
			Quit:tM'=""
			Set tM = tBound
			Continue:'$Data(^KG(pSub, pKey, pS, pP, tM))
		} Else {
			Set tM = $Order(^KG(pSub, pKey, pS, pP, tM))
			Quit:tM=""
		}
		Quit:pQ("mayfill")&&(pQ("count")>=pQ("limit"))
		// "both" reads a self-loop through its out entry only: its in entry is the same relationship
		Continue:(pDir = "both")&&(pSub = "in")&&(tM = pS)
		If (pH = 1) && (pQ("split") = "h1") {
			// a worker's share of the first hop: every worker meets the neighbours in the same order
			Set tPos = $Increment(pQ("h1pos")) - 1
			Continue:(tPos#pQ("parts"))'=pQ("part")
		}
		If tOnce {
			// checked when it was bound
		} ElseIf tLabOnly {
			Set tOK = 1
			For tJ = 1:1:$ListLength(tLab) {
				If '$Data(^KG("label", pKey, $List(tLab, tJ), tM)) {
					Set tOK = 0
					Quit
				}
			}
			Continue:'tOK
		} Else {
			Continue:'..NodeOK(.pQ, pTo, pKey, pGName, tM, .pB)
		}
		If 'tUnique {
			// no other hop could match this relationship: no identity to keep, and parallel ones are counted only
			// where each makes a match
			Set tN = 1
			If pQ("mult") && ($Data(^KG(pSub, pKey, pS, pP, tM)) >= 10) {
				Set tN = 0, tK = ""
				For {
					Set tK = $Order(^KG(pSub, pKey, pS, pP, tM, tK))
					Quit:tK=""
					Set:tK'="#" tN = tN + 1
				}
			}
			If tTally {
				Set pQ("w") = pQ("w") + tN
				Continue
			}
			Set:'tOnce pB(pTo) = tM
			For tI = 1:1:tN {
				Do ..Walk(.pQ, pH + 1, pKey, pGName, .pB, pUsed)
			}
			Kill:'tOnce pB(pTo)
			Continue
		}
		Set tSrc = $Select(pSub = "out": pS, 1: tM), tDst = $Select(pSub = "out": tM, 1: pS)
		Kill tKeys
		If $Data(^KG(pSub, pKey, pS, pP, tM)) < 10 {
			Set tKeys($Char(1)) = ""  // one edge, no ekey (a local array takes no "" subscript)
		} Else {
			Set tK = ""
			For {
				Set tK = $Order(^KG(pSub, pKey, pS, pP, tM, tK))
				Quit:tK=""
				Set:tK'="#" tKeys(tK) = ""
			}
		}
		Set tK = ""
		For {
			Set tK = $Order(tKeys(tK))
			Quit:tK=""
			Set tEdge = $ZCRC($ListBuild(tSrc, pP, tDst, $Select(tK = $Char(1): "", 1: tK)), 7)
			Continue:pUsed[(","_tEdge_",")
			Set:'tOnce pB(pTo) = tM
			Do ..Walk(.pQ, pH + 1, pKey, pGName, .pB, pUsed_tEdge_",")
			Kill:'tOnce pB(pTo)
		}
	}
}

/// One complete match: project it, apply DISTINCT, write it; or, when ordering, file its bindings under their sort keys,
/// so only the rows the LIMIT keeps are projected. Rows equal under DISTINCT have equal sort keys (DISTINCT orders by
/// returned columns only), so EmitSorted's dedupe in sort order is DISTINCT's.
/// pW: how many matches this is (a tallied hop's, see Walk); only aggregates are tallied.
ClassMethod Emit(ByRef pQ, pGName As %String, ByRef pB, pW As %Integer = 1) [ Private ]
{
	If pQ("acc") {
		Set pQ("accw") = pQ("accw") + pW
		Quit
	}
	If pQ("agg") {
		Do ..Group(.pQ, pGName, .pB, pW)
		Quit
	}
	If pQ("ordered") {
		Quit:pQ("limit")=0
		// once the tree is cut, a match whose first key sorts after the k-th row's is never written: not filed, and
		// its other keys not made
		Set tK1 = ..OrderKey(.pQ, pGName, .pB, 1)
		If $Data(pQ("sbound"), tBound) {
			Quit:$Select(pQ("sdesc"): tBound ]] tK1, 1: tK1 ]] tBound)
		}
		Set tBind = $ListBuild(pGName), tV = ""
		For {
			Set tV = $Order(pB(tV), 1, tS)
			Quit:tV=""
			Set tBind = tBind_$ListBuild(tV, tS)
		}
		Set @..SortRef(.pQ, pGName, .pB, tK1)@($Increment(pQ("seq"))) = $ListBuild("b", tBind)
		Do:pQ("trimat")&&($Increment(pQ("sfiled"))>=pQ("trimat")) ..TrimSorted(.pQ)
		Quit
	}
	Set tJSON = ..Project(.pQ, pGName, .pB, 1)
	Quit:..Seen(.pQ, tJSON)
	Quit:..LimitMet(.pQ)  // parallel relationships of one neighbour arrive between the walk's LIMIT checks
	Do ..Out(.pQ, tJSON)
}

/// Under DISTINCT, whether row pJSON was already written (and, if not, remember it); otherwise 0. A typed plan's row
/// is keyed by its values (DistinctKey), an untyped one's by its text.
ClassMethod Seen(ByRef pQ, pJSON As %String) As %Boolean [ Private ]
{
	Quit:'pQ("distinct") 0
	Set tKey = $Select($Get(pQ("typed")): ..DistinctKey(pJSON), 1: pJSON)
	Set tHash = $ZCRC(tKey, 7), tShort = (($Length(tKey) < 250) || (((2 * $Length(tKey)) - $Length($ZStrip(tKey, "*C"))) < 480))
	If tShort {
		Quit:$Data(^||IVG.CypherRun("seen", tHash, tKey)) 1
		Set ^||IVG.CypherRun("seen", tHash, tKey) = ""
		Quit 0
	}
	// a key too long for a subscript (500 8-bit characters, 130 16-bit ones): the keys of its hash, each a node's value
	Set tN = ""
	For {
		Set tN = $Order(^||IVG.CypherRun("seenl", tHash, tN), 1, tE)
		Quit:tN=""
		Return:tE=tKey 1
	}
	Set ^||IVG.CypherRun("seenl", tHash, $Increment(^||IVG.CypherRun("seenl", tHash))) = tKey
	Quit 0
}

/// The DISTINCT key of a typed plan's row pJSON (spec 266 US3): each value's TypedCmp DISTINCT key (SortKey kind "d",
/// the key SQL's typed DISTINCT groups by), one key for values openCypher's DISTINCT keeps as one (1, 1.0 and a ledger
/// float's 1.0; -0.0 and 0.0; NaN), with a time's spelling kept. A string or number
/// is read as Project pushed it (marked text, or a node row's bytes); '' is the empty string; a node, relationship,
/// list or map value Project wrote whole keeps its JSON text.
ClassMethod DistinctKey(pJSON As %String) As %String [ Private ]
{
	Set tKey = "", tIt = ##class(%Library.DynamicArray).%FromJSON(pJSON).%GetIterator()
	While tIt.%GetNext(.tI, .tE, .tT) {
		If (tT = "string") || (tT = "number") {
			// %GetNext hands a JSON number back as text, which SortKey would key as the string: +tE is the number
			Set tKey = tKey _ $ListBuild($Select(tE = "": "l", tT = "number": ##class(Graph.KG.Cypher.TypedCmp).SortKey(+tE, "d"), 1: ##class(Graph.KG.Cypher.TypedCmp).SortKey(tE, "d")))
		} ElseIf tT = "null" {
			Set tKey = tKey _ $ListBuild("z")
		} ElseIf tT = "boolean" {
			Set tKey = tKey _ $ListBuild("m" _ tE)
		} Else {
			Set tKey = tKey _ $ListBuild("x" _ tE.%ToJSON())
		}
	}
	Quit tKey
}

/// Add one match to its group: ^||IVG.CypherRun("g", group) = $Char(1) and the keys' values (KeysJSON), or "[]" for
/// no key; ("g", group, j) = aggregate j.
ClassMethod Group(ByRef pQ, pGName As %String, ByRef pB, pW As %Integer = 1) [ Private ]
{
	Set tG = ..GroupOf(.pQ, pGName, .pB)
	Set tAggs = pQ("aggs")
	For tJ = 1:1:$ListLength(tAggs) {
		Set tA = $List(tAggs, tJ), tW = pW
		If $List(tA, 1) = "count_distinct" {
			// a node is (graph, id): one subscript holding both, which needs no stand-in for the default graph's ""
			Set tNode = $ListBuild(pGName, pB($List(tA, 2))), tW = 1
			Continue:$Data(^||IVG.CypherRun("gd", tG, tJ, tNode))
			Set ^||IVG.CypherRun("gd", tG, tJ, tNode) = ""
		}
		Do $Increment(^||IVG.CypherRun("g", tG, tJ), tW)
	}
}

/// Move a compiled walk's count(DISTINCT) members (Graph.KG.Cypher.Gen: pQ("cgd", group, j, graph subscript, node))
/// to Group's own ^||IVG.CypherRun("gd", group, j, $ListBuild(graph, node)), which spills to IRISTEMP: once the run's
/// arrays hold 200,000 of them, and before Export reads them. From then on the walk adds members there (pQ("cgds")).
ClassMethod SpillDistinct(ByRef pQ) [ Private ]
{
	Set tG = ""
	For {
		Set tG = $Order(pQ("cgd", tG))
		Quit:tG=""
		Set tJ = ""
		For {
			Set tJ = $Order(pQ("cgd", tG, tJ))
			Quit:tJ=""
			Set tK = ""
			For {
				Set tK = $Order(pQ("cgd", tG, tJ, tK))
				Quit:tK=""
				Set tGName = $Select(tK = $Char(0): "", 1: tK), tN = ""
				For {
					Set tN = $Order(pQ("cgd", tG, tJ, tK, tN))
					Quit:tN=""
					Set ^||IVG.CypherRun("gd", tG, tJ, $ListBuild(tGName, tN)) = ""
				}
			}
		}
	}
	Kill pQ("cgd"), pQ("cgdn")
	Set pQ("cgds") = 1
}

/// The group one match falls in (Group's, and a compiled walk's, Graph.KG.Cypher.Gen).
ClassMethod GroupOf(ByRef pQ, pGName As %String, ByRef pB) As %Integer [ Private ]
{
	// the group is a function of the nodes its keys read: projected once per such binding, not once per match;
	// with no key, one group for the whole query, remembered in pQ("g0")
	If pQ("ret") = "" {
		Set tG = $Get(pQ("g0"))
		If tG = "" {
			Set tG = $Increment(^||IVG.CypherRun("g")), ^||IVG.CypherRun("g", tG) = "[]", pQ("g0") = tG
			Set ^||IVG.CypherRun("grp", $ZCRC("[]", 7), "[]") = tG
		}
	} Else {
		// with no hop every match binds another anchor: a binding never recurs, so it is not cached
		Set tG = "", tSig = ""
		If pQ("hops") > 0 {
			Set tSig = $ListBuild(pGName), tVars = pQ("kvars")
			For tJ = 1:1:$ListLength(tVars) {
				Set tSig = tSig_$ListBuild(pB($List(tVars, tJ)))
			}
			Set tG = $Get(^||IVG.CypherRun("gc", tSig))
		}
		If tG = "" {
			// the keys' values as a $List (a number stays a number, a missing value an empty element) find the group
			// without building its JSON, which only a new group needs; a long one goes by its JSON alone
			Set tVals = ..KeyValues(.pQ, pGName, .pB), tShort = (($Length(tVals) < 250) || (((2 * $Length(tVals)) - $Length($ZStrip(tVals, "*C"))) < 480))
			If tShort {
				// a short key's group stores its values, marked, and gets its JSON only when a row or an export reads
				// it (KeysJSON): BI04's 34,054 forum titles, of which LIMIT 10 keeps 10
				Set tG = $Get(^||IVG.CypherRun("grpv", tVals))
				If tG = "" {
					// a group no other key list can equal (an untyped plan's, or one plain text's: Plain, inline for a
					// key of one) is made here, as 4.8.0 made every group; any other is NewGroup's (SC-005)
					If $Get(pQ("typed")) && '(($ListLength(tVals) = 1) && $ListData(tVals, 1) && (($List(tVals, 1) '= "") && ($ListBuild($List(tVals, 1)) = $ListBuild($List(tVals, 1) _ "")) && '($Char(1)_"0123456789-+. P[{"[$Extract($List(tVals, 1))) && ($List(tVals, 1) '= "true") && ($List(tVals, 1) '= "false") && ($List(tVals, 1) '= "NaN"))) {
						Set tG = ..NewGroup(.pQ, tVals)
					} Else {
						Set tG = $Increment(^||IVG.CypherRun("g")), ^||IVG.CypherRun("g", tG) = $Char(1)_tVals
					}
					Set ^||IVG.CypherRun("grpv", tVals) = tG
				}
			} Else {
				// found by its JSON, but stored as its values, as a short key is (4.6.0 R273): the JSON writes a whole
				// $DOUBLE as an integer, so a long key's 5.0 came back 5 (KeysJSON writes the row from the values)
				Set tKeys = ..Project(.pQ, pGName, .pB), tHash = $ZCRC(tKeys, 7)
				If (($Length(tKeys) < 250) || (((2 * $Length(tKeys)) - $Length($ZStrip(tKeys, "*C"))) < 480)) {
					Set tG = $Get(^||IVG.CypherRun("grp", tHash, tKeys))
					If tG = "" {
						Set tG = ..NewGroup(.pQ, tVals), ^||IVG.CypherRun("grp", tHash, tKeys) = tG
					}
				} Else {
					// a JSON too long for a subscript: the JSONs of its hash, each with its group
					Set tN = ""
					For {
						Set tN = $Order(^||IVG.CypherRun("grpl", tHash, tN), 1, tE)
						Quit:tN=""
						If $List(tE, 1) = tKeys { Set tG = $List(tE, 2) Quit }
					}
					If tG = "" {
						Set tG = ..NewGroup(.pQ, tVals)
						Set ^||IVG.CypherRun("grpl", tHash, $Increment(^||IVG.CypherRun("grpl", tHash))) = $ListBuild(tKeys, tG)
					}
				}
			}
			Set:pQ("hops")>0 ^||IVG.CypherRun("gc", tSig) = tG
		}
	}
	Quit tG
}

/// The group of key values pVals (KeyValues' $List) met for the first time: on a typed plan (spec 266 US3) the group of
/// equal values met before, found by GroupKey, as SQL's typed GROUP BY keys a value (CY_SORT_T(x, 'd')): 1 and 1.0
/// one group, the string 'true' and true two; else a new group storing pVals. The caller records pVals for it.
/// A key list of plain text (Plain) equals no other, so it takes 4.8.0's path: no key, no registry (SC-005: a typed
/// key cost 4 to 5 us a group). A typed key list of strings only (a marked-S string) finds and claims the group of its
/// plain twin, the same texts unmarked, which GroupOf finds by its values ("grpv").
ClassMethod NewGroup(ByRef pQ, pVals As %List) As %Integer [ Private ]
{
	Set tTyped = $Get(pQ("typed")), tDK = "", tH = "", tTwin = ""
	Set:tTyped&&..Plain(pVals) tTyped = 0
	If tTyped {
		Set tDK = ..GroupKey(.pQ, pVals), tShort = (($Length(tDK) < 250) || (((2 * $Length(tDK)) - $Length($ZStrip(tDK, "*C"))) < 480))
		If tShort {
			Set tG = $Get(^||IVG.CypherRun("grpd", tDK))
			Quit:tG'="" tG
		} Else {
			Set tH = $ZCRC(tDK, 7), tN = ""
			For {
				Set tN = $Order(^||IVG.CypherRun("grpd", tH, tN), 1, tE)
				Quit:tN=""
				Return:$List(tE, 1)=tDK $List(tE, 2)
			}
		}
		// a key of strings only ("l" and the text, each): the plain twin's values, which may hold a group already
		Set tTwin = $Select(tShort: ..TwinVals(tDK), 1: "")
		If tTwin '= "" {
			Set tG = $Get(^||IVG.CypherRun("grpv", tTwin))
			If tG '= "" {
				Set:tShort ^||IVG.CypherRun("grpd", tDK) = tG
				Set:'tShort ^||IVG.CypherRun("grpd", tH, $Increment(^||IVG.CypherRun("grpd", tH))) = $ListBuild(tDK, tG)
				Quit tG
			}
		}
	}
	Set tG = $Increment(^||IVG.CypherRun("g")), ^||IVG.CypherRun("g", tG) = $Char(1)_pVals
	If tTyped {
		If tShort {
			Set ^||IVG.CypherRun("grpd", tDK) = tG
		} Else {
			Set ^||IVG.CypherRun("grpd", tH, $Increment(^||IVG.CypherRun("grpd", tH))) = $ListBuild(tDK, tG)
		}
		Set:tTwin'="" ^||IVG.CypherRun("grpv", tTwin) = tG
	}
	Quit tG
}

/// Whether key values pVals are plain text, each: an unmarked string whose typed key is "l" and its text (TypedCmp
/// SortKey kind "d" answers so for text that starts with none of $Char(1), a digit, - + . space, P (a duration),
/// [ or { and is none of 'true', 'false', 'NaN'), and not ''. Such a list can equal no other but its marked-S twin
/// (NewGroup claims the twin's group). A value IRIS holds as a number, and unmarked text spelling a number, are not
/// plain: their typed key says what they are. One pass, no call, no global (SC-005).
/// Text is TypedCmp.IsText's test, inline: true for a string of any length (the second byte of a 255+ byte string's
/// $ListBuild is its length, not its type).
ClassMethod Plain(pVals As %List) As %Boolean [ Private ]
{
	For tJ = 1:1:$ListLength(pVals) {
		Return:'$ListData(pVals, tJ) 0
		Set tV = $List(pVals, tJ)
		Return:(tV = "")||'($ListBuild(tV) = $ListBuild(tV _ ""))||($Char(1)_"0123456789-+. P[{"[$Extract(tV)) 0
		Return:((tV = "true") || (tV = "false") || (tV = "NaN")) 0
	}
	Quit 1
}

/// The plain twin of typed key pDK: the texts of a key of strings only ("l" and the text, each, as GroupKey keys a
/// string), as KeyValues holds them unmarked; "" when an item is no string's key or a text is not Plain.
ClassMethod TwinVals(pDK As %String) As %List [ Private ]
{
	Set tTwin = ""
	For tJ = 1:1:$ListLength(pDK) {
		Set tK = $ListGet(pDK, tJ)
		Return:($Extract(tK)'="l")||($Length(tK)<2) ""
		Set tTwin = tTwin_$ListBuild($Extract(tK, 2, *))
	}
	Quit:'..Plain(tTwin) ""
	Quit tTwin
}

/// A typed plan's grouping key of key values pVals: one $ListBuild item a key, a value's TypedCmp DISTINCT key
/// (SortKey kind "d", as DistinctKey keys a row), a node, an id or a substring by its own spelling, a missing value
/// null's "z" and a found '' the empty string's "l". A number, held as one or marked as its text (a ledger float's
/// FloatText), keys by NumKey: the same value the same key, without TypedCmp's preamble (SC-005).
ClassMethod GroupKey(ByRef pQ, pVals As %List) As %String [ Private ]
{
	Set tK = "", tRet = pQ("ret")
	For tJ = 1:1:$ListLength(pVals) {
		If '$ListData(pVals, tJ) {
			Set tK = tK_$ListBuild("z")
			Continue
		}
		Set tV = $List(pVals, tJ), tItem = $ListGet(tRet, tJ)
		If ($ListGet(tItem, 2) = "__node") || ($ListGet(tItem, 2) = "__id") || ($ListGet(tItem, 3) '= "") {
			Set tK = tK_$ListBuild("x"_tV)
		} ElseIf tV = "" {
			Set tK = tK_$ListBuild("l")
		} ElseIf '($ListBuild(tV) = $ListBuild(tV _ "")) {
			Set tK = tK_$ListBuild(..NumKey(tV))
		} ElseIf ($Extract(tV) = $Char(1)) && ($Length(tV) > 2) && ("FIDN" [ $Extract(tV, 2)) {
			// a number marked as its text: a float's (F, D) as its $DOUBLE, an integer's (I, N) as its number
			Set tK = tK_$ListBuild(..NumKey($Select("FD" [ $Extract(tV, 2): $Double($Extract(tV, 3, *)), 1: +$Extract(tV, 3, *))))
		} ElseIf '($Char(1)_"0123456789-+. P[{"[$Extract(tV)) && (tV '= "true") && (tV '= "false") && (tV '= "NaN") {
			// plain text (Plain): its typed key is "l" and the text, without the call (a worker's Export keys each group)
			Set tK = tK_$ListBuild("l"_tV)
		} Else {
			Set tK = tK_$ListBuild(##class(Graph.KG.Cypher.TypedCmp).SortKey(tV, "d"))
		}
	}
	Quit tK
}

/// The grouping key of number pN, an IRIS integer or $DOUBLE: an integer, and a $DOUBLE that is whole, below 1E15 in
/// magnitude, as "i" and that integer (0 and -0.0 as "i0"); any other number (a fraction, NaN, an infinity, a large
/// magnitude) as SortKey.Key's number key, which encodes a value, not a spelling, and never starts with "i".
ClassMethod NumKey(pN As %RawString) As %String [ Private ]
{
	Quit:pN=0 "i0"
	Quit:(($ZAbs(pN) < 1E15) && (pN = (pN \ 1))) "i"_(pN \ 1)
	Quit ##class(Graph.KG.Cypher.SortKey).Key(pN, "number")
}

/// A label scan with no hop whose matches are only counted, grouped by the scanned node's properties (BI01's shape),
/// in one loop: NodeOK's label checks and comparisons and KeyValues' keys, each property read inline (one $Order and
/// one $ListGet) and once per node, the counts kept in a local array by the keys' values, and each group made once, by
/// Group with its count as the weight. A ranged worker reads its chunks (pQ("chunk", i), see RunA); otherwise pPos is
/// the scan position RunA's split counts (a worker takes every pParts-th). The groups are the per-node path's; they are
/// made in key order, not the order first met, which only an unordered LIMIT or a tie at an ORDER BY's LIMIT can show.
ClassMethod ScanGroups(ByRef pQ, pI As %Integer, pKey, pGName As %String, pLabel As %String, ByRef pPos As %Integer, pPart As %Integer, pParts As %Integer) [ Private ]
{
	Set tIdx = pQ("pidx"), tData = pQ("pdata"), tSlot = pQ("pslot"), tGK = $Select(pGName = "": $Char(0), 1: pGName)
	Set tLab = pQ("n", pI, "labels"), tX = pQ("n", pI, "cmp"), tRet = pQ("ret")
	Set tSplit = (pQ("split") = "scan") && 'pQ("ranged")
	For tCh = 1:1:pQ("chunks") {
		Set $ListBuild(tS, tHi) = pQ("chunk", tCh)
		For {
			Set tS = $Order(^KG("label", pKey, pLabel, tS))
			Quit:tS=""
			Quit:(tHi'="")&&(tS]]tHi)
			Set pPos = pPos + 1
			Continue:tSplit&&((pPos#pParts)'=pPart)
			Set tOK = 1
			For tJ = 1:1:$ListLength(tLab) {
				Continue:$List(tLab, tJ)=pLabel
				If '$Data(^KG("label", pKey, $List(tLab, tJ), tS)) { Set tOK = 0 Quit }
			}
			Continue:'tOK
			Kill tV
			For tJ = 1:1:$ListLength(tX) {
				Set tC = $List(tX, tJ), tProp = $List(tC, 1), tOp = $List(tC, 2), tArg = $List(tC, 3)
				Set tId = $Order(@tIdx@(tGK, tS, tProp, ""))
				If tId = "" { Set tOK = 0 Quit }
				Set tVal = $ListGet($Get(@tData@(tId)), tSlot)
				Set:tVal=$Char(0) tVal = ""  // a stored '' (Props.Get)
				Set tV(tProp) = tVal
				If pQ("typed") {
					// by kind (TypedOK's comparison)
					If ('..TypedVal(pGName, tS, tProp, .tTV)) || ('##class(Graph.KG.Cypher.TypedCmp).Cmp(tTV, "v", $Char(1)_"S"_tArg, "v", tOp)) { Set tOK = 0 Quit }
				} ElseIf '$Case(tOp, "=": tVal = tArg, "<>": tVal '= tArg, "<": tArg ]] tVal, ">": tVal ]] tArg, "<=": '(tVal ]] tArg), : '(tArg ]] tVal)) { Set tOK = 0 Quit }
			}
			Continue:'tOK
			Set tVals = ""
			For tJ = 1:1:$ListLength(tRet) {
				Set tItem = $List(tRet, tJ), tProp = $List(tItem, 2)
				If tProp = "__node" {
					Set tVals = tVals_$ListBuild($ListBuild(pGName, tS))
					Continue
				}
				If tProp = "__id" {
					// the id, marked as a string as a substring is (KeyValues)
					Set tVals = tVals_$ListBuild("s"_tS)
					Continue
				}
				If '$Data(tV(tProp), tVal) {
					Set tId = $Order(@tIdx@(tGK, tS, tProp, ""))
					If tId = "" {
						Set tVals = tVals_$ListBuild()
						Continue
					}
					Set tVal = $ListGet($Get(@tData@(tId)), tSlot)
					Set:tVal=$Char(0) tVal = ""  // a stored '' (Props.Get)
				}
				If ($ListGet(tItem, 3) = "") && ($Case($Extract(tVal), "": 1, "[": 1, "{": 1, $Char(1): 1, $Char(0): (tVal = $Char(0)), "t": (tVal = "true"), "f": (tVal = "false"), "n": (tVal = "nan"), "i": (tVal = "inf"), "-": (((tVal = "-inf") || (($Find("0123456789", $Extract(tVal, 2)) > 1) && ($Find(tVal, ".") + $Find(tVal, "e")))) && ($ListBuild(tVal) = $ListBuild(tVal _ ""))), : (($Find("0123456789", $Extract(tVal)) > 1) && ($Find(tVal, ".") + $Find(tVal, "e")) && ($ListBuild(tVal) = $ListBuild(tVal _ ""))))) {
					Set tF = 1, tVal = ..Typed(pGName, tS, tProp, tVal, .tF)
					If 'tF {
						Set tVals = tVals_$ListBuild()
						Continue
					}
				}
				Set:$ListGet(tItem,3)'="" tVal = "s"_..Substring(tVal, $List(tItem, 3))
				Set tVals = tVals_$ListBuild(tVal)
			}
			If $Length(tVals) >= 400 {
				// too long for a subscript: grouped at once, as the per-node path does
				Kill tB
				Set tB(pI) = tS
				Do ..Group(.pQ, pGName, .tB, 1)
				Continue
			}
			// "k" first: an ungrouped count has no keys, and "" is no subscript
			Set tK = "k"_tVals, tN = $Get(tCount(tK)) + 1, tCount(tK) = tN
			If tN = 1 {
				Set tRep(tK) = tS
				// near-unique keys would hold a local entry per node: past 50,000 the counts go to Group (^||, which spills
				// to IRISTEMP) and start again; Group adds a key's later counts to its group
				If $Increment(tDistinct) >= 50000 {
					Do ..ScanGroupsFlush(.pQ, pI, pGName, .tCount, .tRep)
					Set tDistinct = 0
				}
			}
		}
	}
	Do ..ScanGroupsFlush(.pQ, pI, pGName, .tCount, .tRep)
}

/// ScanGroups' counts so far, each key's made a group (or added to its group) by Group with the count as the weight.
ClassMethod ScanGroupsFlush(ByRef pQ, pI As %Integer, pGName As %String, ByRef pCount, ByRef pRep) [ Private ]
{
	Set tK = ""
	For {
		Set tK = $Order(pCount(tK), 1, tN)
		Quit:tK=""
		Kill tB
		Set tB(pI) = pRep(tK)
		Do ..Group(.pQ, pGName, .tB, tN)
	}
	Kill pCount, pRep
}

/// An aggregate over an aggregate: the first stage's groups (^||IVG.CypherRun("g")) become rows, filtered by the
/// stage's WHERE (a column against a number), and are grouped again by the RETURN's keys, its counts made over the
/// rows; the second stage's groups replace the first's, and its columns and order pQ's, so EmitGroups writes them.
ClassMethod Stage2(pStage As %DynamicObject, ByRef pQ) [ Private ]
{
	Set tKeys = pStage.%Get("keys"), tWhere = pStage.%Get("where"), tAggs = pStage.%Get("aggs")
	Set tG = ""
	For {
		Set tG = $Order(^||IVG.CypherRun("g", tG))
		Quit:tG=""
		// the first-stage row (pQ's columns are still the first stage's)
		Set tRow = ..GroupRow(.pQ, tG)
		Set tOK = 1, tIter = tWhere.%GetIterator()
		While tOK && tIter.%GetNext(.tW, .tCond) {
			Set tV = tRow.%Get(tCond.%Get(0)), tOp = tCond.%Get(1), tN = tCond.%Get(2)
			If '$IsValidNum(tV) {
				Set tOK = 0
			} Else {
				Set tOK = $Case(tOp, "<": tV < tN, "<=": tV <= tN, ">": tV > tN, ">=": tV >= tN, "=": tV = tN, : tV '= tN)
			}
		}
		Continue:'tOK
		Set tK2 = ##class(%Library.DynamicArray).%New(), tIter = tKeys.%GetIterator()
		While tIter.%GetNext(.tW, .tCol) {
			If tRow.%GetTypeOf(tCol) = "null" {
				Do tK2.%Push("", "null")
			} Else {
				Do tK2.%Push(tRow.%Get(tCol))
			}
		}
		Set tKey2 = tK2.%ToJSON(), tHash = $ZCRC(tKey2, 7), tG2 = $Get(^||IVG.CypherRun("grp2", tHash, tKey2))
		If tG2 = "" {
			Set tG2 = $Increment(^||IVG.CypherRun("g2")), ^||IVG.CypherRun("grp2", tHash, tKey2) = tG2
			Set ^||IVG.CypherRun("g2", tG2) = tKey2
		}
		Set tIter = tAggs.%GetIterator()
		While tIter.%GetNext(.tW, .tA) {
			Set tJ = tW + 1
			If tA.%Get("kind") = "count_distinct" {
				// count(DISTINCT) skips nulls; a value is its JSON (a node's identity) or its text
				Set tV = tRow.%Get(tA.%Get("col"))
				Set tV = $Select($IsObject(tV): tV.%ToJSON(), tRow.%GetTypeOf(tA.%Get("col")) = "null": "", 1: "v"_tV)
				Continue:tV=""
				Continue:$Data(^||IVG.CypherRun("g2d", tG2, tJ, tV))
				Set ^||IVG.CypherRun("g2d", tG2, tJ, tV) = ""
			}
			Do $Increment(^||IVG.CypherRun("g2", tG2, tJ))
		}
	}
	Kill ^||IVG.CypherRun("g"), ^||IVG.CypherRun("grp"), ^||IVG.CypherRun("grpl")
	Merge ^||IVG.CypherRun("g") = ^||IVG.CypherRun("g2")
	Kill ^||IVG.CypherRun("g2"), ^||IVG.CypherRun("g2d"), ^||IVG.CypherRun("grp2")
	// the second stage's columns, order and keys: EmitGroups reads these
	Set pQ("cols") = "", tIter = pStage.%Get("cols").%GetIterator()
	While tIter.%GetNext(.tW, .tC) { Set pQ("cols") = pQ("cols")_$ListBuild($ListBuild(tC.%Get(0), tC.%Get(1))) }
	Set pQ("ord") = "", tIter = pStage.%Get("order").%GetIterator()
	While tIter.%GetNext(.tW, .tO) { Set pQ("ord") = pQ("ord")_$ListBuild($ListBuild(tO.%Get(0), "", ''tO.%Get(1))) }
	Set pQ("ret") = $Select(tKeys.%Size() > 0: "keys", 1: "")
}

/// Write one row per group (with no grouping key, one row even when nothing matched), through the sort tree when the
/// query orders: an ORDER BY item names a RETURN column, keyed by the SQL path's sort key as SortRef does.
ClassMethod EmitGroups(ByRef pQ) [ Private ]
{
	If (pQ("ret") = "") && '$Data(^||IVG.CypherRun("g")) {
		Set ^||IVG.CypherRun("g") = 1, ^||IVG.CypherRun("g", 1) = "[]"
	}
	Set tCols = pQ("cols"), tOrd = pQ("ord"), tN = $ListLength(tOrd), tG = ""
	// LIMIT k behind a count that orders first: the k-th best count bounds the groups worth sorting (ties included)
	Set tBound = "", tFirst = $Select(tN > 0: $List(tCols, $List($List(tOrd, 1), 1) + 1), 1: "")
	If (pQ("limit") >= 0) && (tFirst '= "") && ($List(tFirst, 1) = "a") {
		Set tDesc = $List($List(tOrd, 1), 3), tA = $List(tFirst, 2) + 1
		For {
			Set tG = $Order(^||IVG.CypherRun("g", tG))
			Quit:tG=""
			Do $Increment(^||IVG.CypherRun("top", +$Get(^||IVG.CypherRun("g", tG, tA))))
		}
		Set tV = "", tSeen = 0
		For {
			Set tV = $Order(^||IVG.CypherRun("top", tV), $Select(tDesc: -1, 1: 1), tHere)
			Quit:tV=""
			Set tSeen = tSeen + tHere, tBound = tV
			Quit:tSeen>=pQ("limit")
		}
		Kill ^||IVG.CypherRun("top")
	}
	For {
		Set tG = $Order(^||IVG.CypherRun("g", tG), 1, tKeyJSON)
		Quit:tG=""
		If tBound '= "" {
			Set tV = +$Get(^||IVG.CypherRun("g", tG, tA))
			Continue:$Select(tDesc: tV < tBound, 1: tV > tBound)
		}
		If tN = 0 {
			Quit:..LimitMet(.pQ)
			Set ^||IVG.CypherOut(pQ("tag"), $Increment(pQ("count"))) = ..GroupRow(.pQ, tG, 1).%ToJSON()
			Continue
		}
		// the group files under its sort keys, its row built only if the LIMIT keeps it (EmitSorted): a count sorts as
		// the number it is (a column of counts holds nothing else), a key by the SQL path's CYSORTKEY ("" for null,
		// which it files last, as it does a null)
		Set tKeys = ""
		For tJ = 1:1:tN {
			Set tC = $List(tCols, $List($List(tOrd, tJ), 1) + 1), tI = $List(tC, 2)
			If $List(tC, 1) = "a" {
				Set tSub(tJ) = +$Get(^||IVG.CypherRun("g", tG, tI + 1))
				Continue
			}
			Set tKV = ..KeyFound(.pQ, tKeyJSON, tI, .tKeys, .tF)
			// a typed plan's found '' is the empty string, keyed "l"; "" alone is a missing key, null's "z"
			Set:$Get(pQ("typed"))&&tF&&(tKV="") tKV = $Char(0)
			// a typed plan's unmarked key by its bytes, as the SQL path's CY_SORT_T(CY_TYPED_ID(...), 'v')
			Set tSub(tJ) = $Select($Extract(tKV) = $Char(1): ..TKey(tKV), $Get(pQ("typed")): $Select(tKV = "": "z", $Extract(tKV) = "[": ##class(Graph.KG.Cypher.TypedCmp).SortKey(tKV, "v"), ($ListBuild(tKV) = $ListBuild(tKV _ "")) && ($IsValidNum(tKV) || (tKV = "NaN") || (tKV?.1(1"-",1"+")1(1.N.1(1".".N),1"."1.N).1(1(1"E",1"e").1(1"+",1"-")1.N))): "l" _ tKV, 1: ##class(Graph.KG.Cypher.SortKey).Key(tKV, "x")), 1: ##class(Graph.KG.Cypher.SortKey).Key(tKV, "x"))
		}
		Set tSeq = $Increment(pQ("seq")), tEntry = $ListBuild("g", tG)
		If tN = 1 {
			Set ^||IVG.CypherRun("sort", tSub(1), tSeq) = tEntry
		} ElseIf tN = 2 {
			Set ^||IVG.CypherRun("sort", tSub(1), tSub(2), tSeq) = tEntry
		} ElseIf tN = 3 {
			Set ^||IVG.CypherRun("sort", tSub(1), tSub(2), tSub(3), tSeq) = tEntry
		} Else {
			Set tRef = $Name(^||IVG.CypherRun("sort"))
			For tJ = 1:1:tN {
				Set tRef = $Name(@tRef@(tSub(tJ)))
			}
			Set @tRef@(tSeq) = tEntry
		}
	}
	Do:tN>0 ..EmitSorted(.pQ, $Name(^||IVG.CypherRun("sort")), 1)
}

/// A group's keys as JSON, the form Project makes, from what Group stored: the JSON itself, or $Char(1) and the keys'
/// values as KeyValues lists them (a node as $ListBuild(graph, id), a substring "s" and its text, a missing value an
/// empty element), which keep a number a number and a string a string.
/// Key pI (0-based) of a group stored as pStored (Group's form: JSON, or $Char(1) and the keys' $List), as the value
/// KeysJSON's row holds there ("" for null): for a stored $List read from it, with no JSON made and parsed again
/// (BI04's 11,802 groups: half its time), else from the parsed row, kept in pKeys for the group's other keys.
ClassMethod KeyValue(ByRef pQ, pStored As %String, pI As %Integer, ByRef pKeys) As %String [ Private ]
{
	Quit ..KeyFound(.pQ, pStored, pI, .pKeys)
}

/// Key pI of a group's stored keys pStored, as KeyValue answers it; pFound is 0 for a missing (null) key, which
/// answers "" as a found '' does.
ClassMethod KeyFound(ByRef pQ, pStored As %String, pI As %Integer, ByRef pKeys, Output pFound As %Boolean) As %String [ Private ]
{
	Set pFound = 1
	// only Group stores the $List form, with pQ("ret") its keys (a second stage's groups are JSON: Stage2)
	Set tItem = $Select($Extract(pStored) = $Char(1): $List(pQ("ret"), pI + 1), 1: "")
	If (tItem '= "") && ($List(tItem, 2) '= "__node") {
		Set tVals = $Extract(pStored, 2, *)
		If '$ListData(tVals, pI + 1) {
			Set pFound = 0
			Quit ""
		}
		// a substring key and an id are stored marked as a string ("s" and its value)
		Quit:($ListGet(tItem,3)'="")||($List(tItem,2)="__id") $Extract($List(tVals, pI + 1), 2, *)
		Quit $List(tVals, pI + 1)
	}
	Set:'$IsObject($Get(pKeys)) pKeys = ##class(%Library.DynamicArray).%FromJSON(..KeysJSON(.pQ, pStored))
	If pKeys.%GetTypeOf(pI) = "null" {
		Set pFound = 0
		Quit ""
	}
	Quit pKeys.%Get(pI)
}

ClassMethod KeysJSON(ByRef pQ, pStored As %String, pOut As %Boolean = 0) As %String [ Private ]
{
	Quit:$Extract(pStored)'=$Char(1) pStored
	Set tVals = $Extract(pStored, 2, *), tRet = pQ("ret"), tRow = ##class(%Library.DynamicArray).%New()
	For tJ = 1:1:$ListLength(tRet) {
		Set tItem = $List(tRet, tJ)
		If '$ListData(tVals, tJ) {
			Do tRow.%Push("", "null")
		} ElseIf $List(tItem, 2) = "__node" {
			Set tNode = $List(tVals, tJ)
			Do tRow.%Push(##class(%Library.DynamicArray).%New().%Push($List(tNode, 1)).%Push($List(tNode, 2)))
		} ElseIf ($ListGet(tItem, 3) '= "") || ($List(tItem, 2) = "__id") {
			Do tRow.%Push($Extract($List(tVals, tJ), 2, *), "string")
		} ElseIf pOut || ($Extract($List(tVals, tJ)) = $Char(1)) {
			Do ..PushOut(tRow, $List(tVals, tJ))
		} Else {
			Do tRow.%Push($List(tVals, tJ))
		}
	}
	Quit tRow.%ToJSON()
}

/// Group pG's row over pQ's columns: its keys in their stored types, its aggregates as counted.
ClassMethod GroupRow(ByRef pQ, pG As %Integer, pOut As %Boolean = 0) As %Library.DynamicArray [ Private ]
{
	Set tCols = pQ("cols"), tKeys = ##class(%Library.DynamicArray).%FromJSON(..KeysJSON(.pQ, ^||IVG.CypherRun("g", pG), pOut))
	Set tRow = ##class(%Library.DynamicArray).%New()
	For tJ = 1:1:$ListLength(tCols) {
		Set tC = $List(tCols, tJ), tI = $List(tC, 2)
		If $List(tC, 1) = "a" {
			Do tRow.%Push(+$Get(^||IVG.CypherRun("g", pG, tI + 1)))
		} ElseIf tKeys.%GetTypeOf(tI) = "null" {
			Do tRow.%Push("", "null")
		} Else {
			Do tRow.%Push(tKeys.%Get(tI))
		}
	}
	Quit tRow
}

/// The sort tree node a match files under: one level per ORDER BY item, keyed by the SQL path's own sort key
/// (Graph_KG.CY_SORT_KEY), so the order is the SQL path's. pK1 is the first item's key, already made.
ClassMethod SortRef(ByRef pQ, pGName As %String, ByRef pB, pK1 As %String) As %String [ Private ]
{
	Set tRef = $Name(^||IVG.CypherRun("sort", pK1))
	For tJ = 2:1:$ListLength(pQ("ord")) {
		Set tRef = $Name(@tRef@(..OrderKey(.pQ, pGName, .pB, tJ)))
	}
	Quit tRef
}

/// ORDER BY item pJ's sort key for one match.
ClassMethod OrderKey(ByRef pQ, pGName As %String, ByRef pB, pJ As %Integer) As %String [ Private ]
{
	Set tItem = $List(pQ("ord"), pJ)
	// the id sorts as the SQL path's CY_SORT_KEY(node_id, 'x') does: a number-like id as the number
	Quit:$List(tItem,2)="__id" ##class(Graph.KG.Cypher.SortKey).Key(pB($List(tItem, 1)), "x")
	Set tVal = ##class(Graph.KG.Cypher.Props).Get(pGName, pB($List(tItem, 1)), $List(tItem, 2), .tFound)
	// SC-005: an IRIS number, and text starting with a character no marked text, number, time, NaN or 'true', 'false',
	// 'nan', 'inf' starts with, key as 4.8.0's call does, on a typed plan too: the typed work below is for the rest
	Quit:(tFound && ('($ListBuild(tVal) = $ListBuild(tVal _ "")) || ((tVal '= "") && '($Char(0, 1)_"[{-+. 0123456789tfniN"[$Extract(tVal))))) ##class(Graph.KG.Cypher.SortKey).Key(tVal, "x")
	If tFound && ($Case($Extract(tVal), "": 1, "[": 1, "{": 1, $Char(1): 1, $Char(0): (tVal = $Char(0)), "t": (tVal = "true"), "f": (tVal = "false"), "n": (tVal = "nan"), "i": (tVal = "inf"), "-": (((tVal = "-inf") || (($Find("0123456789", $Extract(tVal, 2)) > 1) && ($Find(tVal, ".") + $Find(tVal, "e")))) && ($ListBuild(tVal) = $ListBuild(tVal _ ""))), : (($Find("0123456789", $Extract(tVal)) > 1) && ($Find(tVal, ".") + $Find(tVal, "e")) && ($ListBuild(tVal) = $ListBuild(tVal _ ""))))) {
		Set tVal = ..Typed(pGName, pB($List(tItem, 1)), $List(tItem, 2), tVal, .tFound)
		Return:tFound&&($Extract(tVal)=$Char(1)) ..TKey(tVal)
	}
	Quit:'tFound "z"
	// a typed plan reads an unmarked value by its bytes, as CY_SORT_ID does; a stored '' (Props.Get's "") is ''
	If $Get(pQ("typed")) {
		Set:tVal="" tVal = $Char(0)
		// TypedCmp.SortKey(tVal, "v") in one call (tests/unit/test_266_native_guard.py holds the two to one rule)
		Quit $Select(tVal = "": "z", $Extract(tVal) = "[": ##class(Graph.KG.Cypher.TypedCmp).SortKey(tVal, "v"), ($ListBuild(tVal) = $ListBuild(tVal _ "")) && ($IsValidNum(tVal) || (tVal = "NaN") || (tVal?.1(1"-",1"+")1(1.N.1(1".".N),1"."1.N).1(1(1"E",1"e").1(1"+",1"-")1.N))): "l" _ tVal, 1: ##class(Graph.KG.Cypher.SortKey).Key(tVal, "x"))
	}
	Quit ##class(Graph.KG.Cypher.SortKey).Key(tVal, "x")
}

/// Cut the sort tree back to its first pQ("limit") rows in the order EmitSorted writes them. A later match only files
/// after rows of equal keys (its sequence number is higher), so a row cut can never come back into the first k. With k
/// rows kept, the k-th row's first key bounds what Emit files from then on (pQ("sbound")).
ClassMethod TrimSorted(ByRef pQ) [ Private ]
{
	Set tLeft = pQ("limit"), tRef = $Name(^||IVG.CypherRun("sort"))
	Do ..TrimLevel(.pQ, tRef, 1, .tLeft)
	Set pQ("sfiled") = pQ("limit") - tLeft
	Set tLast = $Order(@tRef@(""), $Select(pQ("sdesc"): 1, 1: -1))
	Set:(tLeft=0)&&(tLast'="") pQ("sbound") = tLast
	// test hook: the cuts made in this process, read by test_253_ordered_trim_e2e
	Do $Increment(^||IVG.CypherTrims)
}

/// TrimSorted's walk of one level of the sort tree, in EmitSorted's order: once pLeft rows are counted, every later
/// node goes.
ClassMethod TrimLevel(ByRef pQ, pRef As %String, pLevel As %Integer, ByRef pLeft As %Integer) [ Private ]
{
	Set tN = $ListLength(pQ("ord")), tStep = 1
	Set:(pLevel<=tN)&&$List($List(pQ("ord"), pLevel), 3) tStep = -1
	Set tK = ""
	For {
		Set tK = $Order(@pRef@(tK), tStep)
		Quit:tK=""
		If pLeft <= 0 {
			Kill @pRef@(tK)
			Continue
		}
		If pLevel <= tN {
			Do ..TrimLevel(.pQ, $Name(@pRef@(tK)), pLevel + 1, .pLeft)
		} Else {
			Set pLeft = pLeft - 1
		}
	}
}

/// The grouping keys' values for one match, as a $List: what Project writes as JSON, without the JSON. A node key is
/// $ListBuild(graph, node); a missing property an empty element.
ClassMethod KeyValues(ByRef pQ, pGName As %String, ByRef pB) As %List [ Private ]
{
	Set tVals = "", tRet = pQ("ret")
	For tJ = 1:1:$ListLength(tRet) {
		Set tItem = $List(tRet, tJ)
		If $List(tItem, 2) = "__node" {
			Set tVals = tVals_$ListBuild($ListBuild(pGName, pB($List(tItem, 1))))
			Continue
		}
		Set tVar = $List(tItem, 1), tS = pB(tVar), tProp = $List(tItem, 2), tFound = 1
		If tProp = "__id" {
			// the id is a string, whatever it looks like: marked as a substring is
			Set tVals = tVals_$ListBuild("s"_tS)
			Continue
		}
		If $Data(pQ("pv", tVar, tProp), tM) && ($List(tM, 2) = tS) && ($List(tM, 1) = pGName) {
			// read by NodeOK for this very node
			Set tVal = $List(tM, 3)
		} ElseIf pQ("pd") {
			Set tId = $Order(@pQ("pidx")@($Select(pGName = "": $Char(0), 1: pGName), tS, tProp, ""))
			Set tFound = (tId '= "")
			Set:tFound tVal = $ListGet($Get(@pQ("pdata")@(tId)), pQ("pslot"))
			Set:tFound&&(tVal=$Char(0)) tVal = ""  // a stored '' (Props.Get)
		} Else {
			Set tVal = ##class(Graph.KG.Cypher.Props).Get(pGName, tS, tProp, .tFound)
		}
		If tFound && ($ListGet(tItem, 3) = "") && ($Case($Extract(tVal), "": 1, "[": 1, "{": 1, $Char(1): 1, $Char(0): (tVal = $Char(0)), "t": (tVal = "true"), "f": (tVal = "false"), "n": (tVal = "nan"), "i": (tVal = "inf"), "-": (((tVal = "-inf") || (($Find("0123456789", $Extract(tVal, 2)) > 1) && ($Find(tVal, ".") + $Find(tVal, "e")))) && ($ListBuild(tVal) = $ListBuild(tVal _ ""))), : (($Find("0123456789", $Extract(tVal)) > 1) && ($Find(tVal, ".") + $Find(tVal, "e")) && ($ListBuild(tVal) = $ListBuild(tVal _ ""))))) {
			Set tVal = ..Typed(pGName, tS, tProp, tVal, .tFound)
		}
		If 'tFound {
			Set tVals = tVals_$ListBuild()
			Continue
		}
		// a substring is a string, whatever it looks like
		Set:$ListGet(tItem,3)'="" tVal = "s"_..Substring(tVal, $List(tItem, 3))
		Set tVals = tVals_$ListBuild(tVal)
	}
	Quit tVals
}

/// Stored value pVal of node value (pGName, pS, pKey), as Props.Get answers it (or with a stored '' as $Char(0)), in
/// the form the executor carries a typed value in (spec 266; FR-026 exempts this class, spec Clarifications
/// 2026-12-09): pVal itself when its bytes read as it is, else $Char(1), its marker's letter (S B I F L M) and its
/// stored text. Callers look the marker up only behind the row readers' guard (typed_kinds.node_guard: '', 'true',
/// 'false', text starting [ { or $Char(1), and string text of a ledger float's FloatText shape, typed_kinds.
/// node_float_guard_os: nan, inf, -inf, or a digit after an optional - with a . or an e in the text). Unmarked text
/// starting $Char(1) is a string, as CY_TYPED_T reads it. A marker Z (null) sets pFound to 0. PushOut writes the form as CY_TYPED_T marks it; TKey sorts it as CY_SORT_T does.
ClassMethod Typed(pGName As %String, pS As %String, pKey As %String, pVal As %String, ByRef pFound As %Boolean) As %String [ Private ]
{
	Quit:(pS="")||(pKey="") pVal
	Set tM = $Get(^IVG.PropType($Select(pGName = "": $Char(0), 1: pGName), pS, pKey))
	If tM = "" {
		Quit:$Extract(pVal)'=$Char(1) pVal
		Set tM = "S"
	} ElseIf tM = "Z" {
		Set pFound = 0
		Quit ""
	}
	// a stored $Char(0) marked S is the one-character string (TypedProps.GetT)
	Quit $Char(1)_tM_$Select((pVal = "") && (tM = "S"): $Char(0), 1: pVal)
}

/// The sort key of a typed value pV (Typed's form, or the form PushOut writes, which a second stage's keys hold):
/// TypedCmp.SortKey's, the key Graph_KG.CY_SORT_T writes.
ClassMethod TKey(pV As %String) As %String [ Private ]
{
	Quit ##class(Graph.KG.Cypher.TypedCmp).SortKey(pV, "")
}

/// A key's function pFn, $ListBuild("substring", start, length or -1), of value pVal: the SQL path's
/// SUBSTRING(val, start + 1, length), a string. KeyValues and Project both take it, so they agree on every value.
ClassMethod Substring(pVal As %String, pFn As %List) As %String [ Private ]
{
	Set tStart = $List(pFn, 2) + 1, tLen = $List(pFn, 3)
	Quit:tLen<0 $Extract(pVal, tStart, *)
	Quit $Extract(pVal, tStart, tStart + tLen - 1)
}

/// Push stored value pVal onto result row pRow (4.6.0 R263). JSON writes a $DOUBLE that is whole as an integer (5.0 as
/// 5, 1E20 as 100000000000000000000), so the native path answered RETURN n.g of a stored 5.0 as 5 where the SQL path
/// (CY_TYPED) answers 5.0: a $DOUBLE goes as CY_TYPED marks it, $Char(1) "D" and its text, and a string that begins
/// with $Char(1) as $Char(1) "S" and itself (Typed reads it so); the engine decodes both (prop_values.decode_typed_text,
/// the columns the SQL path reads through CY_TYPED). A value Typed read with its marker is pushed as CY_TYPED_T marks it
/// (spec 266). Anything else is pushed untyped, as before. Text of any length is text (typed_kinds.LB_TYPE_OS:
/// $ListBuild's second byte alone is a long string's length). Only rows written out use it: group keys and the second stage's rows compare
/// the values themselves.
ClassMethod PushOut(pRow As %Library.DynamicArray, pVal As %String) [ Private ]
{
	Set tT = $Select($ListBuild(pVal) = $ListBuild(pVal _ ""): 1, 1: $ASCII($ListBuild(pVal), 2))
	If (tT = 8) || (tT = 9) {
		Do pRow.%Push($Char(1)_"D"_pVal, "string")
		Quit
	}
	If $Extract(pVal) = $Char(1) {
		// a value Typed read: $Char(1), its marker's letter as CY_TYPED_T spells it (S a string, J a boolean, list or
		// map's JSON, N an integer, D a float), and its text
		Do pRow.%Push($Char(1)_$Case($Extract(pVal, 2), "B": "J", "L": "J", "M": "J", "I": "N", "F": "D", : $Extract(pVal, 2))_$Extract(pVal, 3, *), "string")
		Quit
	}
	Do pRow.%Push(pVal)
}

/// The RETURN row of one match, as JSON: each value keeps its stored type (the SQL driver reports a numeric `val` as a
/// number); a missing property is null.
ClassMethod Project(ByRef pQ, pGName As %String, ByRef pB, pOut As %Boolean = 0) As %String [ Private ]
{
	Set tRow = ##class(%Library.DynamicArray).%New(), tRet = pQ("ret")
	For tJ = 1:1:$ListLength(tRet) {
		Set tItem = $List(tRet, tJ)
		If $List(tItem, 2) = "__node" {
			// a first-stage key that is the node itself: its identity, [graph, id]
			Do tRow.%Push(##class(%Library.DynamicArray).%New().%Push(pGName).%Push(pB($List(tItem, 1))))
			Continue
		}
		If $List(tItem, 2) = "__id" {
			// `x.node_id`: the id, a string (a subscript that looks like a number comes back from $Order as one)
			Do tRow.%Push(pB($List(tItem, 1)), "string")
			Continue
		}
		Set tVal = ##class(Graph.KG.Cypher.Props).Get(pGName, pB($List(tItem, 1)), $List(tItem, 2), .tFound)
		If tFound && ($ListGet(tItem, 3) = "") && ($Case($Extract(tVal), "": 1, "[": 1, "{": 1, $Char(1): 1, $Char(0): (tVal = $Char(0)), "t": (tVal = "true"), "f": (tVal = "false"), "n": (tVal = "nan"), "i": (tVal = "inf"), "-": (((tVal = "-inf") || (($Find("0123456789", $Extract(tVal, 2)) > 1) && ($Find(tVal, ".") + $Find(tVal, "e")))) && ($ListBuild(tVal) = $ListBuild(tVal _ ""))), : (($Find("0123456789", $Extract(tVal)) > 1) && ($Find(tVal, ".") + $Find(tVal, "e")) && ($ListBuild(tVal) = $ListBuild(tVal _ ""))))) {
			Set tVal = ..Typed(pGName, pB($List(tItem, 1)), $List(tItem, 2), tVal, .tFound)
		}
		If 'tFound {
			Do tRow.%Push("", "null")
		} ElseIf $ListGet(tItem, 3) '= "" {
			Do tRow.%Push(..Substring(tVal, $List(tItem, 3)), "string")
		} ElseIf pOut || ($Extract(tVal) = $Char(1)) {
			Do ..PushOut(tRow, tVal)
		} Else {
			Do tRow.%Push(tVal)  // untyped: a stored number stays a number, a string a string, as the driver reports them
		}
	}
	Quit tRow.%ToJSON()
}

/// Write the sort tree's rows in order: level pLevel is ORDER BY item pLevel (a descending item walks backwards), the
/// last level is arrival order.
ClassMethod EmitSorted(ByRef pQ, pRef As %String, pLevel As %Integer) [ Private ]
{
	Set tN = $ListLength(pQ("ord"))
	Set tStep = 1
	If (pLevel <= tN) && $List($List(pQ("ord"), pLevel), 3) {
		Set tStep = -1
	}
	Set tK = ""
	For {
		Set tK = $Order(@pRef@(tK), tStep, tRow)
		Quit:tK=""
		Quit:..LimitMet(.pQ)
		If pLevel <= tN {
			Do ..EmitSorted(.pQ, $Name(@pRef@(tK)), pLevel + 1)
			Continue
		}
		If $List(tRow, 1) = "j" {
			// a worker's row, merged here (Parallel): two workers may have written the same DISTINCT row
			Set tJSON = $List(tRow, 2)
			Continue:..Seen(.pQ, tJSON)
		} ElseIf $List(tRow, 1) = "g" {
			Set tJSON = ..GroupRow(.pQ, $List(tRow, 2), 1).%ToJSON()
		} Else {
			Kill tB
			Set tBind = $List(tRow, 2)
			For tI = 2:2:$ListLength(tBind) {
				Set tB($List(tBind, tI)) = $List(tBind, tI + 1)
			}
			Set tJSON = ..Project(.pQ, $List(tBind, 1), .tB, 1)
			Continue:..Seen(.pQ, tJSON)
		}
		Do ..Out(.pQ, tJSON, pRef)
	}
}

/// Write row pJSON: to this run's result, or, in a worker (pQ("share")), to the shared rows: in arrival order, or, for
/// an ordered query, under the sort keys pRef (a node of this worker's sort tree) names, so the coordinator merges the
/// workers' rows in one walk of the shared tree.
ClassMethod Out(ByRef pQ, pJSON As %String, pRef As %String = "") [ Private ]
{
	If pQ("share") = "" {
		Set ^||IVG.CypherOut(pQ("tag"), $Increment(pQ("count"))) = pJSON
		Quit
	}
	Do $Increment(pQ("count"))
	Set tSeq = $Increment(^IRIS.Temp.IVG.Cypher(pQ("share"), "seq"))
	If pRef = "" {
		Set ^IRIS.Temp.IVG.Cypher(pQ("share"), "rows", tSeq) = pJSON
		Quit
	}
	Set tRef = $Name(^IRIS.Temp.IVG.Cypher(pQ("share"), "sort"))
	For tI = 2:1:$QLength(pRef) {
		Set tRef = $Name(@tRef@($QSubscript(pRef, tI)))
	}
	Set @tRef@(tSeq) = $ListBuild("j", pJSON)
}

/// Rows pStart .. pStart + pCount - 1 of result pTag, as a JSON array of row arrays.
ClassMethod ReadPage(pTag As %Integer, pStart As %Integer, pCount As %Integer = 1000) As %String
{
	Set tOut = "["
	For tN = pStart:1:(pStart + pCount - 1) {
		Quit:'$Data(^||IVG.CypherOut(pTag, tN), tRow)
		Set tOut = tOut_$Select(tN = pStart: "", 1: ",")_tRow
	}
	Quit tOut_"]"
}

/// Free result pTag.
ClassMethod Drop(pTag As %Integer)
{
	Kill ^||IVG.CypherOut(pTag)
}

}
