/// Spec 213 — one immutable row per committed revision (Graph_KG.ledger_revisions).
/// Written only by Graph.KG.Ledger.Commit inside the commit transaction.
/// UPDATE and DELETE are rejected by triggers and %OnBeforeSave (FR-023), with the one
/// spec 256 exception documented on RejectUpdate (ADR-0013).
/// Test/admin reset goes through Graph.KG.Ledger.PurgeAll (%KillExtent bypasses triggers).
Class Graph.KG.LedgerRevision Extends %Persistent [ DdlAllowed, Final, SqlTableName = ledger_revisions ]
{

/// A schema class (4.6.0 R084): compiled into the IVG Schema's package, so for any schema but the default
/// it is <package>.LedgerRevision, and its default storage ^<package>.LedgerRevisionD is that schema's own;
/// the marker tells it from a class of the same name IVG did not make (schema_name.SCHEMA_CLASSES).
Parameter IVGSCHEMACLASS = 1;

Property Seq As %Integer [ Required, SqlFieldName = seq ];

Property RevisionId As %String(MAXLEN = 32) [ Required, SqlFieldName = revision_id ];

Property ParentId As %String(MAXLEN = 32) [ SqlFieldName = parent_id ];

Property Kind As %String(MAXLEN = 16) [ Required, SqlFieldName = kind ];

Property Actor As %String(MAXLEN = 256) [ Required, SqlFieldName = actor ];

Property ActorType As %String(MAXLEN = 32) [ Required, SqlFieldName = actor_type ];

Property ConnUser As %String(MAXLEN = 128) [ SqlFieldName = conn_user ];

Property CommittedMs As %Integer [ Required, SqlFieldName = committed_ms ];

Property Message As %String(MAXLEN = 4000) [ SqlFieldName = message ];

Property Source As %String(MAXLEN = 4000) [ SqlFieldName = source ];

Property CorrelationId As %String(MAXLEN = 256) [ SqlFieldName = correlation_id ];

Property IdempotencyKey As %String(MAXLEN = 256) [ SqlFieldName = idempotency_key ];

Property OpCount As %Integer [ SqlFieldName = op_count ];

Property StmtFirst As %Integer [ SqlFieldName = stmt_first ];

Property StmtLast As %Integer [ SqlFieldName = stmt_last ];

/// These three come after StmtLast on purpose. The class has no Storage block, so the compiler lays a row out in the
/// order of the Property lines, one slot each; a property added before StmtLast moves it, and every row an older release
/// wrote then reads its stmt_first and stmt_last as obs_instance and obs_connection (tests/unit/
/// test_480_persistent_slot_order.py, tests/e2e/test_480_upgrade_ledger_e2e.py). A new property goes at the end.
///
/// Spec 265 story 8: where the recorded state was read from, as the caller said. Revision metadata like message and
/// source: not chained, not state. A redaction empties all three (ClearRevision). The connection descriptor is a short
/// flat JSON object the client has checked for credentials; read_ms is the caller's read time, never used to order.
Property ObsInstance As %String(MAXLEN = 256) [ SqlFieldName = obs_instance ];

Property ObsConnection As %String(MAXLEN = 1024) [ SqlFieldName = obs_connection ];

Property ObsReadMs As %Integer [ SqlFieldName = obs_read_ms ];

Index SeqIdx On Seq [ IdKey, Unique ];

Index RevisionIdIdx On RevisionId [ Unique ];

Index ActorIdx On Actor;

Index ActorTypeIdx On ActorType;

Index CommittedIdx On CommittedMs;

/// history(instance=...) filters on it in the query (spec 265 FR-046).
Index idxledgerobsinstance On ObsInstance [ SqlName = idx_ledger_obs_instance ];

/// The ledger's lookup by correlation id (ledger.revisions(correlation_id=...)). Declared here since 4.6.0 (R150):
/// setup added it with CREATE INDEX, which writes it into the compiled class only, so any reload of this class
/// (tcp-deploy, $System.OBJ.Load) dropped it until the next initialize_schema(). The names are the ones CREATE INDEX
/// gave it, so the entries an existing namespace built stay where this declaration reads them.
Index idxledgercorrelation On CorrelationId [ SqlName = idx_ledger_correlation ];

/// Build idxledgercorrelation when the table has rows and the index has no entry: a namespace whose ledger was
/// written before the index existed gets it declared by the compile that loads this class, which builds nothing, and
/// an equality lookup through an empty index finds no row. Setup calls this after the deploy (GraphSchema.
/// ensure_ledger_index). The index holds an entry for every row, NULL correlation ids included, so a table with
/// rows and an index with none is an unbuilt index.
ClassMethod BuildCorrelationIndex() As %Status
{
	Set tSC = $$$OK
	Set tStorage = ##class(%Dictionary.CompiledStorage).%OpenId($ClassName()_"||Default")
	If '$IsObject(tStorage) Quit $$$ERROR($$$GeneralError, $ClassName()_" has no compiled Default storage")
	Set tData = tStorage.DataLocation, tIndex = tStorage.IndexLocation
	If ($Data(@tData) \ 10) && '$Data(@tIndex@("idxledgercorrelation")) {
		Set tSC = ..%BuildIndices($ListBuild("idxledgercorrelation"), 1, 0)
	}
	Quit tSC
}

/// Reject in-place modification through the SQL path (FR-023).
///
/// One exception, and only one (spec 256, ADR-0013): Graph.KG.LedgerRedact.ClearRevision
/// may empty message, source, correlation_id, idempotency_key and (spec 265) the three observation columns of a
/// revision that has a redacted record. It is let through only when all of these hold: %IVGLedgerRedaction
/// names this row's seq (LedgerRedact sets it around that one UPDATE and nothing else
/// sets it), ^IVG.Ledger("redactedRev", seq) exists (written in the same transaction,
/// after a record of the revision became a tombstone), no other column changes, and all
/// the new values are empty. The exception records itself in redactedRev and in the
/// redaction revision that names the seq. The object path and DELETE stay closed.
Trigger RejectUpdate [ Event = UPDATE, Foreach = row/object ]
{
    // Field references use the SQL field names.
    Set tRedaction = ($Get(%IVGLedgerRedaction) '= "") && ($Get(%IVGLedgerRedaction) = {seq}) && ($Data(^IVG.Ledger("redactedRev", {seq})) > 0)
    If tRedaction {
        Set tRedaction = ('{seq*C}) && ('{revision_id*C}) && ('{parent_id*C}) && ('{kind*C}) && ('{actor*C}) && ('{actor_type*C}) && ('{conn_user*C}) && ('{committed_ms*C}) && ('{op_count*C}) && ('{stmt_first*C}) && ('{stmt_last*C})
    }
    If tRedaction {
        Set tRedaction = ({message*N} = "") && ({source*N} = "") && ({correlation_id*N} = "") && ({idempotency_key*N} = "")
        // spec 265 FR-047: the observation is cleared with the free text
        If tRedaction { Set tRedaction = ({obs_instance*N} = "") && ({obs_connection*N} = "") && ({obs_read_ms*N} = "") }
    }
    If 'tRedaction {
        Set %ok = 0
        Set %msg = "Graph_KG.ledger_revisions is immutable (spec 213 FR-023)"
    }
}

/// Reject deletion through the SQL path (FR-023).
Trigger RejectDelete [ Event = DELETE, Foreach = row/object ]
{
    Set %ok = 0
    Set %msg = "Graph_KG.ledger_revisions is immutable (spec 213 FR-023)"
}

/// Reject re-save of an existing object through the object path (FR-023).
Method %OnBeforeSave(insert As %Boolean) As %Status [ Private, ServerOnly = 1 ]
{
    If 'insert {
        Return $$$ERROR($$$GeneralError, "Graph_KG.ledger_revisions is immutable (spec 213 FR-023)")
    }
    Return $$$OK
}

/// Reject object deletion (FR-023).
ClassMethod %OnDelete(oid As %ObjectIdentity) As %Status [ Private, ServerOnly = 1 ]
{
    Return $$$ERROR($$$GeneralError, "Graph_KG.ledger_revisions is immutable (spec 213 FR-023)")
}

}
