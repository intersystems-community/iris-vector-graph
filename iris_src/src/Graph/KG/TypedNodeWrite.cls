/// Spec 266 US1: the typed twins of IVG's server-side node writers. FR-026 keeps the 4.8.0 bodies of
/// Graph.KG.EdgeScan and Graph.KG.FHIRGraph (a 4.8.0 initialize_schema() puts them back), so in a typed namespace the
/// engine calls these instead: each runs the 4.8.0 writer and sets the markers of the rows it inserted, in one
/// transaction (contracts/storage.md, "Lifecycle"). A row inserted for a key where a marker was left (by a row that
/// went without its trigger) loses that marker unless its own value carries one.
///
/// Pure ObjectScript (AGENTS.md hard rule 2): called through the Native API.
Class Graph.KG.TypedNodeWrite [ Abstract ]
{

/// EdgeScan.BulkIngestNodesSQL, then each property row it inserted gets the marker the caller sent for its key in
/// node.markers ({key: letter}, typed_writes.node_mark), and a key with none loses any marker there. A row is the
/// loader's when its key had no row before the call, or its node had no nodes row (the loader first deletes the
/// property rows such a node left); the first occurrence of a node's key in the batch is the one stored.
ClassMethod BulkIngestNodesSQLT(nodesJson As %String) As %Integer
{
	Set data = {}.%FromJSON(nodesJson)
	Set tLevel = $TLevel
	Set n = 0
	Try {
		TSTART
		Kill tNew, tSeen, tFresh
		Set iter = data.%GetIterator()
		While iter.%GetNext(.idx, .node) {
			Set id = node.id
			Continue:id=""
			If '$Data(tNew(id)) {
				Set tFound = 0
				&sql(SELECT 1 INTO :tFound FROM Graph_KG.nodes WHERE node_id = :id AND graph_id = '')
				If SQLCODE < 0 { Throw ##class(%Exception.SQL).CreateFromSQLCODE(SQLCODE, "node "_id) }
				Set tNew(id) = (SQLCODE = 100)
			}
			Continue:'$IsObject(node.props)
			Set tMarks = node.markers
			Set piter = node.props.%GetIterator()
			While piter.%GetNext(.key, .val) {
				Continue:(key="")||$Data(tSeen(id, key))
				Set tSeen(id, key) = ""
				If 'tNew(id) {
					Set tHas = 0
					&sql(SELECT 1 INTO :tHas FROM %IGNOREINDEX Graph_KG.rdf_props.idx_props_key, Graph_KG.rdf_props.idx_props_key_valkey Graph_KG.rdf_props WHERE graph_id = '' AND s = :id AND "key" = :key)
					If SQLCODE < 0 { Throw ##class(%Exception.SQL).CreateFromSQLCODE(SQLCODE, "property "_key_" of "_id) }
					Continue:SQLCODE=0
				}
				Set tFresh(id, key) = $Select($IsObject(tMarks): tMarks.%Get(key), 1: "")
			}
		}
		Set n = ##class(Graph.KG.EdgeScan).BulkIngestNodesSQL(nodesJson)
		Set id = ""
		For {
			Set id = $Order(tFresh(id))
			Quit:id=""
			Set key = ""
			For {
				Set key = $Order(tFresh(id, key), 1, tKind)
				Quit:key=""
				Do ##class(Graph.KG.TypedStore).SetProp("", id, key, tKind)
			}
		}
		TCOMMIT
	} Catch ex {
		While $TLevel > tLevel { TROLLBACK 1 }
		Throw ex
	}
	Quit n
}

/// EdgeScan.BulkIngestEdgesSQL, then the id row of each endpoint it registered (EdgeScan.RegisterDefaultNode) gets
/// the marker of its text (TypedStore.NodeMarker). An endpoint is the loader's when it had neither a nodes row nor an
/// id row before the call and has an id row after it.
ClassMethod BulkIngestEdgesSQLT(edgesJson As %String, predicate As %String = "KNOWS") As %Integer
{
	Set data = {}.%FromJSON(edgesJson)
	Set tLevel = $TLevel
	Set n = 0
	Try {
		TSTART
		Kill tFresh
		Set iter = data.%GetIterator()
		While iter.%GetNext(.idx, .edge) {
			Set tEnds = $ListBuild(edge.s, edge.o)
			For tI = 1, 2 {
				Set tEnd = $ListGet(tEnds, tI)
				Continue:(tEnd="")||$Data(tFresh(tEnd))
				Set tFresh(tEnd) = '..HasNodeOrId(tEnd)
			}
		}
		Set n = ##class(Graph.KG.EdgeScan).BulkIngestEdgesSQL(edgesJson, predicate)
		Set tEnd = ""
		For {
			Set tEnd = $Order(tFresh(tEnd), 1, tIsFresh)
			Quit:tEnd=""
			Continue:'tIsFresh
			Set tHas = 0
			&sql(SELECT 1 INTO :tHas FROM %IGNOREINDEX Graph_KG.rdf_props.idx_props_key, Graph_KG.rdf_props.idx_props_key_valkey Graph_KG.rdf_props WHERE graph_id = '' AND s = :tEnd AND "key" = 'id')
			If SQLCODE < 0 { Throw ##class(%Exception.SQL).CreateFromSQLCODE(SQLCODE, "id of "_tEnd) }
			Continue:SQLCODE'=0
			Do ##class(Graph.KG.TypedStore).SetProp("", tEnd, "id", ##class(Graph.KG.TypedStore).NodeMarker(tEnd))
		}
		TCOMMIT
	} Catch ex {
		While $TLevel > tLevel { TROLLBACK 1 }
		Throw ex
	}
	Quit n
}

/// Whether the default graph holds a nodes row or an id row for pNodeId.
ClassMethod HasNodeOrId(pNodeId As %String) As %Boolean [ Private ]
{
	Set tFound = 0
	&sql(SELECT 1 INTO :tFound FROM Graph_KG.nodes WHERE node_id = :pNodeId AND graph_id = '')
	If SQLCODE < 0 { Throw ##class(%Exception.SQL).CreateFromSQLCODE(SQLCODE, "node "_pNodeId) }
	Quit:SQLCODE=0 1
	&sql(SELECT 1 INTO :tFound FROM %IGNOREINDEX Graph_KG.rdf_props.idx_props_key, Graph_KG.rdf_props.idx_props_key_valkey Graph_KG.rdf_props WHERE graph_id = '' AND s = :pNodeId AND "key" = 'id')
	If SQLCODE < 0 { Throw ##class(%Exception.SQL).CreateFromSQLCODE(SQLCODE, "id of "_pNodeId) }
	Quit (SQLCODE = 0)
}

/// After Graph.KG.FHIRGraph wrote pGraph (Rebuild, SyncOnce): kill the markers at the keys it projects, id, category
/// and meta_profile, of its resource nodes (s is Type/id). Their values read as they are (a resource key is a string
/// no other kind spells, category and meta_profile a JSON list), so a marker there was left by a row that went
/// without its trigger. Answers how many it killed; one $Data when the graph has no markers.
ClassMethod KillProjected(pGraph As %RawString = "") As %Integer
{
	Set tG = ##class(Graph.KG.TypedStore).Sub(pGraph)
	Quit:'$Data(^IVG.PropType(tG)) 0
	Set tN = 0
	Set tS = ""
	For {
		Set tS = $Order(^IVG.PropType(tG, tS))
		Quit:tS=""
		Continue:tS'["/"
		For tKey = "id", "category", "meta_profile" {
			If $Data(^IVG.PropType(tG, tS, tKey)) {
				Kill ^IVG.PropType(tG, tS, tKey)
				Set tN = tN + 1
			}
		}
	}
	Quit tN
}

}
