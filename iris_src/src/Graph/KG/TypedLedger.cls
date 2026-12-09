/// Spec 266: the entry a 4.9.0 client commits a changeset at when the namespace has typed storage on
/// (contracts/ledger-format.md). Graph.KG.Ledger keeps 4.8.0's bodies (FR-026), so a 4.8.0 client, which calls it, still
/// commits untyped on 4.9.0's classes. This subclass inherits Commit, CommitAdoption and CommitAs, whose calls of
/// CommitInTxn dispatch to the override below; the only differences are the apply, Graph.KG.TypedLedgerApply, which types
/// the value ops and records their kinds, and the genesis and adoption, Graph.KG.TypedLedgerGenesis, which record them
/// too (Enable below). Everything else (the head lock, idempotency, the chain, the revision) is
/// Graph.KG.Ledger's, on the same globals.
///
/// Pure ObjectScript (AGENTS.md hard rule 2).
Class Graph.KG.TypedLedger Extends Graph.KG.Ledger
{

/// Graph.KG.Ledger.CommitInTxn, word for word, but for its apply: Graph.KG.TypedLedgerApply.ApplyAll, and the
/// refusal first when the typed classes are not deployed. Sets pOk=1 only when everything was applied and written.
ClassMethod CommitInTxn(pPayload As %String, pMetaJson As %String, ByRef pBump As %String, ByRef pOk As %Boolean, ByRef pToken As %String, pAdoption As %Boolean = 0) As %String
{
    Set pOk = 0, pBump = ""
    // a typed commit refuses when 4.9.0's classes are not the deployed ones (a 4.8.0 redeploy)
    If '##class(Graph.KG.TypedStore).Deployed() Return ..Err("inconsistent", ##class(Graph.KG.TypedStore).#NOTDEPLOYED)
    Set tMeta = {}.%FromJSON(pMetaJson)
    Set tSchema = ..MetaGet(tMeta, "schema", "Graph_KG")
    // The kind is the entry point's, not the caller's: Commit writes a changeset, CommitAdoption an adoption. A kind the
    // system alone writes (genesis, seal, redaction) or one nobody does is refused, so naming one cannot skip the shapes.
    Set tKind = $Select(pAdoption: "adoption", 1: "changeset")
    Set tAsked = ..MetaGet(tMeta, "kind", tKind)
    If tAsked '= tKind {
        Return ..Err("invalid_kind", "kind '" _ tAsked _ "' cannot be committed here: this entry point writes '" _ tKind _ "' revisions (genesis, seal and redaction are written by the ledger itself)")
    }
    Set tStaged = (..MetaGet(tMeta, "staged", 0) = 1) || (..MetaGet(tMeta, "staged", "") = "true")
    If tStaged {
        Set pToken = pPayload
        Set tStream = ##class(%Stream.TmpCharacter).%New()
        Set tI = ""
        For {
            Set tI = $Order(^||IVG.LedgerStage(pToken, tI))
            Quit:tI=""
            Do tStream.Write(^||IVG.LedgerStage(pToken, tI))
        }
        Set tCs = {}.%FromJSON(tStream)
    } Else {
        Set tCs = {}.%FromJSON(pPayload)
    }

    // Spec 265 FR-048: an observation holding a credential, or one the column cannot hold, refuses the whole commit
    // before the lock is taken and anything is applied; the Python library's check is not the only one.
    If tCs.%IsDefined("observation") && (tCs.%GetTypeOf("observation") = "object") {
        Set tRefusal = ..ObservationRefusal(tCs.%Get("observation"))
        If tRefusal '= "" Return tRefusal
    }

    Lock +^IVG.Ledger("head"):..#LOCKTIMEOUT
    If '$Test {
        Set pBump = "rej_lock_timeout"
        Return ..Err("lock_timeout", "could not acquire ledger head lock within " _ ..#LOCKTIMEOUT _ "s")
    }
    Set tState = ..State()
    If tState = "never-enabled" Return ..Err("not_enabled", "ledger has not been enabled")
    If tState = "disabled" {
        Set pBump = "rej_disabled"
        Return ..Err("disabled", "ledger is disabled; re-enable before committing")
    }
    Set tHeadSeq = +$Get(^IVG.Ledger("head"), 0)
    Set tHeadId = $Get(^IVG.Ledger("idBySeq", tHeadSeq), "")

    // 1. idempotency (FR-019 precedence over expected_head)
    Set tKey = ..MetaGet(tMeta, "idempotency_key", "")
    Set tFp = ..MetaGet(tMeta, "fingerprint", "")
    If (tKey '= "") && $Data(^IVG.Ledger("idem", tKey)) {
        Set tBound = ^IVG.Ledger("idem", tKey)
        If $ListGet(tBound, 2) = tFp {
            Set pBump = "replays_idem"
            Return ..RevisionResponse(+$ListGet(tBound, 1), 1, {})
        }
        Set pBump = "rej_idem_conflict"
        Return ..Err("idempotency_conflict", "idempotency key '" _ tKey _ "' already bound to a different changeset", tHeadId)
    }
    // Spec 256: a key whose revision was redacted is unbound, not free. A retry must neither
    // replay the redacted revision nor re-create the erased content.
    If (tKey '= "") && ($Data(^IVG.Ledger("idemRedacted")) > 0) {
        If $Data(^IVG.Ledger("idemRedacted", ##class(Graph.KG.LedgerRedact).Sha256Hex(tKey))) {
            Set pBump = "rej_idem_conflict"
            Return ..Err("idempotency_redacted", "idempotency key '" _ tKey _ "' was bound to a revision that has since been redacted", tHeadId)
        }
    }

    // 2. expected_head
    Set tExp = ..MetaGet(tMeta, "expected_head", "")
    If tExp '= "" {
        If '$Data(^IVG.Ledger("revById", tExp)) {
            Set pBump = "rej_unknown_head"
            Return ..Err("unknown_head", "expected_head " _ tExp _ " is not a revision of this ledger", tHeadId)
        }
        If tExp '= tHeadId {
            Set pBump = "rej_stale_head"
            Return ..Err("stale_head", "expected_head " _ tExp _ " but head is " _ tHeadId, tHeadId)
        }
    }

    // Spec 265 FR-030: a commit its caller sent as made with no shape registered (meta.unshaped) is not recorded on that
    // strength once one has been: the registration is a revision, and this is the head it moved. The caller checks it.
    If (tKind = "changeset") && ..MetaGet(tMeta, "unshaped", 0) && ..ShapesRegistered(tSchema) {
        Return ..Err("shapes_registered", "a shape has been registered since the commit was sent as unchecked", tHeadId)
    }

    // 3. size / empty (caller changesets only)
    Set tOps = tCs.%Get("ops")
    Set tCount = $Select($IsObject(tOps): tOps.%Size(), 1: 0)
    If tKind = "changeset" {
        If tCount = 0 Return ..Err("empty", "changeset has no operations", tHeadId)
        Set tMax = +$Get(^IVG.Ledger("meta", "maxOps"), 50000)
        If tCount > tMax {
            Set pBump = "rej_size_limit"
            Return ..ErrLimit(tMax, tCount)
        }
    }

    // 3b. Spec 265 FR-006: a ledger written before 4.8.0 is sealed once, here, in this transaction, so the changeset
    // below is chained. expected_head was checked against the head the caller saw; the seal then moves it by one.
    Set tSealed = 0, tCallerHeadSeq = tHeadSeq
    If ##class(Graph.KG.LedgerChain).NeedsSeal() {
        Set tErr = ##class(Graph.KG.LedgerChain).SealInLock("system:ledger-seal", .tSealed)
        If tErr '= "" Return tErr
        Set tHeadSeq = +$Get(^IVG.Ledger("head"), 0)
        Set tHeadId = $Get(^IVG.Ledger("idBySeq", tHeadSeq), "")
    }

    // 4. apply
    Set tSeq = tHeadSeq + 1
    Kill tRecords
    Set tRecords = 0, tFirst = "", tLast = ""
    Set tStmtIds = {}
    If tKind = "adoption" {
        Set tErr = ##class(Graph.KG.TypedLedgerGenesis).Adopt(tOps, tSeq, tSchema, .tRecords, .tFirst, .tLast)
    } Else {
        Set tErr = ##class(Graph.KG.TypedLedgerApply).ApplyAll(tOps, tSeq, tSchema, .tRecords, .tStmtIds, .tFirst, .tLast)
    }
    If tErr '= "" {
        Set pBump = "rej_failed_op"
        Return tErr
    }
    // Spec 265 story 6 (FR-035, FR-036, FR-039): a changeset every operation of which left the graph as it was wrote
    // no record. It is judged here, against the head this transaction holds the lock on, and it creates nothing: no
    // revision, no idempotency binding, no chain or state-root entry. pOk stays 0, so Commit rolls the transaction
    // back, which also takes back what the operations did without recording it (a statement identity assigned to a
    // relationship the ledger had not yet named) and a seal made above. The answer is the head the caller saw.
    If (tKind = "changeset") && (+tRecords = 0) && (tCallerHeadSeq > 0) {
        Set pBump = "unchanged_commits"
        Return ..UnchangedResponse(tCallerHeadSeq, tSealed)
    }
    // Spec 256 Decision 3: while a redaction runs, nothing may be written into its target.
    If $Data(^IVG.Ledger("redacting")) {
        Set tErr = ##class(Graph.KG.LedgerRedact).BlocksCommit(.tRecords)
        If tErr '= "" Return tErr
    }

    // 5. revision row, head, bindings, stats
    Set tSource = ""
    If tCs.%IsDefined("source") && (tCs.%GetTypeOf("source") = "object") Set tSource = tCs.%Get("source").%ToJSON()
    // Spec 265 story 8: where the state was read from; stored as the caller said it, outside the chain
    Set tObsInstance = "", tObsConnection = "", tObsReadMs = ""
    If tCs.%IsDefined("observation") && (tCs.%GetTypeOf("observation") = "object") {
        Set tObs = tCs.%Get("observation")
        Set tObsInstance = ..MetaGet(tObs, "instance", ""), tObsReadMs = ..MetaGet(tObs, "read_ms", "")
        If tObs.%IsDefined("connection") && (tObs.%GetTypeOf("connection") = "object") Set tObsConnection = tObs.%Get("connection").%ToJSON()
    }
    Set tErr = ..WriteRevision(tSeq, tKind, ..MetaGet(tCs, "actor", ""), ..MetaGet(tCs, "actor_type", ""), ..MetaGet(tCs, "message", ""), tSource, ..MetaGet(tCs, "correlation_id", ""), tKey, tHeadId, .tRecords, tFirst, tLast, tObsInstance, tObsConnection, tObsReadMs)
    If tErr '= "" Return tErr
    If tKey '= "" Set ^IVG.Ledger("idem", tKey) = $ListBuild(tSeq, tFp)
    Set pOk = 1
    Return ..RevisionResponse(tSeq, 0, tStmtIds)
}

/// Graph.KG.Ledger.Enable, word for word, but for its genesis: Graph.KG.TypedLedgerGenesis.Capture, which records each
/// value with its kind (spec 266 T055b), and the refusal first when the typed classes are not deployed.
ClassMethod Enable(pStrict As %Boolean = 0, pMaxOps As %Integer = 50000, pReconBound As %Integer = 250000, pSchema As %String = "Graph_KG") As %String
{
    // a typed genesis refuses when 4.9.0's classes are not the deployed ones (a 4.8.0 redeploy)
    If '##class(Graph.KG.TypedStore).Deployed() Return ..Err("inconsistent", ##class(Graph.KG.TypedStore).#NOTDEPLOYED)
    Set tState = ..State()
    If tState = "enabled" {
        Set tJson = ..RevisionResponse(+$Get(^IVG.Ledger("head"), 0), 0, {})
        Set tObj = {}.%FromJSON(tJson)
        Do tObj.%Set("adoption_needed", 0, "boolean")
        Return tObj.%ToJSON()
    }
    If $TLevel > 0 Return ..Err("transaction_open", "a transaction is already open ($TLEVEL=" _ $TLevel _ ")")
    Set tResult = ""
    Set tTxnLevel = $TLevel
    Try {
        TSTART
        Lock +^IVG.Ledger("head"):..#LOCKTIMEOUT
        If '$Test {
            TROLLBACK 1
            Return ..Err("lock_timeout", "could not acquire ledger head lock")
        }
        If tState = "disabled" {
            Set ^IVG.Ledger("meta", "state") = "enabled"
            Set ^IVG.Ledger("meta", "strict") = +pStrict
            Set tStats = ##class(Graph.KG.LedgerStats).Ensure()
            Set tStats.State = "enabled", tStats.Strict = +pStrict, tStats.EnabledMs = ..NowMs()
            Set tSC = tStats.%Save()
            If $$$ISERR(tSC) {
                Lock -^IVG.Ledger("head")
                TROLLBACK 1
                Return ..Err("inconsistent", $System.Status.GetErrorText(tSC))
            }
            Lock -^IVG.Ledger("head")
            TCOMMIT
            Set tObj = {}.%FromJSON(..RevisionResponse(+$Get(^IVG.Ledger("head"), 0), 0, {}))
            Do tObj.%Set("adoption_needed", 1, "boolean")
            Return tObj.%ToJSON()
        }
        // never-enabled → genesis
        Set ^IVG.Ledger("meta", "state") = "enabled"
        Set ^IVG.Ledger("meta", "strict") = +pStrict
        Set ^IVG.Ledger("meta", "maxOps") = +pMaxOps
        Set ^IVG.Ledger("meta", "reconBound") = +pReconBound
        Set ^IVG.Ledger("head") = 0
        Set ^IVG.Ledger("stmtNext") = 1
        // Spec 265 FR-009: the replayed state and the state-root tree start empty and reflect revision 0
        Do ##class(Graph.KG.LedgerState).Reset()
        Set tSeq = 1
        Kill tRecords
        Set tRecords = 0, tFirst = "", tLast = ""
        Set tErr = ##class(Graph.KG.TypedLedgerGenesis).Capture(tSeq, pSchema, .tRecords, .tFirst, .tLast)
        If tErr '= "" {
            Lock -^IVG.Ledger("head")
            TROLLBACK 1
            Return tErr
        }
        Set tErr = ..WriteRevision(tSeq, "genesis", "system:ledger", "system", "genesis", "", "", "", "", .tRecords, tFirst, tLast)
        If tErr '= "" {
            Lock -^IVG.Ledger("head")
            TROLLBACK 1
            Return tErr
        }
        Set tStats = ##class(Graph.KG.LedgerStats).Ensure()
        Set tStats.State = "enabled", tStats.Strict = +pStrict, tStats.EnabledMs = ..NowMs()
        Set tSC = tStats.%Save()
        If $$$ISERR(tSC) {
            Lock -^IVG.Ledger("head")
            TROLLBACK 1
            Return ..Err("inconsistent", $System.Status.GetErrorText(tSC))
        }
        Lock -^IVG.Ledger("head")
        TCOMMIT
        Set tObj = {}.%FromJSON(..RevisionResponse(tSeq, 0, {}))
        Do tObj.%Set("adoption_needed", 0, "boolean")
        Set tResult = tObj.%ToJSON()
    } Catch ex {
        While $TLevel > tTxnLevel { TROLLBACK 1 }
        Lock -^IVG.Ledger("head")
        Set tResult = ..Err("inconsistent", ex.DisplayString())
    }
    Return tResult
}

}
