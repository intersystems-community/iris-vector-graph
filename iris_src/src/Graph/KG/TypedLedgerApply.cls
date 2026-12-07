/// Spec 266: typed twins of Graph.KG.LedgerApply's value writers (contracts/storage.md; T054 implements them).
///
/// A new class (FR-026: LedgerApply keeps 4.8.0's behaviour). Each method answers an error string, as LedgerApply's
/// do, until T054: a typed changeset is refused rather than applied untyped.
Class Graph.KG.TypedLedgerApply [ Abstract ]
{

Parameter NOTYET = "typed ledger apply is not implemented yet (spec 266 T054)";

ClassMethod SetProp(pSchema As %String, pId As %String, pKey As %String, pValue As %String, pKind As %String, ByRef pRecords) As %String [ CodeMode = expression ]
{
..#NOTYET
}

ClassMethod MergeQuals(pSchema As %String, pSeq As %Integer, pStmt As %String, pEdgeId As %String, pS, pP, pO, pG, pCur As %DynamicObject, pNew As %DynamicObject, pFlags As %String, ByRef pRecords) As %String [ CodeMode = expression ]
{
..#NOTYET
}

ClassMethod PersistQuals(pSchema As %String, pEdgeId As %String, pS, pP, pO, pG, pQuals As %DynamicObject) As %String [ CodeMode = expression ]
{
..#NOTYET
}

ClassMethod OpCreateRel(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords, ByRef pStmtIds As %DynamicObject, ByRef pFirst As %String, ByRef pLast As %String, pUpsert As %Boolean) As %String [ CodeMode = expression ]
{
..#NOTYET
}

ClassMethod OpQual(pOp As %DynamicObject, ByRef pCtx, ByRef pRecords, ByRef pFirst As %String, ByRef pLast As %String, pMode As %String) As %String [ CodeMode = expression ]
{
..#NOTYET
}

}
