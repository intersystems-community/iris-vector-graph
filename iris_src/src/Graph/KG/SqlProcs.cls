/// Every SQL procedure and function IVG's classes project (4.6.0 R084, spec 262). Each method forwards to the
/// Graph.KG or IVG code that does the work, with that method's arguments and return type, under the SQL name
/// callers have used since 4.5 (CypherFn_IVG*, kg_BM25, ledger_records, ...).
///
/// A [ SqlProc ] projects into the SQL schema of its class's package, so this class is compiled into the IVG
/// Schema's own package: it ships as Graph.KG.SqlProcs, which is that package for Graph_KG, and the deploy's source
/// rewrite renames it for any other schema (IVGALT.SqlProcs, MY.APP.SqlProcs). The code classes it calls stay in
/// Graph.KG and project nothing. IVGSCHEMACLASS marks it as IVG's, so a class of the same name the deploy did not
/// make is never loaded over (schema_name.SCHEMA_CLASSES).
Class Graph.KG.SqlProcs Extends %RegisteredObject [ Final ]
{

Parameter IVGSCHEMACLASS = 1;

// ---------------------------------------------------------------- Graph.KG.CypherFn: Cypher expression helpers

ClassMethod CypherFnIVGREGEXMATCH(s As %String = "", p As %String = "") As %Integer [ SqlName = CypherFn_IVGREGEXMATCH, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGREGEXMATCH(s, p)
}

ClassMethod CypherFnIVGJSONARRAYLENGTH(json As %String = "") As %Integer [ SqlName = CypherFn_IVGJSONARRAYLENGTH, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGJSONARRAYLENGTH(json)
}

ClassMethod CypherFnIVGJSONVALUE(json As %String = "", path As %String = "") As %String [ SqlName = CypherFn_IVGJSONVALUE, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGJSONVALUE(json, path)
}

ClassMethod CypherFnIVGJSONKEYS(json As %String = "") As %String [ SqlName = CypherFn_IVGJSONKEYS, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGJSONKEYS(json)
}

ClassMethod CypherFnIVGLISTREVERSE(json As %String = "") As %String [ SqlName = CypherFn_IVGLISTREVERSE, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGLISTREVERSE(json)
}

ClassMethod CypherFnIVGSTRSPLIT(s As %String = "", delim As %String = "") As %String [ SqlName = CypherFn_IVGSTRSPLIT, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGSTRSPLIT(s, delim)
}

ClassMethod CypherFnIVGNEWID() As %String [ SqlName = CypherFn_IVGNEWID, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGNEWID()
}

ClassMethod CypherFnIVGRAND() As %Decimal [ SqlName = CypherFn_IVGRAND, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGRAND()
}

ClassMethod CypherFnIVGLISTHEAD(json As %String = "") As %String [ SqlName = CypherFn_IVGLISTHEAD, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGLISTHEAD(json)
}

ClassMethod CypherFnIVGLISTLAST(json As %String = "") As %String [ SqlName = CypherFn_IVGLISTLAST, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGLISTLAST(json)
}

ClassMethod CypherFnIVGLISTTAIL(json As %String = "") As %String [ SqlName = CypherFn_IVGLISTTAIL, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGLISTTAIL(json)
}

ClassMethod CypherFnIVGLISTGET(json As %String = "", idx As %String = "") As %String [ SqlName = CypherFn_IVGLISTGET, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGLISTGET(json, idx)
}

ClassMethod CypherFnIVGTYPEERROR(msg As %String = "TypeError") As %String [ SqlName = CypherFn_IVGTYPEERROR, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGTYPEERROR(msg)
}

ClassMethod CypherFnIVGMAPGET(json As %String = "", key As %String = "") As %String [ SqlName = CypherFn_IVGMAPGET, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGMAPGET(json, key)
}

ClassMethod CypherFnIVGJSONSET(json As %String = "", key As %String = "", val As %String = "", typ As %String = "") As %String [ SqlName = CypherFn_IVGJSONSET, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGJSONSET(json, key, val, typ)
}

ClassMethod CypherFnIVGJSONREMOVE(json As %String = "", key As %String = "") As %String [ SqlName = CypherFn_IVGJSONREMOVE, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGJSONREMOVE(json, key)
}

ClassMethod CypherFnIVGRANGE(startVal As %Integer = 0, endVal As %Integer = 0, stepVal As %Integer = 1) As %String [ SqlName = CypherFn_IVGRANGE, SqlProc ]
{
    Quit ##class(Graph.KG.CypherFn).IVGRANGE(startVal, endVal, stepVal)
}

ClassMethod JSONKEYS(json As %String = "") As %String [ SqlName = JSON_KEYS, SqlProc ]
{
    Quit ##class(Graph.KG.JsonKeys).JSONKEYS(json)
}

// ---------------------------------------------------------------- IVG.Percentile: percentileDisc / percentileCont

ClassMethod PercentilePDISC(vals As %String, p As %Double) As %String [ SqlName = Percentile_PDISC, SqlProc ]
{
    Quit ##class(IVG.Percentile).PDISC(vals, p)
}

ClassMethod PercentilePCONT(vals As %String, p As %Double) As %Double [ SqlName = Percentile_PCONT, SqlProc ]
{
    Quit ##class(IVG.Percentile).PCONT(vals, p)
}

// ---------------------------------------------------------------- search, edge scans, paths
//
// Each of these reads a global (^BM25Idx, ^IVF, ^KG, ^IVG.Ledger), which IRIS checks against the database resource
// alone, so each first checks that the caller may SELECT from the table the global stands for (4.6.0 R280).

/// The IVG Schema's table pName, schema-qualified: this class projects into the IVG Schema (see above).
ClassMethod Table(pName As %String) As %String [ Internal, Private ]
{
    Quit $$$comClassKeyGet($ClassName(), $$$cCLASSsqlschemaname)_"."_pName
}

/// The index is built from the property rows of rdf_props.
ClassMethod kgBM25(name As %String, queryText As %String, k As %Integer) As %String [ SqlName = kg_BM25, SqlProc ]
{
    Do ##class(Graph.KG.SqlPrivilege).RequireSelect(..Table("rdf_props"))
    Quit ##class(Graph.KG.BM25Index).SearchProc(name, queryText, k)
}

/// The index is built from the vector table ivf_build read (recorded with it since 4.6.0; kg_NodeEmbeddings for an
/// index built before).
ClassMethod kgIVF(name As %String, queryVecB64 As %String, k As %Integer = 10, nprobe As %Integer = 8) As %String [ SqlName = kg_IVF, SqlProc ]
{
    Do ##class(Graph.KG.SqlPrivilege).RequireSelect($Get(^IVF(name, "cfg", "table"), ..Table("kg_NodeEmbeddings")))
    Quit ##class(Graph.KG.IVFIndex).SearchProc(name, queryVecB64, k, nprobe)
}

ClassMethod MatchEdges(sourceId As %String, predicate As %String, shard As %Integer = 0, graph = 0) As %String [ SqlName = MatchEdges, SqlProc ]
{
    Do ##class(Graph.KG.SqlPrivilege).RequireSelect(..Table("rdf_edges"))
    Quit ##class(Graph.KG.EdgeScan).MatchEdges(sourceId, predicate, shard, graph)
}

ClassMethod MatchEdgesAllGraphs(sourceId As %String, predicate As %String, shard As %Integer = 0) As %String [ SqlName = MatchEdgesAllGraphs, SqlProc ]
{
    Do ##class(Graph.KG.SqlPrivilege).RequireSelect(..Table("rdf_edges"))
    Quit ##class(Graph.KG.EdgeScan).MatchEdgesAllGraphs(sourceId, predicate, shard)
}

/// predsJson: a JSON array of the relationship types to walk ("" walks every type). The translation of
/// CALL ivg.shortestPath.weighted reads this function, so it takes the procedure's seventh argument (4.6.0 R140).
/// pGraphId: the graph searched, the query's USE GRAPH ('' or NULL the default graph, 4.6.0 R154).
ClassMethod DijkstraPath(srcId As %String, dstId As %String, weightProp As %String = "", maxCost As %Double = 9999, maxHops As %Integer = 10, direction As %String = "out", predsJson As %String = "", pGraphId As %String = "") As %String [ SqlName = DijkstraPath, SqlProc ]
{
    Do ##class(Graph.KG.SqlPrivilege).RequireSelect(..Table("rdf_edges"))
    Quit ##class(Graph.KG.Traversal).DijkstraProc(srcId, dstId, weightProp, maxCost, maxHops, direction, predsJson, pGraphId)
}

// ---------------------------------------------------------------- Graph.KG.Txn: IVG's own part of a write (4.6.4)

ClassMethod TxnBegin(pHold As %Integer = 0) As %Integer [ SqlName = Txn_Begin, SqlProc ]
{
    Quit ##class(Graph.KG.Txn).Begin(pHold)
}

ClassMethod TxnEnd(pLevel As %Integer = 0) As %Integer [ SqlName = Txn_End, SqlProc ]
{
    Quit ##class(Graph.KG.Txn).End(pLevel)
}

ClassMethod TxnUndo(pLevel As %Integer = 0) As %Integer [ SqlName = Txn_Undo, SqlProc ]
{
    Quit ##class(Graph.KG.Txn).Undo(pLevel)
}

// ---------------------------------------------------------------- Graph.KG.PropWrite: a node property's typed write (4.7.0)

/// The SET of each UPDATE of rdf_props.val a Cypher write makes: pNew, written into the row first when it has pOld's
/// text and another type, which the UPDATE alone does not write (Graph.KG.PropWrite).
ClassMethod PropSet(pId As %RawString = "", pOld As %RawString = "", pNew As %RawString = "") As %RawString [ SqlName = Prop_Set, SqlProc ]
{
    Quit ##class(Graph.KG.PropWrite).SetVal(pId, pOld, pNew)
}

// ---------------------------------------------------------------- admin and the ledger

ClassMethod backfilltemporalrows() As %Integer [ SqlName = backfill_temporal_rows, SqlProc ]
{
    Do ##class(Graph.KG.SqlPrivilege).RequireWrite(..Table("nodes")_","_..Table("rdf_edges"), "i")
    Quit ##class(Graph.KG.TemporalIndex).BackfillStructuralRows()
}

ClassMethod rebuildedgeindices(pSchema As %String = "Graph_KG") As %Integer [ SqlName = rebuild_edge_indices, SqlProc ]
{
    Quit ##class(Graph.KG.Ledger).RebuildEdgeIndices(pSchema)
}

// ---------------------------------------------------------------- spec 266: a bulk load's type markers (B4)

/// Graph.KG.TypedStore.KillStaleMarkers over SQL, so BulkLoader needs no Native API privilege. The caller must hold
/// INSERT on the table the markers describe (rdf_props for "props", else rdf_edges), checked before any marker is
/// touched. initialize_schema grants EXECUTE to _PUBLIC: the check gives nobody a write it lacks.
ClassMethod KillStaleMarkers(pStore As %String = "", pGraph As %RawString = "", pJson As %String = "") As %Integer [ SqlName = Kill_Stale_Markers, SqlProc ]
{
    Do ##class(Graph.KG.SqlPrivilege).RequireWrite(..Table($Case(pStore, "props": "rdf_props", : "rdf_edges")), "i")
    Quit ##class(Graph.KG.TypedStore).KillStaleMarkers(pStore, pGraph, pJson)
}

/// Graph.KG.TypedStore.SetMarkers over SQL, with KillStaleMarkers' INSERT check and EXECUTE grant.
ClassMethod SetMarkers(pStore As %String = "", pGraph As %RawString = "", pJson As %String = "") As %Integer [ SqlName = Set_Markers, SqlProc ]
{
    Do ##class(Graph.KG.SqlPrivilege).RequireWrite(..Table($Case(pStore, "props": "rdf_props", : "rdf_edges")), "i")
    Quit ##class(Graph.KG.TypedStore).SetMarkers(pStore, pGraph, pJson)
}

/// Graph.KG.Ledger's Records query, as the procedure the Python ledger client pages through.
Query LedgerRecords(pSeqFrom As %Integer, pSeqTo As %Integer, pOrdinalFrom As %Integer = 1, pPageSize As %Integer = 5000) As %Query(ROWSPEC = "seq:%Integer,ordinal:%Integer,op:%String,entity_kind:%String,entity_id:%String,attr:%String,prior:%String,prior_null:%Integer,new:%String,new_null:%Integer,graph:%String,flags:%String,digest:%String,redacted_op:%String") [ SqlName = ledger_records, SqlProc ]
{
}

/// ^IVG.Ledger holds each change's prior and new values; its rows are the ledger's revisions.
ClassMethod LedgerRecordsExecute(ByRef qHandle As %Binary, pSeqFrom As %Integer, pSeqTo As %Integer, pOrdinalFrom As %Integer = 1, pPageSize As %Integer = 5000) As %Status
{
    Do ##class(Graph.KG.SqlPrivilege).RequireSelect(..Table("ledger_revisions"))
    Quit ##class(Graph.KG.Ledger).RecordsExecute(.qHandle, pSeqFrom, pSeqTo, pOrdinalFrom, pPageSize)
}

ClassMethod LedgerRecordsFetch(ByRef qHandle As %Binary, ByRef Row As %List, ByRef AtEnd As %Integer = 0) As %Status [ PlaceAfter = LedgerRecordsExecute ]
{
    Quit ##class(Graph.KG.Ledger).RecordsFetch(.qHandle, .Row, .AtEnd)
}

ClassMethod LedgerRecordsClose(ByRef qHandle As %Binary) As %Status [ PlaceAfter = LedgerRecordsExecute ]
{
    Quit ##class(Graph.KG.Ledger).RecordsClose(.qHandle)
}

}
