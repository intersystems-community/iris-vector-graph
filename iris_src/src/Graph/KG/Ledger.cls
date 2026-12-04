/// Spec 213 — Immutable graph revision ledger: server-side commit engine.
///
/// Storage (research.md R2):
///   ^IVG.Ledger("meta","state"|"strict"|"maxOps"|"reconBound")
///   ^IVG.Ledger("head") = seq            ^IVG.Ledger("stmtNext") = next statement id
///   ^IVG.Ledger("revById", id) = seq     ^IVG.Ledger("idBySeq", seq) = id
///   ^IVG.Ledger("rec", seq, ordinal) = $LB(op, entityKind, entityId, attr, priorEnc, newEnc, graph, flags)
///   ^IVG.Ledger("stmt", stmtId) = $LB(s, p, o, graph, createdSeq, deletedSeq, edgeId)  (edgeId: the rdf_edges row bound)
///   ^IVG.Ledger("tuple", s, p, o, graphKey) = stmtId          (live statements only)
///   ^IVG.Ledger("idem", key) = $LB(seq, fingerprint)
///   Spec 256 (Graph.KG.LedgerRedact): a redacted record is $LB("redacted", digest, flags, op, entityKind)
///   in its own (seq, ordinal); also ("redacting"), ("redactedRev", seq), ("idemRedacted", sha256(key)).
///   ^||IVG.LedgerStage(token, i) / ^||IVG.LedgerOut(tag, i)   (process-private transport buffers)
/// Value encoding inside records: "N" = null, "S"_value = string (FR-014a exact representation).
///
/// Commit() owns TSTART/TCOMMIT/TROLLBACK and the head lock (R3, R5), nested in a caller's transaction when one is open
/// (4.7.0). Check order (FR-019 precedence): lock → state → idempotency → expected_head → size → apply.
Class Graph.KG.Ledger Extends %RegisteredObject
{

Parameter LOCKTIMEOUT = 30;

Parameter CHUNKCHARS = 1000000;

/// Spec 265 story 8 (FR-044 to FR-049): the observation a commit may carry. These are iris_vector_graph/ledger/
/// observation.py's limits and credential rule, the same rule held at the server so a caller that does not use the
/// Python library cannot store a credential. tests/unit/test_480_review_observation.py holds the two to each other.
Parameter OBSINSTANCEMAX = 256;

Parameter OBSKEYSMAX = 16;

Parameter OBSNAMEMAX = 64;

Parameter OBSVALUEMAX = 256;

/// The JSON text of the descriptor, as obs_connection (%String(MAXLEN=1024)) holds it: refused beyond this, never cut.
Parameter OBSCONNECTIONMAX = 1024;

/// A name is a credential name when, lower-cased with " _.-" removed, it is one of CREDNAMEEXACT or holds one of CREDNAMEPART.
Parameter CREDNAMEEXACT = "key,pass,pwd,sig,sas,cred,creds";

Parameter CREDNAMEPART = "password,passwd,passphrase,secret,token,apikey,accesskey,privatekey,credential,authorization,bearer,cookie,sessionid,signature";

/// An opaque run: a whole value of these characters, 32 or more, holding a letter and a digit.
Parameter CREDOPAQUE = "[A-Za-z0-9+/=]{32,}";

/// ---------------------------------------------------------------- helpers

ClassMethod NowMs() As %Integer
{
    Set tH = $ZTimestamp
    Set tDays = +$Piece(tH, ",", 1)
    Set tSecs = +$Piece(tH, ",", 2)
    Return ((((tDays - 47117) * 86400) + tSecs) * 1000) \ 1
}

ClassMethod NewId() As %String
{
    Return $ZConvert($Translate($System.Util.CreateGUID(), "-", ""), "L")
}

ClassMethod State() As %String
{
    Return $Get(^IVG.Ledger("meta", "state"), "never-enabled")
}

/// The ledger's subscript for a graph. Delegates to Graph.KG.GraphKey, which
/// owns the derivation and rejects the names that cannot be represented.
ClassMethod GKey(pGraph As %String) As %String
{
    Return ##class(Graph.KG.GraphKey).ForLedger(pGraph)
}

ClassMethod MetaGet(pObj As %DynamicObject, pKey As %String, pDefault As %String = "") As %String
{
    If '$IsObject(pObj) Return pDefault
    If 'pObj.%IsDefined(pKey) Return pDefault
    Set tType = pObj.%GetTypeOf(pKey)
    If (tType = "null") || (tType = "unassigned") Return pDefault
    Return pObj.%Get(pKey)
}

/// "" when pText does not have the shape of a credential, else what it looks like: observation.py's
/// _credential_kind_of_text, pattern for pattern and in the same order (ICU regular expressions, as Python's re runs them).
ClassMethod CredentialOfText(pText As %String) As %String
{
    Set tKind(1) = "a user and password before the host", tRegex(1) = "[^/\s:@]+:[^/\s@]+@[^/\s@]"
    Set tKind(2) = "a password or token assignment", tRegex(2) = "(?i)(?:^|[^a-z0-9])[a-z0-9_.-]*(?:pwd|password|passwd|passphrase|secret|token|api[_-]?key|access[_-]?key|authorization|credentials?)\s*=\s*\S"
    Set tKind(3) = "a signature assignment", tRegex(3) = "(?i)(?:^|[?&;\s])(?:sig|signature)\s*=\s*\S"
    Set tKind(4) = "a Bearer or Basic header value", tRegex(4) = "(?i)^\s*(?:bearer|basic)\s+[A-Za-z0-9+/=._~-]{8,}"
    Set tKind(5) = "a JSON web token", tRegex(5) = "eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*"
    Set tKind(6) = "an AWS access key id", tRegex(6) = "\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    Set tKind(7) = "a private key block", tRegex(7) = "-----BEGIN [A-Z ]*PRIVATE KEY-----"
    Set tKind(8) = "a service token", tRegex(8) = "\b(?:gh[pousr]_[A-Za-z0-9]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|sk-[A-Za-z0-9_-]{20,})"
    For tI = 1:1:8 {
        If $Locate(pText, tRegex(tI)) Return tKind(tI)
    }
    If $Match(pText, "^" _ ..#CREDOPAQUE _ "$") && ($Locate(pText, "[A-Za-z]") > 0) && ($Locate(pText, "[0-9]") > 0) Return "an opaque secret-shaped string"
    Return ""
}

/// "" when pName is not a credential name, else "a credential name": observation.py's _credential_kind_of_name.
ClassMethod CredentialOfName(pName As %String) As %String
{
    Set tNorm = $Translate($ZConvert(pName, "L"), " _.-")
    If ("," _ ..#CREDNAMEEXACT _ ",") [ ("," _ tNorm _ ",") Return "a credential name"
    For tI = 1:1:$Length(..#CREDNAMEPART, ",") {
        If tNorm [ $Piece(..#CREDNAMEPART, ",", tI) Return "a credential name"
    }
    Return ""
}

/// "" when the observation (instance, connection, read_ms) of a commit may be stored, else the error response that
/// refuses the commit: observation_credential for a credential, invalid_observation for anything the column cannot hold.
/// observation.py's Observation checks, so a caller that does not use the library meets the same refusals. A message
/// names the field and the kind, never the value; nothing is cut to fit.
ClassMethod ObservationRefusal(pObs As %DynamicObject) As %String
{
    If pObs.%IsDefined("instance") && (pObs.%GetTypeOf("instance") '= "null") {
        Set tInstance = pObs.%Get("instance")
        If (pObs.%GetTypeOf("instance") '= "string") || ($Length(tInstance) < 1) || ($Length(tInstance) > ..#OBSINSTANCEMAX) {
            Return ..Err("invalid_observation", "instance must be a string of 1 to " _ ..#OBSINSTANCEMAX _ " characters")
        }
        If $Locate(tInstance, "[\u0000-\u001F\u007F]") Return ..Err("invalid_observation", "instance holds a control character")
        Set tKind = ..CredentialOfText(tInstance)
        If tKind '= "" Return ..Err("observation_credential", "instance looks like it holds a credential (" _ tKind _ "); it is not stored")
    }
    If pObs.%IsDefined("read_ms") && (pObs.%GetTypeOf("read_ms") '= "null") {
        Set tReadMs = pObs.%Get("read_ms")
        If (pObs.%GetTypeOf("read_ms") '= "number") || (tReadMs < 0) || (tReadMs '= (tReadMs \ 1)) {
            Return ..Err("invalid_observation", "read_ms must be a non-negative integer (epoch milliseconds)")
        }
    }
    If pObs.%IsDefined("connection") && (pObs.%GetTypeOf("connection") '= "null") {
        If pObs.%GetTypeOf("connection") '= "object" Return ..Err("invalid_observation", "connection must be a non-empty object of names and values")
        Set tConn = pObs.%Get("connection")
        Set tCount = 0, tIter = tConn.%GetIterator()
        While tIter.%GetNext(.tName, .tVal) { Set tCount = tCount + 1 }
        If tCount = 0 Return ..Err("invalid_observation", "connection must be a non-empty object of names and values")
        If tCount > ..#OBSKEYSMAX Return ..Err("invalid_observation", "connection has more than " _ ..#OBSKEYSMAX _ " names")
        Set tIter = tConn.%GetIterator()
        While tIter.%GetNext(.tName, .tVal) {
            If ('$Match(tName, "[A-Za-z0-9_.-]+")) || ($Length(tName) > ..#OBSNAMEMAX) {
                Return ..Err("invalid_observation", "a connection name is not 1 to " _ ..#OBSNAMEMAX _ " letters, digits, underscore, dot or dash")
            }
            If ..CredentialOfName(tName) '= "" {
                Return ..Err("observation_credential", "connection name '" _ tName _ "' is a credential name; a descriptor names how a state was reached, never how to authenticate, and nothing is stored")
            }
            Set tType = tConn.%GetTypeOf(tName)
            If (tType = "number") || (tType = "boolean") Continue
            If tType '= "string" Return ..Err("invalid_observation", "connection must be flat: '" _ tName _ "' is not text or a number")
            If $Length(tVal) > ..#OBSVALUEMAX Return ..Err("invalid_observation", "connection value '" _ tName _ "' is longer than " _ ..#OBSVALUEMAX _ " characters")
            If $Locate(tVal, "[\u0000-\u001F\u007F]") Return ..Err("invalid_observation", "connection value '" _ tName _ "' holds a control character")
            Set tKind = ..CredentialOfText(tVal)
            If tKind '= "" Return ..Err("observation_credential", "connection['" _ tName _ "'] looks like it holds a credential (" _ tKind _ "); it is not stored")
        }
        // the column holds the JSON text: refused when it is longer, never cut
        Set tJson = tConn.%ToJSON()
        If $Length(tJson) > ..#OBSCONNECTIONMAX Return ..Err("invalid_observation", "connection is longer than " _ ..#OBSCONNECTIONMAX _ " characters as JSON text")
    }
    Return ""
}

/// Whether a shape is registered in pSchema: a node labelled IvgShape in the default graph, the probe Python's
/// LiveShapeReader.has_shapes makes (ledger/shapes.py SHAPE_LABEL).
ClassMethod ShapesRegistered(pSchema As %String) As %Boolean
{
    Set tRS = ##class(Graph.KG.LedgerApply).Run("SELECT TOP 1 1 FROM " _ pSchema _ ".rdf_labels WHERE label = ? AND COALESCE(graph_id, '') = ''", "IvgShape")
    // a probe that failed is not "no shape": Commit's catch answers it as inconsistent and nothing is recorded
    If tRS.%SQLCODE < 0 Throw ##class(%Exception.General).%New("ShapesRegistered", tRS.%SQLCODE, , tRS.%Message)
    Return tRS.%Next()
}

ClassMethod Err(pCode As %String, pReason As %String, pHead As %String = "", pOpIndex As %String = "") As %String
{
    Set tObj = {}
    Do tObj.%Set("ok", 0, "boolean")
    Do tObj.%Set("error", pCode)
    Do tObj.%Set("reason", pReason)
    If pHead = "" { Do tObj.%Set("head", "", "null") } Else { Do tObj.%Set("head", pHead) }
    If pOpIndex = "" { Do tObj.%Set("op_index", "", "null") } Else { Do tObj.%Set("op_index", +pOpIndex, "number") }
    Return tObj.%ToJSON()
}

ClassMethod ErrLimit(pMax As %Integer, pCount As %Integer) As %String
{
    Set tObj = {}
    Do tObj.%Set("ok", 0, "boolean")
    Do tObj.%Set("error", "too_large")
    Do tObj.%Set("reason", "changeset has " _ pCount _ " operations; max_ops is " _ pMax)
    Do tObj.%Set("limit", pMax, "number")
    Do tObj.%Set("head", "", "null")
    Do tObj.%Set("op_index", "", "null")
    Return tObj.%ToJSON()
}

/// Build the RevisionInfo wire object for a sequence position ("" when absent).
ClassMethod RevisionObj(pSeq As %Integer) As %DynamicObject
{
    Set tRev = ##class(Graph.KG.LedgerRevision).%OpenId(pSeq)
    If '$IsObject(tRev) Return ""
    Set tObj = {}
    Do tObj.%Set("seq", tRev.Seq, "number")
    Do tObj.%Set("revision_id", tRev.RevisionId)
    If tRev.ParentId = "" { Do tObj.%Set("parent_id", "", "null") } Else { Do tObj.%Set("parent_id", tRev.ParentId) }
    Do tObj.%Set("kind", tRev.Kind)
    Do tObj.%Set("actor", tRev.Actor)
    Do tObj.%Set("actor_type", tRev.ActorType)
    Do tObj.%Set("conn_user", tRev.ConnUser)
    Do tObj.%Set("committed_ms", tRev.CommittedMs, "number")
    If tRev.Message = "" { Do tObj.%Set("message", "", "null") } Else { Do tObj.%Set("message", tRev.Message) }
    If tRev.Source = "" {
        Do tObj.%Set("source", "", "null")
    } Else {
        Try { Do tObj.%Set("source", {}.%FromJSON(tRev.Source)) } Catch { Do tObj.%Set("source", tRev.Source) }
    }
    If tRev.CorrelationId = "" { Do tObj.%Set("correlation_id", "", "null") } Else { Do tObj.%Set("correlation_id", tRev.CorrelationId) }
    If tRev.IdempotencyKey = "" { Do tObj.%Set("idempotency_key", "", "null") } Else { Do tObj.%Set("idempotency_key", tRev.IdempotencyKey) }
    Do tObj.%Set("op_count", +tRev.OpCount, "number")
    // Spec 265 story 8: the observation (null when none was recorded, or a redaction cleared it)
    If (tRev.ObsInstance = "") && (tRev.ObsConnection = "") && (tRev.ObsReadMs = "") {
        Do tObj.%Set("observation", "", "null")
    } Else {
        Set tObs = {}
        If tRev.ObsInstance '= "" Do tObs.%Set("instance", tRev.ObsInstance)
        If tRev.ObsConnection '= "" Do tObs.%Set("connection", {}.%FromJSON(tRev.ObsConnection))
        If tRev.ObsReadMs '= "" Do tObs.%Set("read_ms", +tRev.ObsReadMs, "number")
        Do tObj.%Set("observation", tObs)
    }
    // Spec 265: the revision's chain hash ("" for a revision of a ledger not yet sealed)
    Set tChainHash = $ListGet($Get(^IVG.Ledger("chain", pSeq), ""), 2)
    If tChainHash = "" { Do tObj.%Set("chain_hash", "", "null") } Else { Do tObj.%Set("chain_hash", tChainHash) }
    // Spec 265 FR-009: the state root recorded with the revision (null when none)
    Set tStateRoot = $ListGet($Get(^IVG.Ledger("chain", pSeq), ""), 3)
    If tStateRoot = "" { Do tObj.%Set("state_root", "", "null") } Else { Do tObj.%Set("state_root", tStateRoot) }
    Return tObj
}

ClassMethod RevisionResponse(pSeq As %Integer, pReplayed As %Boolean, pStmtIds As %DynamicObject) As %String
{
    Set tObj = {}
    Do tObj.%Set("ok", 1, "boolean")
    Set tRev = ..RevisionObj(pSeq)
    If '$IsObject(tRev) Return ..Err("inconsistent", "revision row missing for seq " _ pSeq)
    Do tObj.%Set("revision", tRev)
    Do tObj.%Set("replayed", pReplayed, "boolean")
    If $IsObject(pStmtIds) { Do tObj.%Set("stmt_ids", pStmtIds) } Else { Do tObj.%Set("stmt_ids", {}) }
    Return tObj.%ToJSON()
}

/// Return pJson inline, or stage it in ^||IVG.LedgerOut and return "CHUNKED:tag:n" (R6).
ClassMethod LargeOut(pJson As %String) As %String
{
    If $Length(pJson) <= ..#CHUNKCHARS Return pJson
    Set tTag = "L" _ $Increment(^||IVG.LedgerOutSeq)
    Kill ^||IVG.LedgerOut(tTag)
    Set tN = 0
    For tPos = 1:..#CHUNKCHARS:$Length(pJson) {
        Set tN = tN + 1
        Set ^||IVG.LedgerOut(tTag, tN) = $Extract(pJson, tPos, (tPos + ..#CHUNKCHARS) - 1)
    }
    Return "CHUNKED:" _ tTag _ ":" _ tN
}

ClassMethod ReadLargeOutChunk(pTag As %String, pChunk As %Integer) As %String
{
    Return $Get(^||IVG.LedgerOut(pTag, pChunk), "")
}

/// ---------------------------------------------------------------- lifecycle

ClassMethod Meta() As %String
{
    Set tObj = {}
    Do tObj.%Set("ok", 1, "boolean")
    Do tObj.%Set("state", ..State())
    Do tObj.%Set("strict", (+$Get(^IVG.Ledger("meta", "strict"), 0) = 1), "boolean")
    Do tObj.%Set("max_ops", +$Get(^IVG.Ledger("meta", "maxOps"), 50000), "number")
    Do tObj.%Set("recon_bound", +$Get(^IVG.Ledger("meta", "reconBound"), 250000), "number")
    Set tHead = +$Get(^IVG.Ledger("head"), 0)
    Do tObj.%Set("head_seq", tHead, "number")
    Set tHeadId = $Get(^IVG.Ledger("idBySeq", tHead), "")
    If tHeadId = "" { Do tObj.%Set("head_id", "", "null") } Else { Do tObj.%Set("head_id", tHeadId) }
    Return tObj.%ToJSON()
}

ClassMethod Head() As %String
{
    If ..State() = "never-enabled" Return ..Err("not_enabled", "ledger has not been enabled")
    Set tSeq = +$Get(^IVG.Ledger("head"), 0)
    If tSeq < 1 Return ..Err("inconsistent", "ledger enabled but head is 0")
    Return ..RevisionResponse(tSeq, 0, {})
}

ClassMethod SeqOf(pId As %String) As %String
{
    Set tObj = {}
    If '$Data(^IVG.Ledger("revById", pId)) Return ..Err("unknown_head", "unknown revision " _ pId)
    Do tObj.%Set("ok", 1, "boolean")
    Do tObj.%Set("seq", +^IVG.Ledger("revById", pId), "number")
    Return tObj.%ToJSON()
}

/// What the ledger holds as unreadable now (spec 265 story 2), from the index the commit transaction keeps. A JSON
/// array of {kind, id, attr, seq, reason, detail}: kind "node" (id the node id; attr "" the node, "labels",
/// "prop:<key>") or "rel" (id the tuple as canonical JSON; attr "" or "qual:<key>"); seq the revision that marked it.
/// The reason and detail are the ones its latest mark recorded. A listing for people and tools: the state itself is
/// the replay of the records, and a test holds the two to each other.
ClassMethod UnreadableItems() As %String
{
    Set tOut = []
    Set tId = ""
    For {
        Set tId = $Order(^IVG.Ledger("unread", "node", tId))
        Quit:tId=""
        Set tAttr = ""
        For {
            Set tAttr = $Order(^IVG.Ledger("unread", "node", tId, tAttr), 1, tRow)
            Quit:tAttr=""
            Do tOut.%Push(..UnreadableEntry("node", tId, $Select(tAttr = "*": "", $Extract(tAttr, 1, 2) = "p:": "prop:" _ $Extract(tAttr, 3, *), 1: tAttr), tRow))
        }
    }
    Set tS = ""
    For {
        Set tS = $Order(^IVG.Ledger("unread", "rel", tS))
        Quit:tS=""
        Set tP = ""
        For {
            Set tP = $Order(^IVG.Ledger("unread", "rel", tS, tP))
            Quit:tP=""
            Set tO = ""
            For {
                Set tO = $Order(^IVG.Ledger("unread", "rel", tS, tP, tO))
                Quit:tO=""
                Set tGK = ""
                For {
                    Set tGK = $Order(^IVG.Ledger("unread", "rel", tS, tP, tO, tGK))
                    Quit:tGK=""
                    Set tG = $Select(tGK = $Char(1): "", 1: tGK)
                    Set tAttr = ""
                    For {
                        Set tAttr = $Order(^IVG.Ledger("unread", "rel", tS, tP, tO, tGK, tAttr), 1, tRow)
                        Quit:tAttr=""
                        Do tOut.%Push(..UnreadableEntry("rel", ##class(Graph.KG.LedgerApply).TupleJson(tS, tP, tO, tG), $Select(tAttr = "*": "", 1: "qual:" _ $Extract(tAttr, 3, *)), tRow))
                    }
                }
            }
        }
    }
    Return tOut.%ToJSON()
}

ClassMethod UnreadableEntry(pKind As %String, pId As %String, pAttr As %String, pRow As %String) As %DynamicObject
{
    Set tObj = {}
    Do tObj.%Set("attr", pAttr)
    Set tMark = {}.%FromJSON($ListGet(pRow, 2))
    If tMark.%GetTypeOf("detail") = "null" { Do tObj.%Set("detail", "", "null") } Else { Do tObj.%Set("detail", tMark.%Get("detail")) }
    Do tObj.%Set("id", pId)
    Do tObj.%Set("kind", pKind)
    Do tObj.%Set("reason", tMark.%Get("reason"))
    Do tObj.%Set("seq", +$ListGet(pRow, 1), "number")
    Return tObj
}

/// Live statement identity for a tuple ("" when unrecorded). Used by verification.
ClassMethod StmtForTuple(pS As %String, pP As %String, pO As %String, pGraph As %String = "") As %String
{
    Return $Get(^IVG.Ledger("tuple", pS, pP, pO, ..GKey(pGraph)), "")
}

ClassMethod StageChunk(pToken As %String, pIndex As %Integer, pChunk As %String) As %Status
{
    Set ^||IVG.LedgerStage(pToken, pIndex) = pChunk
    Quit $$$OK
}

ClassMethod Count(pKind As %String) As %Status
{
    Quit ##class(Graph.KG.LedgerStats).Bump(pKind)
}

ClassMethod RecordVerify(pResult As %String) As %Status
{
    Set tSC = $$$OK
    Set tTxnLevel = $TLevel
    Try {
        TSTART
        Set tStats = ##class(Graph.KG.LedgerStats).Ensure()
        If $IsObject(tStats) {
            Set tStats.LastVerifyMs = ..NowMs()
            Set tStats.LastVerifyResult = pResult
            Set tSC = tStats.%Save()
        }
        If $$$ISERR(tSC) { TROLLBACK 1 } Else { TCOMMIT }
    } Catch ex {
        While $TLevel > tTxnLevel { TROLLBACK 1 }
        Set tSC = ex.AsStatus()
    }
    Quit tSC
}

/// Admin utility: rebuild indices of the structural tables so phantom rows (left by
/// %NOINDEX loads) become visible to DELETE, COUNT and ORDER BY scans.
/// rdf_edges is rebuilt by BUILD INDEX FOR TABLE like the rest. Its adjacency index
/// (idx_edges_adj, Graph.KG.AdjIndex, spec 252) is a functional index again: the build runs
/// its PurgeIndex, which removes ^KG("out"/"in") and the degree cache for every graph
/// (Adjacency.RemoveAll), and then rebuilds them from the rows, so readers can see too few
/// edges while it runs. ^NKG and the temporal stores are not touched.
/// Answers the number of tables rebuilt (4). IRIS checks BUILD INDEX for the caller (it needs %BUILD_INDEX); a
/// refused or failed one is raised, naming the table. It was caught, and the SQL procedure rebuild_edge_indices
/// answered 0 to a caller who may not (4.6.0 R289).
/// pSchema is a schema name: a letter, then letters, digits and underscores, as an IVG Schema name is. Anything else
/// is refused before any statement runs. It was pasted into BUILD INDEX, so "Graph_KG.nodes --" ran as SQL (R294).
ClassMethod RebuildEdgeIndices(pSchema As %String = "Graph_KG") As %Integer
{
    If '$Match(pSchema, "[A-Za-z][A-Za-z0-9_]*") {
        Throw ##class(%Exception.StatusException).CreateFromStatus($$$ERROR($$$GeneralError, "rebuild_edge_indices: schema '" _ pSchema _ "' is not an SQL identifier"))
    }
    Set tN = 0
    For tTable = "nodes", "rdf_labels", "rdf_props", "rdf_edges" {
        Set tQualified = pSchema _ "." _ tTable
        Set tRS = ##class(%SQL.Statement).%ExecDirect(, "BUILD INDEX FOR TABLE " _ tQualified)
        If tRS.%SQLCODE < 0 {
            Throw ##class(%Exception.SQL).CreateFromSQLCODE(tRS.%SQLCODE, tRS.%Message _ " (rebuilding the indexes of " _ tQualified _ ")")
        }
        Set tN = tN + 1
    }
    Return tN
}

/// Test/admin reset: removes all ledger state, bypassing the immutability triggers.
ClassMethod PurgeAll() As %Status
{
    Kill ^IVG.Ledger
    Do ##class(Graph.KG.LedgerRevision).%KillExtent()
    Do ##class(Graph.KG.LedgerStats).%KillExtent()
    Quit $$$OK
}

/// Enable the ledger. never-enabled → genesis revision (seq 1); disabled → enabled with
/// adoption_needed=true; enabled → idempotent no-op. Returns JSON.
ClassMethod Enable(pStrict As %Boolean = 0, pMaxOps As %Integer = 50000, pReconBound As %Integer = 250000, pSchema As %String = "Graph_KG") As %String
{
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
        Set tErr = ##class(Graph.KG.LedgerGenesis).Capture(tSeq, pSchema, .tRecords, .tFirst, .tLast)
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

ClassMethod Disable() As %String
{
    Set tObj = {}
    Do tObj.%Set("ok", 1, "boolean")
    Set tState = ..State()
    If tState '= "enabled" {
        Do tObj.%Set("state", tState)
        Return tObj.%ToJSON()
    }
    Set tTxnLevel = $TLevel
    Try {
        TSTART
        Set ^IVG.Ledger("meta", "state") = "disabled"
        Set tStats = ##class(Graph.KG.LedgerStats).Ensure()
        Set tStats.State = "disabled", tStats.DisabledMs = ..NowMs()
        Set tSC = tStats.%Save()
        If $$$ISERR(tSC) {
            TROLLBACK 1
            Return ..Err("inconsistent", $System.Status.GetErrorText(tSC))
        }
        TCOMMIT
    } Catch ex {
        While $TLevel > tTxnLevel { TROLLBACK 1 }
        Return ..Err("inconsistent", ex.DisplayString())
    }
    Do tObj.%Set("state", "disabled")
    Return tObj.%ToJSON()
}

ClassMethod SetStrict(pFlag As %Boolean) As %String
{
    If ..State() = "never-enabled" Return ..Err("not_enabled", "ledger has not been enabled")
    Set tTxnLevel = $TLevel
    Try {
        TSTART
        Set ^IVG.Ledger("meta", "strict") = +pFlag
        Set tStats = ##class(Graph.KG.LedgerStats).Ensure()
        Set tStats.Strict = +pFlag
        Set tSC = tStats.%Save()
        If $$$ISERR(tSC) {
            TROLLBACK 1
            Return ..Err("inconsistent", $System.Status.GetErrorText(tSC))
        }
        TCOMMIT
    } Catch ex {
        While $TLevel > tTxnLevel { TROLLBACK 1 }
        Return ..Err("inconsistent", ex.DisplayString())
    }
    Set tObj = {}
    Do tObj.%Set("ok", 1, "boolean")
    Do tObj.%Set("strict", (+pFlag = 1), "boolean")
    Return tObj.%ToJSON()
}

/// ---------------------------------------------------------------- commit

/// pPayload: canonical changeset JSON, or a stage token when meta.staged is true.
/// pMetaJson: {"fingerprint","expected_head","idempotency_key","kind","schema","staged"}.
///
/// 4.7.0: inside a transaction the caller opened ($TLEVEL above 0) the commit is a level nested in it: TCOMMIT only
/// lowers $TLEVEL back to the caller's, so the caller's commit keeps the revision and its writes and the caller's
/// rollback takes back both, and a refused changeset takes back its own level alone (TROLLBACK 1). It used to refuse
/// (transaction_open, spec 213 FR-047); FR-047's invariant, a revision exists if and only if its mutations are
/// visible, holds either way, as both are in one transaction. The head lock is released by the Lock - below only when
/// the outermost transaction ends (an unlock inside a transaction waits for its end), so no other commit builds on a
/// head the caller may still roll back.
ClassMethod Commit(pPayload As %String, pMetaJson As %String) As %String
{
    Quit ..CommitAs(pPayload, pMetaJson, 0)
}

/// The system's own adoption revision (verify(adopt=True)): the one revision kind besides a changeset that a commit
/// writes. Commit refuses every kind but "changeset" (spec 265 FR-032 exempts the system's revisions from the shapes,
/// not a caller's changeset that names one), so a caller cannot make its changeset an adoption by naming the kind.
ClassMethod CommitAdoption(pPayload As %String, pMetaJson As %String) As %String
{
    Quit ..CommitAs(pPayload, pMetaJson, 1)
}

ClassMethod CommitAs(pPayload As %String, pMetaJson As %String, pAdoption As %Boolean) As %String
{
    Set tResult = "", tBump = "", tOk = 0, tToken = ""
    Set tTxnLevel = $TLevel
    Try {
        TSTART
        Set tResult = ..CommitInTxn(pPayload, pMetaJson, .tBump, .tOk, .tToken, pAdoption)
        Lock -^IVG.Ledger("head")
        If tOk { TCOMMIT } Else { TROLLBACK 1 }
    } Catch ex {
        While $TLevel > tTxnLevel { TROLLBACK 1 }
        Lock -^IVG.Ledger("head")
        Set tResult = ..Err("inconsistent", ex.DisplayString())
        Set tBump = "", tOk = 0
    }
    If tToken '= "" Kill ^||IVG.LedgerStage(tToken)
    If tBump '= "" Do ##class(Graph.KG.LedgerStats).Bump(tBump)
    // 4.8.0: a commit that grew a graph table past the size its statistics were taken at tunes it, once the
    // revision is committed and outside any transaction (a commit nested in the caller's leaves it to a later
    // write). The answer names what was tuned or failed (table_stats); nothing due costs two global reads a table.
    If tOk && ($TLevel = 0) {
        Set tTune = ##class(Graph.KG.TableTune).AfterWrite(..SchemaOfMeta(pMetaJson))
        If tTune '= "" Set tResult = ..WithTableStats(tResult, tTune)
    }
    Return ..LargeOut(tResult)
}

/// The IVG Schema a commit's meta names (Graph_KG when it names none).
ClassMethod SchemaOfMeta(pMetaJson As %String) As %String
{
    Set tSchema = "Graph_KG"
    Try {
        Set tSchema = ..MetaGet({}.%FromJSON(pMetaJson), "schema", "Graph_KG")
    } Catch ex {
        // CommitInTxn refuses a meta it cannot read, so a committed revision has a readable one
        Do ##class(Graph.KG.TableTune).Log("a commit's meta could not be read for its schema: " _ ex.DisplayString())
    }
    Quit tSchema
}

/// pResult (a commit's answer) with pTune (Graph.KG.TableTune.AfterWrite's report) as its table_stats.
ClassMethod WithTableStats(pResult As %String, pTune As %String) As %String
{
    Set tOut = pResult
    Try {
        Set tObj = {}.%FromJSON(pResult)
        Do tObj.%Set("table_stats", {}.%FromJSON(pTune))
        Set tOut = tObj.%ToJSON()
    } Catch ex {
        // the report is in Graph.KG.TableTune's state and messages.log already; the commit's answer stands
        Do ##class(Graph.KG.TableTune).Log("a commit's answer could not carry its table_stats: " _ ex.DisplayString())
    }
    Quit tOut
}

/// Body of Commit, executed inside TSTART. Sets pOk=1 only when everything was applied
/// and written. Returns the response JSON (success, replay, or error).
ClassMethod CommitInTxn(pPayload As %String, pMetaJson As %String, ByRef pBump As %String, ByRef pOk As %Boolean, ByRef pToken As %String, pAdoption As %Boolean = 0) As %String
{
    Set pOk = 0, pBump = ""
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
        Set tErr = ##class(Graph.KG.LedgerGenesis).Adopt(tOps, tSeq, tSchema, .tRecords, .tFirst, .tLast)
    } Else {
        Set tErr = ##class(Graph.KG.LedgerApply).ApplyAll(tOps, tSeq, tSchema, .tRecords, .tStmtIds, .tFirst, .tLast)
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

/// The answer to a commit that changed nothing (spec 265 FR-035): the head as the caller saw it, flagged unchanged. When
/// a seal was made in the same transaction (pSealed), the transaction is rolled back with it, so the head's chain
/// hash and root are not reported: the seal they came from does not exist afterwards.
ClassMethod UnchangedResponse(pSeq As %Integer, pSealed As %Boolean) As %String
{
    Set tRev = ..RevisionObj(pSeq)
    If '$IsObject(tRev) Return ..Err("inconsistent", "revision row missing for seq " _ pSeq)
    If pSealed {
        Do tRev.%Set("chain_hash", "", "null")
        Do tRev.%Set("state_root", "", "null")
    }
    Set tObj = {}
    Do tObj.%Set("ok", 1, "boolean")
    Do tObj.%Set("revision", tRev)
    Do tObj.%Set("replayed", 0, "boolean")
    Do tObj.%Set("unchanged", 1, "boolean")
    Do tObj.%Set("stmt_ids", {})
    Return tObj.%ToJSON()
}

/// Write mutation records, the LedgerRevision row, head pointer and id maps, and bump
/// the success counters. Caller holds the lock and the transaction. Returns "" or error JSON.
ClassMethod WriteRevision(pSeq As %Integer, pKind As %String, pActor As %String, pActorType As %String, pMessage As %String, pSource As %String, pCorrelation As %String, pIdemKey As %String, pParentId As %String, ByRef pRecords, pStmtFirst As %String, pStmtLast As %String, pObsInstance As %String = "", pObsConnection As %String = "", pObsReadMs As %String = "") As %String
{
    For tI = 1:1:pRecords {
        Set ^IVG.Ledger("rec", pSeq, tI) = pRecords(tI)
    }
    Set tId = ..NewId()
    Set tActor = $Select(pActor = "": "system:ledger", 1: pActor)
    Set tActorType = $Select(pActorType = "": "system", 1: pActorType)
    Set tNow = ..NowMs()
    // Spec 265 FR-011: no revision without a chain hash. The record digests and the hash are written in this
    // transaction, from the facts the row is about to hold.
    Set tErr = ##class(Graph.KG.LedgerChain).ChainRevision(pSeq, pKind, tActor, tActorType, $Username, tNow, +pRecords)
    If tErr '= "" Return tErr
    Set tRev = ##class(Graph.KG.LedgerRevision).%New()
    Set tRev.Seq = pSeq
    Set tRev.RevisionId = tId
    Set tRev.ParentId = pParentId
    Set tRev.Kind = pKind
    Set tRev.Actor = tActor
    Set tRev.ActorType = tActorType
    Set tRev.ConnUser = $Username
    Set tRev.CommittedMs = tNow
    Set tRev.Message = pMessage
    Set tRev.Source = pSource
    Set tRev.CorrelationId = pCorrelation
    Set tRev.IdempotencyKey = pIdemKey
    Set tRev.OpCount = +pRecords
    Set tRev.ObsInstance = pObsInstance
    Set tRev.ObsConnection = pObsConnection
    If pObsReadMs '= "" Set tRev.ObsReadMs = +pObsReadMs
    If pStmtFirst '= "" Set tRev.StmtFirst = +pStmtFirst
    If pStmtLast '= "" Set tRev.StmtLast = +pStmtLast
    Set tSC = tRev.%Save()
    If $$$ISERR(tSC) Return ..Err("inconsistent", "revision row save failed: " _ $System.Status.GetErrorText(tSC), pParentId)
    Set ^IVG.Ledger("head") = pSeq
    Set ^IVG.Ledger("revById", tId) = pSeq
    Set ^IVG.Ledger("idBySeq", pSeq) = tId
    Set tStats = ##class(Graph.KG.LedgerStats).Ensure()
    If $IsObject(tStats) {
        Set tStats.HeadSeq = pSeq
        Set tStats.CommitsOk = tStats.CommitsOk + 1
        Set tSC = tStats.%Save()
        If $$$ISERR(tSC) Return ..Err("inconsistent", "stats save failed: " _ $System.Status.GetErrorText(tSC), pParentId)
    }
    Return ""
}

/// ---------------------------------------------------------------- records

/// Canonical JSON of one mutation record (R14): keys in alphabetical order.
ClassMethod CanonicalRecord(pSeq As %Integer, pOrdinal As %Integer) As %String
{
    Set tRec = $Get(^IVG.Ledger("rec", pSeq, pOrdinal), "")
    If tRec = "" Return ""
    Set tObj = {}
    // Spec 256: a tombstone $LB("redacted", digest, flags, op, entityKind) holds only its digest.
    If $ListGet(tRec, 1) = "redacted" {
        Do tObj.%Set("digest", $ListGet(tRec, 2))
        Set tFlags = [], tF = $ListGet(tRec, 3)
        For tI = 1:1:$Length(tF, ",") { If $Piece(tF, ",", tI) '= "" Do tFlags.%Push($Piece(tF, ",", tI)) }
        Do tObj.%Set("flags", tFlags)
        Do tObj.%Set("op", "redacted")
        Do tObj.%Set("ordinal", pOrdinal, "number")
        Do tObj.%Set("redacted_op", $ListGet(tRec, 4))
        Do tObj.%Set("seq", pSeq, "number")
        Return tObj.%ToJSON()
    }
    Do tObj.%Set("attr", $ListGet(tRec, 4), "string")
    Do tObj.%Set("entity_id", $ListGet(tRec, 3), "string")
    Do tObj.%Set("entity_kind", $ListGet(tRec, 2), "string")
    Set tFlags = [], tF = $ListGet(tRec, 8)
    For tI = 1:1:$Length(tF, ",") { If $Piece(tF, ",", tI) '= "" Do tFlags.%Push($Piece(tF, ",", tI)) }
    Do tObj.%Set("flags", tFlags)
    Set tG = $ListGet(tRec, 7)
    If tG = "" { Do tObj.%Set("graph", "", "null") } Else { Do tObj.%Set("graph", tG, "string") }
    Set tNew = $ListGet(tRec, 6)
    If $Extract(tNew) = "N" { Do tObj.%Set("new", "", "null") } Else { Do tObj.%Set("new", $Extract(tNew, 2, *), "string") }
    Do tObj.%Set("op", $ListGet(tRec, 1))
    Do tObj.%Set("ordinal", pOrdinal, "number")
    Set tPrior = $ListGet(tRec, 5)
    If $Extract(tPrior) = "N" { Do tObj.%Set("prior", "", "null") } Else { Do tObj.%Set("prior", $Extract(tPrior, 2, *), "string") }
    Do tObj.%Set("seq", pSeq, "number")
    Return tObj.%ToJSON()
}

/// Paged record reader used by the Python client (R9): the Execute, Fetch and Close of the query
/// Graph.KG.SqlProcs.LedgerRecords, the SQL procedure ledger_records (4.6.0 R084; it was this class's
/// Query Records, whose SQL name Ledger_Records IRIS counts as the same as ledger_records even unprojected).
/// Returns at most pPageSize rows starting at (pSeqFrom, pOrdinalFrom) and never beyond pSeqTo.
/// A tombstone (spec 256) is a row with op "redacted", no id, attribute, values or graph,
/// its digest, and the op it replaced in redacted_op; both are "" on every other row.
ClassMethod RecordsExecute(ByRef qHandle As %Binary, pSeqFrom As %Integer, pSeqTo As %Integer, pOrdinalFrom As %Integer = 1, pPageSize As %Integer = 5000) As %Status
{
    Set tOrd = +pOrdinalFrom - 1
    If tOrd < 0 Set tOrd = 0
    Set qHandle = $ListBuild(+pSeqFrom, tOrd, +pSeqTo, +pPageSize)
    Quit $$$OK
}

ClassMethod RecordsFetch(ByRef qHandle As %Binary, ByRef Row As %List, ByRef AtEnd As %Integer = 0) As %Status [ PlaceAfter = RecordsExecute ]
{
    Set Row = "", AtEnd = 0
    Set tSeq = $ListGet(qHandle, 1), tOrd = $ListGet(qHandle, 2), tSeqTo = $ListGet(qHandle, 3), tLeft = $ListGet(qHandle, 4)
    If tLeft <= 0 { Set AtEnd = 1 Quit $$$OK }
    For {
        If (tSeq = "") || (tSeq > tSeqTo) { Set AtEnd = 1 Quit }
        Set tOrd = $Order(^IVG.Ledger("rec", tSeq, tOrd))
        If tOrd = "" {
            Set tSeq = $Order(^IVG.Ledger("rec", tSeq))
            Set tOrd = 0
            Continue
        }
        Set tRec = ^IVG.Ledger("rec", tSeq, tOrd)
        If $ListGet(tRec, 1) = "redacted" {
            Set Row = $ListBuild(tSeq, tOrd, "redacted", $ListGet(tRec, 5), "", "", "", 1, "", 1, "", $ListGet(tRec, 3), $ListGet(tRec, 2), $ListGet(tRec, 4))
        } Else {
            Set tPrior = $ListGet(tRec, 5), tNew = $ListGet(tRec, 6)
            Set Row = $ListBuild(tSeq, tOrd, $ListGet(tRec, 1), $ListGet(tRec, 2), $ListGet(tRec, 3), $ListGet(tRec, 4), $Extract(tPrior, 2, *), ($Extract(tPrior) = "N"), $Extract(tNew, 2, *), ($Extract(tNew) = "N"), $ListGet(tRec, 7), $ListGet(tRec, 8), "", "")
        }
        Set tLeft = tLeft - 1
        Quit
    }
    Set qHandle = $ListBuild(tSeq, tOrd, tSeqTo, tLeft)
    Quit $$$OK
}

ClassMethod RecordsClose(ByRef qHandle As %Binary) As %Status [ PlaceAfter = RecordsExecute ]
{
    Set qHandle = ""
    Quit $$$OK
}

}
