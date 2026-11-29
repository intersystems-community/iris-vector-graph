/// Spec 265 story 5 (FR-034): which shape set a revision was validated against.
///
/// Python's iris_vector_graph.ledger.shape_gate calls Record on the same server process, in the same transaction as
/// Graph.KG.Ledger.Commit, so the entry exists if and only if the revision does: a rolled-back commit leaves none. A
/// revision that no shape checked has no entry, which reads as "no shape set in force". The entry is keyed by the
/// revision's id (random), not its seq, so a ledger that was purged and enabled again cannot give a new revision an old
/// revision's entry.
///
/// The entry holds a digest of the shape set and nothing of its content: a redaction has nothing to remove from it.
/// Written once and never overwritten (Record refuses a second entry for a revision). The class is new in 4.8.0 and
/// touches no other ledger structure.
Class Graph.KG.LedgerShapeLog Extends %RegisteredObject [ Final ]
{

/// Record the digest (SHA-256 hex of the shape set) a revision was validated against.
/// Returns "ok", or "error: <reason>" (nothing written).
ClassMethod Record(pRevisionId As %String, pDigest As %String) As %String
{
    If (pRevisionId = "") || (pDigest = "") {
        Return "error: a revision id and a digest are required"
    }
    If $Data(^IVG.LedgerShapes("validated", pRevisionId)) {
        Return "error: revision " _ pRevisionId _ " already has a validation entry"
    }
    Set ^IVG.LedgerShapes("validated", pRevisionId) = $ListBuild(pDigest)
    Return "ok"
}

/// The digest of the shape set a revision was validated against, or "" when none was recorded.
ClassMethod Get(pRevisionId As %String) As %String
{
    If '$Data(^IVG.LedgerShapes("validated", pRevisionId)) {
        Return ""
    }
    Return $ListGet(^IVG.LedgerShapes("validated", pRevisionId), 1)
}

/// Test and admin reset (Graph.KG.Ledger.PurgeAll does not know this global).
ClassMethod Clear() As %Status
{
    Kill ^IVG.LedgerShapes
    Quit $$$OK
}

}
