/// Spec 266: redaction (spec 256) on a namespace with typed storage on. A tombstone keeps only the flags a 4.8.0
/// record has: a typed record's pt=, nt= and rv=2 (Graph.KG.TypedLedgerApply.TypeFlags) are dropped, so an erasure
/// leaves nothing of the erased value, its kind included (contracts/ledger-format.md, "Tombstones"). The tombstone's
/// digest is the one the record had, as in Graph.KG.LedgerRedact, so the chain and both versions' verify are
/// unchanged. Graph.KG.LedgerRedact keeps its 4.8.0 body (FR-026); its Redact, Batch and BatchInLock reach Tombstone
/// through .., so the run is this class's when the client calls it here (iris_vector_graph.ledger.client).
Class Graph.KG.TypedLedgerRedact Extends Graph.KG.LedgerRedact
{

/// pFlags without the type flags: the flags of the record as 4.8.0 would have written it.
ClassMethod UntypedFlags(pFlags As %String) As %String
{
    Set tOut = ""
    For tI = 1:1:$Length(pFlags, ",") {
        Set tF = $Piece(pFlags, ",", tI), tHead = $Extract(tF, 1, 3)
        If (tF '= "") && (tF '= "rv=2") && (tHead '= "pt=") && (tHead '= "nt=") {
            Set tOut = tOut _ $Select(tOut = "": "", 1: ",") _ tF
        }
    }
    Return tOut
}

/// LedgerRedact's tombstone of the record with its type flags dropped. The tombstone takes its flags from pRec and
/// its digest from the stored record (^IVG.Ledger("rd"), else CanonicalRecord), so the digest is the record's.
ClassMethod Tombstone(pSeq As %Integer, pOrd As %Integer, pRec As %List) As %String
{
    Set tRec = pRec
    Set $List(tRec, 8) = ..UntypedFlags($ListGet(pRec, 8))
    Return ##super(pSeq, pOrd, tRec)
}

}
