/// A node property's new value written by a typed UPDATE (spec 266): Graph.KG.PropWrite.SetVal, and the value's
/// marker staged for the statement's AFTER UPDATE trigger.
///
/// Every typed Cypher write of a node property goes through SetValT (SQL: Graph_KG.Prop_SetT(%ID, val, new, marker),
/// the SET of each UPDATE of rdf_props.val). SetVal writes the value (and, when it has the stored text and another
/// type, writes it into the row itself). The marker letter pMarker, computed by the writer from
/// iris_vector_graph.typed_kinds ("" when the value's bytes say its kind), is staged for the row's natural key
/// (graph_id, s, key) with the new value's bytes through Graph.KG.TypedStore.StageProp; the AFTER UPDATE trigger kills the old marker and moves the
/// staged one into place inside the statement, so a failed or rolled-back statement leaves none. A new class, so a
/// 4.8.0 redeploy leaves it in place (FR-026).
Class Graph.KG.TypedPropWrite Extends %RegisteredObject [ Final ]
{

/// The table written; the deploy's source rewrite names the IVG Schema's own.
Parameter TABLE = "Graph_KG.rdf_props";

/// pNew, to be filed by the UPDATE whose SET this is, with marker pMarker staged for row pId's natural key. The
/// arguments are %RawString, as SetVal's: the type of the value is what the write is about.
ClassMethod SetValT(pId As %RawString = "", pOld As %RawString = "", pNew As %RawString = "", pMarker As %RawString = "") As %RawString
{
	// a typed write refuses when 4.9.0's classes are not the deployed ones (a 4.8.0 redeploy): SQLCODE -400,
	// ivg_typed_classes_not_deployed
	Do ##class(Graph.KG.TypedStore).CheckDeployed()
	Set tNew = ##class(Graph.KG.PropWrite).SetVal(pId, pOld, pNew)
	// SQL's '' reaches a function as $Char(0): no marker either way
	Quit:(pMarker="")||(pMarker=$Char(0))||(pId="") tNew
	// the row's natural key, by the slots this namespace stores it in (TypedProps.RowLayout), or by SQL
	Set tLayout = ##class(Graph.KG.Cypher.TypedProps).RowLayout(..#TABLE)
	If $ListGet(tLayout, 1) = "" {
		Set tRS = ##class(%SQL.Statement).%ExecDirect(, "SELECT graph_id, s, ""key"" FROM "_..#TABLE_" WHERE %ID = ?", pId)
		Set tRow = $Select(tRS.%Next(): $ListBuild(tRS.%GetData(1), tRS.%GetData(2), tRS.%GetData(3)), 1: "")
		Set tLayout = $ListBuild("", 1, 2, 3)
	} Else {
		Set tRow = $Get(@$ListGet(tLayout, 1)@(pId))
	}
	If tRow = "" {
		Throw ##class(%Exception.General).%New("PropWriteLayout", 5001, , "Prop_SetT: row "_pId_" of "_..#TABLE_" not found; no marker staged")
	}
	Do ##class(Graph.KG.TypedStore).StageProp($ListGet(tRow, $ListGet(tLayout, 2)), $ListGet(tRow, $ListGet(tLayout, 3)), $ListGet(tRow, $ListGet(tLayout, 4)), pMarker, tNew)
	Quit tNew
}

}
