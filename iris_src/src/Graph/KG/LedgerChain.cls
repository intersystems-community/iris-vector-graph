/// Spec 265 (IVG 4.8.0) — the revision hash chain. The construction is published in docs/ledger-state-root.md ("The
/// revision chain"); iris_vector_graph/ledger/chain.py is its Python reference, and the unit tests pin that one. This
/// class computes the same hashes inside the commit transaction and answers what verify() asks of the stored data.
///
/// Storage added by this class (all in ^IVG.Ledger, so PurgeAll takes them with the rest):
///   ^IVG.Ledger("rd", seq, ordinal) = SHA-256 hex of the record's canonical JSON (Ledger.CanonicalRecord); a tombstone
///                                     keeps the digest its record had, which is also what Tombstone writes in the
///                                     tombstone's second element, so a redaction changes no digest
///   ^IVG.Ledger("chain", seq)       = $LB(prevHash, chainHash, stateRoot, recordsDigest)
///   ^IVG.Ledger("sealed")           = $LB(sealSeq, sealedThrough, sealedMs)   (a ledger from before 4.8.0 only)
///   ^IVG.Ledger("meta", "chained")  = 1   (a chain exists; a ledger with chain data deleted is not "unsealed")
///
/// The chain hash of revision k is SHA-256 over the length-prefixed bytes of: the tag, the previous chain hash, k, the
/// kind, the commit time, actor, actor type, connection user, operation count, the state root ("" until a release
/// records one at commit) and the rolling digest of the record digests. It covers nothing a redaction clears (message,
/// source, correlation id, idempotency key) and not the random revision id.
///
/// Nothing here decides whether a chain holds. Inspect reports what is stored and what the stored records hash to now,
/// and verify() in Python decides (chain.check_chain), so the rule is tested without a database.
Class Graph.KG.LedgerChain Extends %RegisteredObject
{

Parameter TAG = "ivg-ledger-chain-v1";

Parameter ZERO = "0000000000000000000000000000000000000000000000000000000000000000";

/// ---------------------------------------------------------------- hashing

ClassMethod Sha256Hex(pText As %String) As %String
{
    Return ##class(Graph.KG.LedgerRedact).Sha256Hex(pText)
}

/// The decimal byte length of pText in UTF-8, a colon, the bytes (a byte string: every character is 0 to 255).
ClassMethod Enc(pText As %String) As %String
{
    Set tBytes = $ZConvert(pText, "O", "UTF8")
    Return $Length(tBytes) _ ":" _ tBytes
}

ClassMethod ChainHash(pPrev As %String, pSeq As %Integer, pKind As %String, pMs As %Integer, pActor As %String, pActorType As %String, pConnUser As %String, pOpCount As %Integer, pStateRoot As %String, pRecordsDigest As %String) As %String
{
    Set tIn = ..Enc(..#TAG) _ ..Enc(pPrev) _ ..Enc(+pSeq) _ ..Enc(pKind) _ ..Enc(+pMs) _ ..Enc(pActor)
    Set tIn = tIn _ ..Enc(pActorType) _ ..Enc(pConnUser) _ ..Enc(+pOpCount) _ ..Enc(pStateRoot) _ ..Enc(pRecordsDigest)
    // tIn is already UTF-8 bytes: hash it as it is
    Return $ZConvert(##class(%xsd.hexBinary).LogicalToXSD($System.Encryption.SHAHash(256, tIn)), "L")
}

/// The digest of a stored record: SHA-256 of its canonical JSON, or, for a tombstone, the digest it kept.
ClassMethod RecordDigest(pSeq As %Integer, pOrdinal As %Integer) As %String
{
    Set tRec = $Get(^IVG.Ledger("rec", pSeq, pOrdinal), "")
    If $ListGet(tRec, 1) = "redacted" Return $ListGet(tRec, 2)
    Return ..Sha256Hex(##class(Graph.KG.Ledger).CanonicalRecord(pSeq, pOrdinal))
}

/// The hash of the revision before pSeq: 64 zeros for the first, "" when it has none (an unsealed ledger).
ClassMethod PrevHash(pSeq As %Integer) As %String
{
    If pSeq = 1 Return ..#ZERO
    Return $ListGet($Get(^IVG.Ledger("chain", pSeq - 1), ""), 2)
}

/// ---------------------------------------------------------------- the commit path

/// Digest the records of revision pSeq (already written to ^IVG.Ledger("rec", pSeq)), store the digests and chain the
/// revision. Called by Ledger.WriteRevision inside the commit transaction, under the head lock. "" or error JSON.
ClassMethod ChainRevision(pSeq As %Integer, pKind As %String, pActor As %String, pActorType As %String, pConnUser As %String, pMs As %Integer, pOpCount As %Integer) As %String
{
    Set tPrev = ..PrevHash(pSeq)
    If tPrev = "" {
        If ..ChainDamaged() Return ..DamagedError()
        Return ##class(Graph.KG.Ledger).Err("inconsistent", "revision " _ (pSeq - 1) _ " has no chain hash: the ledger was written before 4.8.0 and has not been sealed (ledger.seal())")
    }
    Set tAcc = ..#ZERO, tOrd = ""
    For {
        Set tOrd = $Order(^IVG.Ledger("rec", pSeq, tOrd))
        Quit:tOrd=""
        Set tDigest = ..RecordDigest(pSeq, tOrd)
        Set ^IVG.Ledger("rd", pSeq, tOrd) = tDigest
        Set tAcc = ..Sha256Hex(tAcc _ tDigest)
    }
    // Spec 265 FR-009: the root of the graph after this revision, from the replayed state of the revisions before it and
    // this revision's records, in this transaction. "" when that state is not valid for the revision before (a ledger
    // sealed by a build that recorded no roots): a revision records the right root or none, never a wrong one.
    Set tRoot = ##class(Graph.KG.LedgerState).Advance(pSeq)
    Set tHash = ..ChainHash(tPrev, pSeq, pKind, pMs, pActor, pActorType, pConnUser, pOpCount, tRoot, tAcc)
    Set ^IVG.Ledger("chain", pSeq) = $ListBuild(tPrev, tHash, tRoot, tAcc)
    Set ^IVG.Ledger("meta", "chained") = 1
    Return ""
}

/// ---------------------------------------------------------------- sealing a ledger from before 4.8.0

/// 1 when the ledger has revisions, has never had a chain, and the head has no chain hash (a ledger written before 4.8.0).
/// A ledger that has had one and has lost the head's entry is damaged, not unsealed: sealing it would compute a chain over
/// whatever the records hold now and vouch for it (spec 265 story 7), so it is never sealed (see ChainDamaged).
ClassMethod NeedsSeal() As %Boolean
{
    Set tHead = +$Get(^IVG.Ledger("head"), 0)
    If tHead < 1 Return 0
    If ..ChainDamaged() Return 0
    Return ($Data(^IVG.Ledger("chain", tHead)) = 0)
}

/// 1 when a chain was written (^IVG.Ledger("meta", "chained")) and the head has lost its entry. verify() names the revision
/// (missing_chain_hash); a commit, a seal and a redaction refuse until the ledger is repaired from a copy of it.
ClassMethod ChainDamaged() As %Boolean
{
    Set tHead = +$Get(^IVG.Ledger("head"), 0)
    If tHead < 1 Return 0
    Return ((+$Get(^IVG.Ledger("meta", "chained"), 0) = 1) && ($Data(^IVG.Ledger("chain", tHead)) = 0))
}

/// The refusal a commit, a seal or a redaction returns for a damaged chain: error JSON, nothing written.
ClassMethod DamagedError() As %String
{
    Quit ##class(Graph.KG.Ledger).Err("inconsistent", "the chain of revision " _ (+$Get(^IVG.Ledger("head"), 0)) _ " is missing: the ledger's chain was edited outside IVG. Nothing was written, and a seal would only compute a chain over the records as they are now. Run ledger.verify() to see what the chain finds, and restore the ledger from a copy")
}

/// 1 when the ledger has a chain at its head and the replayed state and the tree do not reflect the head (a ledger sealed
/// by a build that recorded no roots, or whose tree was lost): a seal revision builds them.
ClassMethod NeedsRoot() As %Boolean
{
    Set tHead = +$Get(^IVG.Ledger("head"), 0)
    If tHead < 1 Return 0
    If ..NeedsSeal() Return 0
    Return '##class(Graph.KG.LedgerState).ValidAt(tHead)
}

/// Seal inside the caller's transaction and head lock: compute the digests and chain hashes of the revisions the
/// ledger already holds, once, and commit a revision of kind "seal" that records where the chain was computed. Nothing
/// of an earlier revision changes but the digest and chain entries this fills in. "" or error JSON; pCreated is 1 when
/// a seal revision was written.
ClassMethod SealInLock(pActor As %String, Output pCreated As %Boolean) As %String
{
    Set pCreated = 0
    If ..ChainDamaged() Return ..DamagedError()
    Set tChain = ..NeedsSeal()
    If 'tChain && '..NeedsRoot() Return ""
    Set tHead = +$Get(^IVG.Ledger("head"), 0)
    Set tPrev = ..#ZERO
    // A chain that exists (a ledger sealed by a build that recorded no roots) is kept as it is: the seal only builds the
    // replayed state and the tree, and records the root.
    If 'tChain Set tPrev = $ListGet($Get(^IVG.Ledger("chain", tHead), ""), 2)
    For tSeq = 1:1:$Select(tChain: tHead, 1: 0) {
        Set tRev = ##class(Graph.KG.LedgerRevision).%OpenId(tSeq)
        If '$IsObject(tRev) Return ##class(Graph.KG.Ledger).Err("inconsistent", "cannot seal: the row of revision " _ tSeq _ " is missing")
        Set tAcc = ..#ZERO, tOrd = ""
        For {
            Set tOrd = $Order(^IVG.Ledger("rec", tSeq, tOrd))
            Quit:tOrd=""
            Set tDigest = $Get(^IVG.Ledger("rd", tSeq, tOrd), "")
            If tDigest = "" {
                Set tDigest = ..RecordDigest(tSeq, tOrd)
                Set ^IVG.Ledger("rd", tSeq, tOrd) = tDigest
            }
            Set tAcc = ..Sha256Hex(tAcc _ tDigest)
        }
        Set tHash = ..ChainHash(tPrev, tSeq, tRev.Kind, tRev.CommittedMs, tRev.Actor, tRev.ActorType, tRev.ConnUser, +tRev.OpCount, "", tAcc)
        Set ^IVG.Ledger("chain", tSeq) = $ListBuild(tPrev, tHash, "", tAcc)
        Set tPrev = tHash
    }
    Set ^IVG.Ledger("meta", "chained") = 1
    // Spec 265 FR-009: replay every record once, to the replayed state and the tree the seal's own root and every later
    // revision's are computed from. The revisions before the seal record no root (the chain names the field as empty).
    Do ##class(Graph.KG.LedgerState).Build(tHead)
    Kill tRecords
    Set tRecords = 0
    Set tNote = {}
    Do tNote.%Set("through", tHead, "number")
    Do tNote.%Set("hash", tPrev)
    Do ##class(Graph.KG.LedgerApply).Rec(.tRecords, "seal", "revision", tHead, "", "N", "S" _ tNote.%ToJSON(), "", "seal")
    Set tParent = $Get(^IVG.Ledger("idBySeq", tHead), "")
    Set tMessage = $Select(tChain: "seal: chain computed over revisions 1 to " _ tHead, 1: "seal: state root built over revisions 1 to " _ tHead)
    Set tErr = ##class(Graph.KG.Ledger).WriteRevision(tHead + 1, "seal", $Select(pActor = "": "system:ledger-seal", 1: pActor), "system", tMessage, "", "", "", tParent, .tRecords, "", "")
    If tErr '= "" Return tErr
    If tChain Set ^IVG.Ledger("sealed") = $ListBuild(tHead + 1, tHead, ##class(Graph.KG.Ledger).NowMs())
    Set pCreated = 1
    Return ""
}

/// Seal on its own: own transaction under the head lock. Idempotent: a ledger that has a chain at its head is left as it
/// is. Returns {"ok":true,"created":bool,"sealed_through":n|null,"seal_seq":n|null,"revision":<head>}.
ClassMethod Seal(pActor As %String = "") As %String
{
    Set tState = ##class(Graph.KG.Ledger).State()
    If tState = "never-enabled" Return ##class(Graph.KG.Ledger).Err("not_enabled", "ledger has not been enabled")
    If tState = "disabled" Return ##class(Graph.KG.Ledger).Err("disabled", "ledger is disabled; re-enable it before sealing")
    Set tResult = "", tCreated = 0, tOk = 0
    Set tTxnLevel = $TLevel
    Try {
        TSTART
        Lock +^IVG.Ledger("head"):##class(Graph.KG.Ledger).#LOCKTIMEOUT
        If '$Test {
            TROLLBACK 1
            Return ##class(Graph.KG.Ledger).Err("lock_timeout", "could not acquire ledger head lock")
        }
        Set tErr = ..SealInLock(pActor, .tCreated)
        If tErr '= "" {
            Set tResult = tErr
        } Else {
            Set tOk = 1
        }
        Lock -^IVG.Ledger("head")
        If tOk { TCOMMIT } Else { TROLLBACK 1 }
    } Catch ex {
        While $TLevel > tTxnLevel { TROLLBACK 1 }
        Lock -^IVG.Ledger("head")
        Return ##class(Graph.KG.Ledger).Err("inconsistent", ex.DisplayString())
    }
    If 'tOk Return tResult
    Set tObj = {}
    Do tObj.%Set("ok", 1, "boolean")
    Do tObj.%Set("created", +tCreated, "boolean")
    Set tSealed = $Get(^IVG.Ledger("sealed"), "")
    If tSealed = "" {
        Do tObj.%Set("sealed_through", "", "null")
        Do tObj.%Set("seal_seq", "", "null")
    } Else {
        Do tObj.%Set("sealed_through", +$ListGet(tSealed, 2), "number")
        Do tObj.%Set("seal_seq", +$ListGet(tSealed, 1), "number")
    }
    Set tRev = ##class(Graph.KG.Ledger).RevisionObj(+$Get(^IVG.Ledger("head"), 0))
    If $IsObject(tRev) { Do tObj.%Set("revision", tRev) } Else { Do tObj.%Set("revision", "", "null") }
    Return tObj.%ToJSON()
}

/// ---------------------------------------------------------------- what verify() reads

/// {"ok":true,"seq":head,"hash":chain hash of the head | null}: what a caller keeps outside IVG.
ClassMethod Anchor() As %String
{
    Set tObj = {}
    Do tObj.%Set("ok", 1, "boolean")
    Set tHead = +$Get(^IVG.Ledger("head"), 0)
    Do tObj.%Set("seq", tHead, "number")
    Set tHash = $ListGet($Get(^IVG.Ledger("chain", tHead), ""), 2)
    If tHash = "" { Do tObj.%Set("hash", "", "null") } Else { Do tObj.%Set("hash", tHash) }
    Return tObj.%ToJSON()
}

/// The facts about the ledger as a whole that the chain check needs.
ClassMethod Summary() As %String
{
    Set tObj = {}
    Do tObj.%Set("ok", 1, "boolean")
    Set tHead = +$Get(^IVG.Ledger("head"), 0)
    Do tObj.%Set("head", tHead, "number")
    Do tObj.%Set("chained", (($Data(^IVG.Ledger("chain")) > 0) || (+$Get(^IVG.Ledger("meta", "chained"), 0) = 1)), "boolean")
    Set tSealed = $Get(^IVG.Ledger("sealed"), "")
    If tSealed = "" {
        Do tObj.%Set("sealed", "", "null")
    } Else {
        Set tS = {}
        Do tS.%Set("seq", +$ListGet(tSealed, 1), "number")
        Do tS.%Set("through", +$ListGet(tSealed, 2), "number")
        Do tObj.%Set("sealed", tS)
    }
    // anything stored beyond the head pointer is a revision the head does not name
    Set tExtra = "", tWhat = ""
    If ##class(Graph.KG.LedgerRevision).%ExistsId(tHead + 1) {
        Set tExtra = tHead + 1, tWhat = "row"
    } Else {
        Set tNext = $Order(^IVG.Ledger("rec", tHead))
        If tNext '= "" {
            Set tExtra = tNext, tWhat = "records"
        } Else {
            Set tNext = $Order(^IVG.Ledger("chain", tHead))
            If tNext '= "" Set tExtra = tNext, tWhat = "chain hash"
        }
    }
    If tExtra = "" {
        Do tObj.%Set("extra", "", "null")
    } Else {
        Set tE = {}
        Do tE.%Set("seq", +tExtra, "number")
        Do tE.%Set("what", tWhat)
        Do tObj.%Set("extra", tE)
    }
    Return tObj.%ToJSON()
}

/// What is stored for revision pSeq, and what its stored records hash to now. Sets nothing.
ClassMethod InspectOne(pSeq As %Integer) As %DynamicObject
{
    Set tObj = {}
    Do tObj.%Set("seq", pSeq, "number")
    Set tRev = ##class(Graph.KG.LedgerRevision).%OpenId(pSeq)
    If '$IsObject(tRev) {
        Do tObj.%Set("row", 0, "boolean")
        Return tObj
    }
    Do tObj.%Set("row", 1, "boolean")
    Do tObj.%Set("revision_id", tRev.RevisionId)
    Do tObj.%Set("kind", tRev.Kind)
    Do tObj.%Set("committed_ms", +tRev.CommittedMs, "number")
    Do tObj.%Set("actor", tRev.Actor)
    Do tObj.%Set("actor_type", tRev.ActorType)
    Do tObj.%Set("conn_user", tRev.ConnUser)
    Do tObj.%Set("op_count", +tRev.OpCount, "number")
    Set tChain = $Get(^IVG.Ledger("chain", pSeq), "")
    If tChain = "" {
        Do tObj.%Set("chain", "", "null")
    } Else {
        Set tC = {}
        Do tC.%Set("prev", $ListGet(tChain, 1))
        Do tC.%Set("hash", $ListGet(tChain, 2))
        Do tC.%Set("state_root", $ListGet(tChain, 3))
        Do tC.%Set("records_digest", $ListGet(tChain, 4))
        Do tObj.%Set("chain", tC)
    }
    // the records: how many, the first ordinal missing from 1..n, the first with no stored digest, the first whose
    // stored digest is not the digest of the record, and the rolling digest of the stored digests
    Set tAcc = ..#ZERO, tPresent = 0, tExpect = 0, tOrd = ""
    Set tFirstMissing = "", tUndigested = "", tBad = ""
    For {
        Set tOrd = $Order(^IVG.Ledger("rec", pSeq, tOrd))
        Quit:tOrd=""
        Set tPresent = tPresent + 1
        If (tOrd '= (tExpect + 1)) && (tFirstMissing = "") Set tFirstMissing = tExpect + 1
        Set tExpect = tOrd
        Set tStored = $Get(^IVG.Ledger("rd", pSeq, tOrd), "")
        If tStored = "" {
            If tUndigested = "" Set tUndigested = tOrd
            Continue
        }
        Set tAcc = ..Sha256Hex(tAcc _ tStored)
        Set tNow = ..RecordDigest(pSeq, tOrd)
        If (tNow '= tStored) && (tBad = "") Set tBad = $ListBuild(tOrd, tStored, tNow)
    }
    Set tR = {}
    Do tR.%Set("present", tPresent, "number")
    If tFirstMissing = "" { Do tR.%Set("first_missing", "", "null") } Else { Do tR.%Set("first_missing", +tFirstMissing, "number") }
    Do tR.%Set("records_digest", tAcc)
    If tUndigested = "" { Do tR.%Set("undigested", "", "null") } Else { Do tR.%Set("undigested", +tUndigested, "number") }
    If tBad = "" {
        Do tR.%Set("bad", "", "null")
    } Else {
        Set tB = {}
        Do tB.%Set("ordinal", +$ListGet(tBad, 1), "number")
        Do tB.%Set("stored", $ListGet(tBad, 2))
        Do tB.%Set("computed", $ListGet(tBad, 3))
        Do tR.%Set("bad", tB)
    }
    Do tObj.%Set("records", tR)
    Return tObj
}

/// {"ok":true,"revisions":[InspectOne...],"next":seq|null}: pLimit revisions from pFrom, never beyond the head.
ClassMethod Inspect(pFrom As %Integer, pLimit As %Integer = 200) As %String
{
    Set tHead = +$Get(^IVG.Ledger("head"), 0)
    Set tObj = {}
    Do tObj.%Set("ok", 1, "boolean")
    Set tRevs = [], tSeq = +pFrom, tN = 0
    While (tSeq <= tHead) && (tN < +pLimit) {
        Do tRevs.%Push(..InspectOne(tSeq))
        Set tSeq = tSeq + 1, tN = tN + 1
    }
    Do tObj.%Set("revisions", tRevs)
    If tSeq <= tHead { Do tObj.%Set("next", tSeq, "number") } Else { Do tObj.%Set("next", "", "null") }
    Return ##class(Graph.KG.Ledger).LargeOut(tObj.%ToJSON())
}

}
