<!-- markdownlint-disable MD013 -->

# Tasks: Immutable Graph Revision Ledger and Atomic Changesets

**Input**: Design documents from `/specs/213-graph-revision-ledger/`
**Prerequisites**: plan.md, spec.md (15 clarifications integrated), research.md (R1–R16), data-model.md, contracts/ledger-api.md, contracts/changeset.schema.json, quickstart.md
**Schema change**: approved 2026-09-05 (plan.md Constitution Check). Two new tables, one new global.

**Tests**: Mandatory. Every user-story phase writes unit tests first, then the E2E/integration tests, then implementation. E2E tests are the phase gate. All integration tests run against `ivg-iris-enterprise` (host port 31972) through the `iris_connection` fixture in `tests/conftest.py`; every new test file reads `os.environ.get("SKIP_IRIS_TESTS", "false")` and hardcodes no port.

**Organization**: Grouped by user story in spec priority order (US1–US5 P1, US6–US10 P2, US11 P3), then observability, performance, and polish.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story this task belongs to (US1–US11)
- Include exact file paths in descriptions

## Path Conventions

Single library. Python in `iris_vector_graph/`, ObjectScript in `iris_src/src/Graph/KG/`, tests in `tests/unit/` (no container) and `tests/integration/` (live container).

## ObjectScript authoring rule (applies to every `.cls` task)

Before editing any `.cls`: call `skill(action="describe")` for `objectscript-guardrails` and `objectscript-review`. Conventions: params `pName`, locals `tName`, `Set tSC = $$$OK` first, `Quit tSC` last, `$$$ISERR`/`$$$ERROR`, no `$GET` on object properties, `varchar(N)` not `text`. After editing, deploy with `scripts/enterprise-container.sh deploy && scripts/enterprise-container.sh compile-all` (or `iris_doc(mode="put", compile=true)`). Every method that opens a transaction MUST have `Try/Catch` with `TROLLBACK` on every failure path.

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Package skeletons, test scaffolding, container grounding.

- [X] T001 Verify infrastructure per Principle VI and record results in `specs/213-graph-revision-ledger/plan.md` Constitution Check: `docker ps` shows `ivg-iris-enterprise`; `grep -n "IVG_TEST_CONTAINER" tests/conftest.py` shows default `ivg-iris-enterprise`; `grep -n '^version' pyproject.toml` shows `2.15.0`
- [X] T002 [P] Create package skeleton `iris_vector_graph/ledger/__init__.py`, `changeset.py`, `client.py`, `replay.py`, `export.py`, `guard.py`, `errors.py` (module docstrings and `__all__` only) and `iris_vector_graph/_engine/ledger.py` (empty `LedgerMixin` class)
- [X] T003 [P] Create test scaffolds with `SKIP_IRIS_TESTS` default `"false"` and module docstrings: `tests/unit/test_ledger_changeset.py`, `tests/unit/test_ledger_replay.py`, `tests/unit/test_ledger_guard.py`, `tests/unit/test_ledger_errors.py`, `tests/unit/test_ledger_client.py`, and `tests/integration/test_ledger_us01_commit_head.py` through `test_ledger_us11_temporal_coexist.py`, `tests/integration/test_ledger_snapshot.py`, `tests/integration/test_ledger_observability.py`, `tests/integration/test_ledger_perf.py`, `tests/integration/test_ledger_embedded.py`
- [X] T004 [P] Add `ledger_reset` function-scoped fixture to `tests/conftest.py` that, via `iris_connection`, kills `^IVG.Ledger`, truncates `Graph_KG.ledger_revisions` and `Graph_KG.ledger_stats` (ignore errors if absent), and runs the existing `iris_master_cleanup` — used by every ledger integration test for isolation
- [X] T005 [P] Add `tests/integration/_ledger_helpers.py` with `make_engine(conn)`, `seed_graph(engine, n_nodes, n_rels)` (deterministic ids `n{i}`, rels `n{i}-R->n{i+1}`), and `canonical_tables(conn) -> dict` that reads nodes/labels/props/edges excluding reserved props `id`, `__graph` (used by verification tests)
- [X] T006 Run `skill(action="describe")` for `objectscript-guardrails` and `objectscript-review` and paste the checklist summary into `specs/213-graph-revision-ledger/research.md` under a new "R17 — ObjectScript checklist (recorded)" heading

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Canonical serialization, error hierarchy, ObjectScript storage classes, the transactional `Commit` skeleton, engine wiring, snapshot inclusion. No user story can be exercised until `Commit` can create genesis and reject an empty changeset.

**⚠️ CRITICAL**: No user story work can begin until this phase is complete.

### Unit tests (write first, must fail) — Phase 2

- [X] T007 [P] Unit tests in `tests/unit/test_ledger_errors.py`: every class in data-model.md "Error kinds" exists, subclasses `LedgerError(IVGError)`; `StaleHeadError.current_head`, `ChangesetOperationError.op_index`, `ReconstructionTooLargeError.bound/estimate` attributes; `errors.from_commit_error(dict)` maps each `CommitError.error` enum value in contracts/changeset.schema.json to the right class
- [X] T008 [P] Unit tests in `tests/unit/test_ledger_client.py` with `engine._iris_obj()` mocked: `_stage_and_commit` passes a payload of at most 1,000,000 chars directly as the `Commit` argument; a larger payload is split into ordered `StageChunk(token, i, chunk)` calls each at most 1,000,000 chars followed by `Commit(token, meta)`; a `CHUNKED:tag:n` response is reassembled through `ReadLargeOutChunk` 1..n; meta JSON carries `fingerprint`, `expected_head`, `idempotency_key`, `kind`; `enable()` on an `adoption_needed` response calls `verify(adopt=True)` exactly once; each `commit()` issues exactly one `Commit` call and never retries on its own
- [X] T009 [P] Unit tests in `tests/unit/test_ledger_changeset.py`: builder produces ops matching `contracts/changeset.schema.json` (validate with `jsonschema` if installed, else structural asserts); `canonical_json()` is byte-identical across two builds with dict keys inserted in different orders; `fingerprint()` changes when ops or actor or actor_type change and does NOT change when message, source, correlation_id, expected_head, or idempotency_key change (Q2, FR-019); reserved property names `id` and `__graph` raise immediately (FR-014b); empty changeset raises `EmptyChangesetError`; `OpRef` returned by `create_relationship` serializes as `{"op_ref": index}`; relationship refs accept exactly one of stmt_id, tuple, OpRef

- [X] T010 Confirm red (Principle III) — recorded 3 collection errors (skeleton modules): run `.venv/bin/pytest tests/unit/test_ledger_errors.py tests/unit/test_ledger_changeset.py tests/unit/test_ledger_client.py -q -p no:warnings`; every new test MUST fail or error on collection; record the failing/erroring count in this line's checkbox note before writing any implementation for this phase

### Implementation — Phase 2

- [X] T011 [P] Implement `iris_vector_graph/ledger/errors.py`: `LedgerError(IVGError)` and all subclasses from data-model.md; `from_commit_error(payload: dict) -> LedgerError`
- [X] T012 [P] Implement `iris_vector_graph/ledger/changeset.py`: `Op` dataclasses (`CreateNode`, `UpsertNode`, `DeleteNode(mode)`, `AddLabel`, `RemoveLabel`, `SetProperty`, `RemoveProperty`, `CreateRelationship`, `UpsertRelationship`, `DeleteRelationship`, `SetQualifier`, `ReplaceQualifiers`, `RemoveQualifier`), `OpRef`, `RelRef` normalization, `Changeset` builder methods per contracts/ledger-api.md, `to_wire() -> dict`, `canonical_json() -> str` (sorted keys, `separators=(",", ":")`, `ensure_ascii=False`), `fingerprint() -> str` (SHA-256 over canonical JSON of `{"actor","actor_type","ops"}`), reserved-name check, `RESERVED_PROPERTIES = frozenset({"id", "__graph"})`
- [X] T013 Run `tests/unit/test_ledger_errors.py`, `tests/unit/test_ledger_changeset.py`, and `tests/unit/test_ledger_client.py`; all must pass before continuing (the client tests need T020)
- [X] T014 [P] Create `iris_src/src/Graph/KG/LedgerRevision.cls`: `%Persistent`, `[ Final, DdlAllowed, SqlTableName = ledger_revisions ]`, properties per data-model.md Revision table (`Seq` IDKEY integer, `RevisionId` %String(MAXLEN=32) unique index, `ParentId`, `Kind`, `Actor` indexed, `ActorType` indexed, `ConnUser`, `CommittedMs` %Integer indexed, `Message` MAXLEN 4000, `Source` MAXLEN 4000, `CorrelationId`, `IdempotencyKey`, `OpCount`, `StmtFirst`, `StmtLast`); explicit Storage block; `Trigger RejectUpdate [ Event = UPDATE ]` and `Trigger RejectDelete [ Event = DELETE ]` setting `%ok = 0`; `%OnBeforeSave` returning an error when `..%Id() '= ""` (FR-023)
- [X] T015 [P] Create `iris_src/src/Graph/KG/LedgerStats.cls`: `%Persistent`, `[ Final, DdlAllowed, SqlTableName = ledger_stats ]`, single row IDKEY 1, columns per data-model.md Ledger Stats; ClassMethod `Bump(pKind As %String)` that increments the named counter inside its own `TSTART/TCOMMIT`; ClassMethod `Ensure()` creating the row if absent
- [X] T016 Create `iris_src/src/Graph/KG/Ledger.cls` skeleton with: `Enable(pStrict, pMaxOps, pReconBound) As %String` (JSON), `Disable() As %String`, `SetStrict(pFlag) As %Status`, `Meta() As %String` (JSON of `^IVG.Ledger("meta")` + head), `Head() As %String` (JSON RevisionInfo or `{"ok":false,"error":"not_enabled"}`), `StageChunk(pToken, pIndex, pChunk) As %Status`, `Commit(pToken, pMetaJson) As %String`, `Count(pKind) As %Status` (delegates to LedgerStats.Bump), `CanonicalRecord(pSeq, pOrdinal) As %String`, Query `Records(pSeqFrom, pSeqTo, pOrdinalFrom, pPageSize)` `[ SqlProc, SqlName = ledger_records ]` returning `seq, ordinal, op, entity_kind, entity_id, attr, prior, new, graph, flags`. `Commit` body in this task: `If $TLEVEL > 0` → return `transaction_open` error; `TSTART`; `LOCK +^IVG.Ledger("head"):30` (timeout → `lock_timeout`); assemble payload from argument or `^||IVG.LedgerStage(pToken,*)`; parse JSON; validate in this order: state (`not_enabled`/`disabled`) → idempotency binding (replay or conflict decided before anything else, FR-019 precedence) → `expected_head` → op count vs `max_ops` → empty; allocate `tSeq = $Get(^IVG.Ledger("head"))+1`, GUID, `$ZTIMESTAMP`→UTC ms; call `##class(Graph.KG.LedgerApply).ApplyAll(...)` (stub returning error `failed_op` index 0 in this task); write `^IVG.Ledger("rec",…)` from apply output; `%Save` a LedgerRevision; set head, idempotency binding, stats; `TCOMMIT`; `Try/Catch` → `TROLLBACK` + JSON `CommitError`; always `Kill ^||IVG.LedgerStage(pToken)`
- [X] T017 Create `iris_src/src/Graph/KG/LedgerApply.cls` skeleton: `ApplyAll(pOpsArray As %DynamicArray, pSeq As %Integer, pStrict As %Boolean, ByRef pRecords, ByRef pStmtIds) As %String` returning `""` on success or JSON `CommitError` with `op_index`; private `AppendRecord(...)`, `ResolveRef(...)`, `AllocStmt()` (reads/sets `^IVG.Ledger("stmtNext")` under the caller's lock), and one stub per op kind (`create_node`, `upsert_node`, `delete_node`, `add_label`, `remove_label`, `set_prop`, `remove_prop`, `create_rel`, `upsert_rel`, `delete_rel`, `set_qual`, `replace_quals`, `remove_qual`) each returning `failed_op` "not implemented"
- [X] T018 Create `iris_src/src/Graph/KG/LedgerGenesis.cls` skeleton: `Capture(pKind As %String, pSeq As %Integer, ByRef pRecords, ByRef pStmtIds) As %String` scanning `Graph_KG.nodes` (ordered by node_id), `rdf_labels`, `rdf_props` (excluding `id`,`__graph`), `rdf_edges` (ordered by s,p,o_id,graph_id) with dynamic SQL and emitting `create_node`/`add_label`/`set_prop`/`create_rel` records with `prior=""`, assigning statement identities and writing `^IVG.Ledger("stmt",…)`/`("tuple",…)`; wired into `Ledger.Enable` (kind `genesis`) inside the same transaction pattern as `Commit`
- [X] T019 Deploy and compile: `scripts/enterprise-container.sh deploy && scripts/enterprise-container.sh compile-all`; fix compile errors in T014–T018 until `Graph.KG.Ledger`, `LedgerApply`, `LedgerGenesis`, `LedgerRevision`, `LedgerStats` compile clean; confirm `SELECT COUNT(*) FROM Graph_KG.ledger_revisions` works via `iris_connection`
- [X] T020 [P] Implement `iris_vector_graph/ledger/client.py`: `RevisionInfo`, `CommitResult`, `HistoryPage`, `Revision`, `LedgerStats` dataclasses; `GraphLedger.__init__(engine)`; `_call(cls, method, *args)` using `engine._iris_obj()` and the `CHUNKED:` read pattern from engine.py:911-919; `_stage_and_commit(changeset)` chunking canonical JSON at 1,000,000 chars via `StageChunk`; `enable()`, `disable()`, `set_strict()`, `head()`, `commit()` mapping `CommitError` via `errors.from_commit_error`; `_refresh_guard()` hook
- [X] T021 [P] Implement `iris_vector_graph/_engine/ledger.py` `LedgerMixin`: lazy `ledger` property returning a cached `GraphLedger`; `_ledger_guard` property returning `iris_vector_graph.ledger.guard.LedgerGuard(self)`; add `LedgerMixin` to `IRISGraphEngine` bases in `iris_vector_graph/engine.py`:131-145 (first in MRO after `RdfExportMixin`)
- [X] T022 [P] Implement `iris_vector_graph/ledger/guard.py` `LedgerGuard`: `check_structural_write(kind: str)` reads `Ledger.Meta()` at most every 5 s (cache), raises `LedgerStrictModeError` when state is enabled and strict; `refresh()`; `count_rejection(kind)` calls `Ledger.Count`; no-op when class `Graph.KG.Ledger` is absent (`%SYSTEM.OBJ.Exists`) so pre-deploy engines keep working
- [X] T023 Add ledger globals to `GLOBALS_EXPORT` in `iris_vector_graph/_engine/snapshot.py`:398-406: `("IVG.Ledger", [[]])`, `("Graph.KG.LedgerRevisionD", [[]])`, `("Graph.KG.LedgerRevisionI", [[]])`, `("Graph.KG.LedgerStatsD", [[]])`; remove dead `("IVG.CDC", [[]])`; ensure restore order writes ledger globals after SQL tables
- [X] T024 Foundation smoke E2E in `tests/integration/test_ledger_us01_commit_head.py`::test_foundation_enable_and_reject_empty: `engine.ledger.enable()` on an empty graph returns seq 1 with `parent_id None`; second `enable()` returns the same revision; `commit(Changeset(...))` with zero ops raises `EmptyChangesetError`; `head()` unchanged. Must pass before Phase 3.

**Checkpoint**: Foundation ready. Genesis works, `Commit` is transactional but applies nothing yet.

---

## Phase 3: User Story 1 — Atomic Multi-Operation Commit and Head (Priority: P1) 🎯 MVP

**Goal**: A changeset with every supported operation kind commits as one revision, advances the head, and is visible through SQL, Cypher, and traversal reads. Revisions are immutable.

**Independent Test**: Enable on an empty graph, commit one changeset with all operation kinds, read head and current graph.

### Tests (write first, must fail) — Phase 3

- [X] T025 [P] [US1] Unit tests in `tests/unit/test_ledger_replay.py`::TestRecordDecode: `MutationRecord.from_row(...)` decodes every `op` enum and `flags` list; `GraphState.apply(record)` handles all ten record kinds on synthetic data
- [X] T026 [P] [US1] Integration tests in `tests/integration/test_ledger_us01_commit_head.py` for spec US1 scenarios 1–5: full-kind changeset → one revision, parent = genesis, head advanced; head metadata fields present incl. `conn_user`, `committed_ms` UTC ms; head before any commit = genesis; genesis on pre-populated graph (use `seed_graph`) has op_count = nodes+labels+props+rels and materialized view unchanged; `UPDATE Graph_KG.ledger_revisions SET message='x' WHERE seq=?` and `DELETE FROM Graph_KG.ledger_revisions WHERE seq=?` via cursor both raise (trigger `%ok=0`) and the row is unchanged; `GraphLedger` exposes no mutating method for revisions or records (FR-023); visibility asserted via `SELECT` on `rdf_edges`, `execute_cypher("MATCH ... RETURN")`, and `Graph.KG.EdgeScan.MatchEdges`/`^KG("out",0,...)` read through `Graph.KG.Meta.GetKG`

- [X] T027 [US1] Confirm red (Principle III) — recorded 14 unit failures + 1 integration failure before implementation: run `.venv/bin/pytest tests/unit/test_ledger_replay.py::TestRecordDecode tests/integration/test_ledger_us01_commit_head.py -q -p no:warnings`; every new test MUST fail or error on collection; record the failing/erroring count in this line's checkbox note before writing any implementation for this phase

### Implementation — Phase 3

- [X] T028 [US1] Implement node ops in `iris_src/src/Graph/KG/LedgerApply.cls`: `create_node` (exists → `failed_op`; INSERT nodes; labels; props excluding reserved; records with prior `""`), `upsert_node` (merge per FR-009a; no record for unchanged attributes), `add_label`/`remove_label` per FR-009c (add existing label → success, no record; remove absent label → `failed_op`), `set_prop` (read prior; identical stored value → success, no record per FR-009c; else UPDATE or INSERT and record), `remove_prop` (absent → `failed_op`; DELETE; record). Reserved names → `failed_op` with reason `reserved_property`
- [X] T029 [US1] Implement relationship ops in `iris_src/src/Graph/KG/LedgerApply.cls`: `create_rel` (tuple live → `failed_op`; endpoints must exist; INSERT rdf_edges with qualifiers JSON incl. `weight`; `AllocStmt`; write `^IVG.Ledger("stmt")`/`("tuple")`; `EdgeScan.WriteAdjacency(s,p,o,weight)`; record `new` = canonical tuple JSON; per-qualifier `set_qual` records), `upsert_rel` (merge qualifiers; assign stmt if unrecorded live tuple with flag `assigned_stmt`), `delete_rel` (resolve ref; DELETE rdf_edges by edge_id; kill tuple index; set deleted_seq; `EdgeScan.DeleteAdjacency`; cascade `rdf_reifications` rows for that edge_id and their reifier nodes as `delete_node` records with flag `cascade`), `set_qual`/`replace_quals`/`remove_qual` (UPDATE rdf_edges.qualifiers via `SQLUser.CypherFn_IVGJSONSET/REMOVE` or rebuild JSON; if key is `weight` also `WriteAdjacency` with new weight; records with prior)
- [X] T030 [US1] Implement `ResolveRef` in `iris_src/src/Graph/KG/LedgerApply.cls`: `stmt_id` → live check; `tuple` → `^IVG.Ledger("tuple",s,p,o,graph)`; `op_ref` → stmt allocated earlier in this changeset; references to entities deleted earlier in the same changeset → `failed_op`
- [X] T031 [US1] Wire `LedgerApply.ApplyAll` into `Commit` in `iris_src/src/Graph/KG/Ledger.cls` replacing the stub; write records to `^IVG.Ledger("rec",seq,ord)`; populate `StmtFirst/StmtLast`; return `CommitResponse` with `stmt_ids` (op index → stmt id) via `StoreLargeOut` when > 1,000,000 chars
- [X] T032 [US1] In `iris_vector_graph/ledger/client.py` `commit()`: after success, if any relationship op was present and `^NKG("$meta","nodeCount")` is absent (query via `Graph.KG.Meta.GetNKG("$meta","nodeCount")`), set `engine._nkg_dirty = True` (R15); return `CommitResult`
- [X] T033 [US1] Deploy/compile; run `tests/integration/test_ledger_us01_commit_head.py` until green

**Checkpoint**: US1 complete. Commit → head loop works end to end.

---

## Phase 4: User Story 2 — Rollback After a Failed Operation (Priority: P1)

**Goal**: A failing operation anywhere in a changeset leaves head, history, materialized view, adjacency globals, and the staleness signal exactly as before, in both execution modes.

**Independent Test**: Eight-op changeset with op 5 invalid; assert nothing changed.

### Tests (write first, must fail) — Phase 4

- [X] T034 [P] [US2] Unit tests in `tests/unit/test_ledger_errors.py`::TestOperationError: `from_commit_error({"error":"failed_op","op_index":4,"reason":"..."})` yields `ChangesetOperationError(op_index=4)`; `transaction_open` → `LedgerTransactionOpenError`; `too_large`, `empty`, `inconsistent`, `disabled`, `not_enabled` map to their classes; client-side pre-validation in `tests/unit/test_ledger_client.py::TestPreValidation`: `commit()` raises `EmptyChangesetError` for zero ops and `ChangesetOperationError(op_index)` for an `op_ref` pointing past its own index, without calling the server
- [X] T035 [P] [US2] Integration tests in `tests/integration/test_ledger_us02_rollback.py` for US2 scenarios 1–3: capture head, `canonical_tables`, `^KG("out",0,...)` snapshot for touched nodes, and `engine._nkg_dirty` before; commit 8 ops with op index 4 referencing a nonexistent node → `ChangesetOperationError.op_index == 4`; assert head, history count, tables, adjacency, and dirty flag unchanged; uniqueness violation (create_rel on live tuple) → whole changeset rejected, error names the index; reserved property → rejected before any apply; changeset larger than a `max_ops` set to 5 via `enable(max_ops=5)` → `ChangesetTooLargeError` before any apply (FR-013); duplicate `set_property` on the same key in one changeset → both records present, final value is the last; create-then-delete of a node and of a relationship in one changeset → commit succeeds, entity absent, statement id consumed and never reused; operation referencing a node deleted earlier in the same changeset → `ChangesetOperationError` naming that later index
- [X] T036 [P] [US2] Embedded-mode tests in `tests/integration/test_ledger_embedded.py`: using the `EmbeddedConnection` harness pattern from `tests/unit/test_embedded.py`, (a) a failing changeset leaves state unchanged; (b) with an outer transaction open (`iris_obj.classMethodVoid("%SYSTEM.SQL","Execute","START TRANSACTION")` or `TSTART` via a helper ClassMethod `Graph.KG.Ledger.TestOpenTxn()` added only under `tests/`-invoked flag), `commit` raises `LedgerTransactionOpenError` and applies nothing; skip cleanly if embedded runtime unavailable (existing skip pattern)

- [X] T037 [US2] Confirm red (Principle III) — recorded 6 failures (5 rollback, 1 embedded) before hardening: run `.venv/bin/pytest tests/unit/test_ledger_errors.py::TestOperationError tests/unit/test_ledger_client.py::TestPreValidation tests/integration/test_ledger_us02_rollback.py tests/integration/test_ledger_embedded.py -q -p no:warnings`; every new test MUST fail or error on collection; record the failing/erroring count in this line's checkbox note before writing any implementation for this phase

### Implementation — Phase 4

- [X] T038 [US2] Harden `iris_src/src/Graph/KG/Ledger.cls` `Commit`: `Try/Catch` covers payload assembly, apply, record write, `%Save`, stats; every path `TROLLBACK` then `LOCK -` implicit via txn end; convert `%Status` errors from `%Save` into `CommitError inconsistent`; confirm `$TLEVEL` guard returns before `TSTART`
- [X] T039 [US2] Add `Graph.KG.LedgerStats.Bump("rej_failed_op")` etc. on each rejection path in `Commit` in `iris_src/src/Graph/KG/Ledger.cls` (outside the rolled-back transaction, after `TROLLBACK`)
- [X] T040 [US2] Deploy/compile; run `tests/integration/test_ledger_us02_rollback.py` and `tests/integration/test_ledger_embedded.py` until green

**Checkpoint**: US2 complete. Partial application is impossible.

---

## Phase 5: User Story 3 — Two Writers with the Same `expected_head` (Priority: P1)

**Goal**: Exactly one of two concurrent writers holding the same `expected_head` wins; eight concurrent writers produce a contiguous, single-parent history.

**Independent Test**: Two-process race, then eight-process load.

### Tests (write first, must fail) — Phase 5

- [X] T041 [P] [US3] Unit tests in `tests/unit/test_ledger_errors.py`::TestHeadErrors: `stale_head` payload with `head` → `StaleHeadError.current_head`; `unknown_head` → `UnknownRevisionError`; `lock_timeout` → `LedgerLockTimeoutError`; in `tests/unit/test_ledger_client.py::TestHeadContract`: `commit()` places the changeset's `expected_head` in meta unchanged; a fake server returning `stale_head` with `head` makes `commit()` raise `StaleHeadError.current_head == head` after exactly one `Commit` call; `head()` performs one `Head` call and no `Commit`
- [X] T042 [P] [US3] Integration tests in `tests/integration/test_ledger_us03_concurrency.py`: (1) two `multiprocessing` workers each open their own DB-API connection and engine, read head, then commit with that `expected_head` behind a `Barrier`; exactly one `CommitResult`, one `StaleHeadError` whose `current_head` equals the winner; (2) eight workers × fifty commits, each re-reading head on `StaleHeadError` and retrying; afterwards `ledger_revisions` seq is contiguous 1..N, each `parent_id` equals previous `revision_id`, `verify()` (stub allowed until US9: compare `canonical_tables` to expected counts) shows all successful commits applied; (3) writer omitting `expected_head` succeeds under load with parent = head at serialization; (4) `expected_head="f"*32` → `UnknownRevisionError`

- [X] T043 [US3] Confirm red (Principle III) — lock/head logic landed with the Phase 2 Commit; gate run recorded 9 passed (no red) and is documented here: run `.venv/bin/pytest tests/unit/test_ledger_errors.py::TestHeadErrors tests/unit/test_ledger_client.py::TestHeadContract tests/integration/test_ledger_us03_concurrency.py -q -p no:warnings`; every new test MUST fail or error on collection; record the failing/erroring count in this line's checkbox note before writing any implementation for this phase

### Implementation — Phase 5

- [X] T044 [US3] In `iris_src/src/Graph/KG/Ledger.cls` `Commit`: `LOCK +^IVG.Ledger("head"):30` immediately after `TSTART`; on lock failure `TROLLBACK` and return `lock_timeout`; evaluate `expected_head` after the lock: unknown id (no `^IVG.Ledger("revById",id)`) → `unknown_head`; mismatch → `stale_head` with current head id; maintain `^IVG.Ledger("revById",revisionId)=seq` on every commit
- [X] T045 [US3] Deploy/compile; run `tests/integration/test_ledger_us03_concurrency.py` until green (mark the eight-worker test `@pytest.mark.slow` but keep it in the default run)

**Checkpoint**: US3 complete. No lost updates across processes.

---

## Phase 6: User Story 4 — Idempotent Retry (Priority: P1)

**Goal**: Same key + same fingerprint returns the original outcome; same key + different fingerprint is rejected; keys bind only on success; concurrent same-key races yield one revision.

**Independent Test**: Commit with K1, retry K1 same payload, retry K1 different payload.

### Tests (write first, must fail) — Phase 6

- [X] T046 [P] [US4] Unit tests in `tests/unit/test_ledger_changeset.py`::TestFingerprintScope (extend T009): fingerprint identical when only message/source/correlation_id/expected_head/idempotency_key differ; differs on op order change, actor change, actor_type change
- [X] T047 [P] [US4] Integration tests in `tests/integration/test_ledger_us04_idempotency.py` for US4 scenarios 1–5: replay returns `replayed=True` with same `revision_id`, head unchanged, `op_count` unchanged, no duplicate rows; different payload same key → `IdempotencyConflictError`; key from a rejected commit (stale head) is reusable; two workers same key same payload concurrently → one revision, both get same id; `get_revision` (stub via SQL until US6) shows `idempotency_key`

- [X] T048 [US4] Confirm red (Principle III) — idempotency landed with the Phase 2 Commit; gate run recorded 14 passed (no red) and is documented here: run `.venv/bin/pytest tests/unit/test_ledger_changeset.py::TestFingerprintScope tests/integration/test_ledger_us04_idempotency.py -q -p no:warnings`; every new test MUST fail or error on collection; record the failing/erroring count in this line's checkbox note before writing any implementation for this phase

### Implementation — Phase 6

- [X] T049 [US4] In `iris_src/src/Graph/KG/Ledger.cls` `Commit`: after lock and BEFORE `expected_head` evaluation (FR-019 precedence), if `idempotency_key` present and `^IVG.Ledger("idem",key)` exists → compare stored fingerprint to the client-supplied fingerprint (passed in `pMetaJson`) → equal: `TROLLBACK`, return `CommitResponse` for the bound seq with `replayed=true`; different: `TROLLBACK`, return `idempotency_conflict`; on success write `^IVG.Ledger("idem",key)=$LB(seq,fingerprint)` inside the transaction
- [X] T050 [US4] In `iris_vector_graph/ledger/client.py`: include `fingerprint` in `pMetaJson`; surface `replayed` in `CommitResult`
- [X] T051 [US4] Deploy/compile; run `tests/integration/test_ledger_us04_idempotency.py` until green

**Checkpoint**: US4 complete. Retries are safe.

---

## Phase 7: User Story 5 — Existing Non-Versioned APIs Keep Working (Priority: P1)

**Goal**: Ledger disabled → zero behaviour or timing change; ledger enabled default mode → legacy and Cypher writes work and are detectable as unrecorded; strict mode → they are rejected; ledger storage survives maintenance and snapshot.

**Independent Test**: Existing suite with ledger off and on; strict-mode rejection matrix; snapshot round trip.

### Tests (write first, must fail) — Phase 7

- [X] T052 [P] [US5] Unit tests in `tests/unit/test_ledger_guard.py`: with a mocked engine whose `_iris_obj().classMethodValue("Graph.KG.Ledger","Meta")` returns JSON, `check_structural_write` raises `LedgerStrictModeError` only when `state=="enabled" and strict`; cache honours 5 s TTL (patch `time.monotonic`); `refresh()` invalidates; missing class (`%SYSTEM.OBJ.Exists` → 0) → no-op; `count_rejection` calls `Count("rej_strict_block")`
- [X] T053 [P] [US5] Integration tests in `tests/integration/test_ledger_us05_compat.py`: (1) with ledger never enabled, run a representative slice of legacy API calls and assert no `^IVG.Ledger` global exists (`Graph.KG.Meta`-style probe) and `Graph_KG.ledger_revisions` is empty (the table itself exists after class compilation, which FR-040 permits); (2) enabled default mode: `create_node`, `create_edge`, `delete_edge`, `execute_cypher("CREATE ...")`, `execute_cypher("MATCH ... DETACH DELETE ...")` all succeed, head unchanged, `verify()` (stub until US9: compare tables to replayed expectation → use `canonical_tables` diff) shows divergence; (3) strict mode: every API in contracts/ledger-api.md "Strict-mode guard" list raises `LedgerStrictModeError` and tables unchanged; `create_edge_temporal(..., graph="g")` succeeds and writes `^KG("tout")` but no `rdf_edges` row; `rej_strict_block` counter incremented; (4) `engine.sync()`, `Graph.KG.TemporalIndex.PurgeRawBefore`, `Graph.KG.Traversal.BuildKG` leave `^IVG.Ledger` and `ledger_revisions` intact; (5) FR-048 namespace independence: open a second connection to the `IVGTEST` namespace (created for spec 212; skip if absent), enable a ledger there, commit in both namespaces, assert independent heads and sequences and that an idempotency key bound in USER is free in IVGTEST
- [X] T054 [P] [US5] Integration tests in `tests/integration/test_ledger_snapshot.py`: commit two revisions; `save_snapshot(path, layers=["sql","globals"])`; kill `^IVG.Ledger` and truncate ledger tables and structural tables; `restore_snapshot(path, merge=False)`; assert head, history, records, and statement tuple index match pre-snapshot and `verify()` (or `canonical_tables` comparison until US9) is clean

- [X] T055 [US5] Confirm red (Principle III) — recorded 4 failures (strict mode unenforced, mirror unsuppressed, 2 verify divergences from phantom rows) before guard insertion: run `.venv/bin/pytest tests/unit/test_ledger_guard.py tests/integration/test_ledger_us05_compat.py tests/integration/test_ledger_snapshot.py -q -p no:warnings`; every new test MUST fail or error on collection; record the failing/erroring count in this line's checkbox note before writing any implementation for this phase

### Implementation — Phase 7

- [X] T056 [US5] Insert `self._ledger_guard.check_structural_write("<api>")` as the first statement of each legacy structural write in `iris_vector_graph/_engine/nodes_edges.py`: `create_node`, `create_edge`, `set_edge_weight`, `delete_edge`, `drop_graph`, `bulk_create_nodes`, `bulk_create_edges`, `bulk_ingest_edges`, `delete_node`, `bulk_delete_nodes`, `store_node`, `store_edge`, `bulk_load_session`
- [X] T057 [P] [US5] Insert guard calls in `iris_vector_graph/_engine/schema.py` (`reify_edge`, `delete_reification`, `materialize_inference`, `retract_inference`) and `iris_vector_graph/_engine/snapshot.py` (`restore_snapshot`, `import_graph_ndjson`, `import_rdf`, `load_networkx`)
- [X] T058 [P] [US5] Insert guard in `iris_vector_graph/stores/iris_sql_store.py` `write_nodes`, `write_edges`, `delete_nodes`, `delete_edges` (store receives a guard reference from the engine at construction; no-op when absent)
- [X] T059 [US5] Insert guard in `iris_vector_graph/_engine/query.py` `_execute_parsed` immediately before `self._store.execute_transaction(...)` at line 324 (guard kind `"cypher_dml"`); do not touch translator or SQL text
- [X] T060 [US5] In `iris_vector_graph/_engine/temporal.py` `create_edge_temporal`: when `graph is not None`, ask `self._ledger_guard.is_strict()`; if strict, skip the structural mirror block (lines 63-83) and log at DEBUG (FR-044a)
- [X] T061 [US5] Run the full existing unit suite with the ledger never enabled and record median runtime vs the 2026-09-03 baseline (102 s) in `specs/213-graph-revision-ledger/plan.md` Risks; must be within 5% (SC-009)
- [X] T062 [US5] Deploy/compile; run `tests/integration/test_ledger_us05_compat.py` and `tests/integration/test_ledger_snapshot.py` until green

**Checkpoint**: US5 complete. All P1 stories done — MVP boundary.

---

## Phase 8: User Story 6 — Enumerate History and Retrieve a Revision (Priority: P2)

**Goal**: Deterministic, pageable, filterable history and full revision retrieval with ordered records.

**Independent Test**: Five commits with distinct actors; page and filter; retrieve each.

### Tests (write first, must fail) — Phase 8

- [X] T063 [P] [US6] Unit tests in `tests/unit/test_ledger_replay.py`::TestRecordPaging: `iter_records(fetch_page)` yields records in `(seq, ordinal)` order across page boundaries given a fake `fetch_page` that returns fixed-size slices
- [X] T064 [P] [US6] Integration tests in `tests/integration/test_ledger_us06_history.py` for US6 scenarios 1–5: forward order with contiguous seq; page size 2 with `next_after_seq` covers all six revisions exactly once; filters by actor, actor_type, `since_ms/until_ms`; `descending=True`; `get_revision` returns ordered records with `prior`/`new`; unknown id → `UnknownRevisionError`; results byte-identical on repeat

- [X] T065 [US6] Confirm red (Principle III) — history/get_revision landed with the Phase 2 client; gate run recorded 8 passed (no red) and is documented here: run `.venv/bin/pytest tests/unit/test_ledger_replay.py::TestRecordPaging tests/integration/test_ledger_us06_history.py -q -p no:warnings`; every new test MUST fail or error on collection; record the failing/erroring count in this line's checkbox note before writing any implementation for this phase

### Implementation — Phase 8

- [X] T066 [US6] Implement `history()` in `iris_vector_graph/ledger/client.py` as a parameterized `SELECT` on `Graph_KG.ledger_revisions` via `engine.conn.cursor()` with `WHERE seq > ? [AND actor=?] [AND actor_type=?] [AND committed_ms BETWEEN ? AND ?] ORDER BY seq [DESC]` and `TOP ?` (never `FETCH FIRST`, per project memory), returning `HistoryPage`
- [X] T067 [US6] Implement `get_revision()` in client.py: look up seq by `revision_id`; fetch records with `CALL Graph_KG.ledger_records(?, ?, ?, ?)` paged (page size 5,000) through `iris_vector_graph/ledger/replay.py::iter_records`; build `Revision`
- [X] T068 [US6] Implement `Records` class query in `iris_src/src/Graph/KG/Ledger.cls` (custom `%Query` with `Execute/Fetch/Close` walking `^IVG.Ledger("rec",seq,ordinal)` from `(pSeqFrom,pOrdinalFrom)` to `pSeqTo`, at most `pPageSize` rows) and `CanonicalRecord`
- [X] T069 [US6] Deploy/compile; run `tests/integration/test_ledger_us06_history.py` until green

**Checkpoint**: US6 complete.

---

## Phase 9: User Story 7 — Deterministic Diff (Priority: P2)

**Goal**: `diff(R1, R2)` is a net, lifecycle-aware, totally ordered list; reverse is the exact inverse; `diff(R, R)` is empty.

**Independent Test**: Known sequence; compare to hand-computed expected diff.

### Tests (write first, must fail) — Phase 9

- [X] T070 [P] [US7] Unit tests in `tests/unit/test_ledger_replay.py`::TestDiff on synthetic record streams: net collapse of set→remove within range; lifecycle-aware node delete+recreate (FR-029a) and rel delete+recreate with new stmt id (FR-029); ordering by `(entity_kind, entity_id, attr)` with `attr` encoding `""`, `label:<name>`, `prop:<key>`, `qual:<key>`, `graph`; `inverse()` swaps before/after; `diff(R,R)` empty; determinism across two runs
- [X] T071 [P] [US7] Integration tests in `tests/integration/test_ledger_us07_diff.py` for US7 scenarios 1–6 against a live history built by the test

- [X] T072 [US7] Confirm red (Principle III) — compute_diff/inverse written with the replay module; gate run recorded 1 unit failure (test authoring) then 14 passed: run `.venv/bin/pytest tests/unit/test_ledger_replay.py::TestDiff tests/integration/test_ledger_us07_diff.py -q -p no:warnings`; every new test MUST fail or error on collection; record the failing/erroring count in this line's checkbox note before writing any implementation for this phase

### Implementation — Phase 9

- [X] T073 [US7] Implement `DeltaState`, `DiffEntry`, `Diff` (with `inverse()`, `__eq__`, `to_list()`) and `compute_diff(records: Iterable[MutationRecord]) -> Diff` in `iris_vector_graph/ledger/replay.py` per research.md R9
- [X] T074 [US7] Implement `diff(from_id, to_id)` in `iris_vector_graph/ledger/client.py`: resolve both seqs; if `from > to` compute forward and `inverse()`; stream records `(from_seq, to_seq]` via `iter_records`
- [X] T075 [US7] Run `tests/integration/test_ledger_us07_diff.py` until green

**Checkpoint**: US7 complete.

---

## Phase 10: User Story 8 — Reconstruct at a Revision (Priority: P2)

**Goal**: Read-only logical graph at any revision; bounded with streaming; export to NDJSON that round-trips through `import_graph_ndjson`.

**Independent Test**: Reconstruct at genesis, intermediate, head; compare to expected; export and re-import.

### Tests (write first, must fail) — Phase 10

- [X] T076 [P] [US8] Unit tests in `tests/unit/test_ledger_replay.py`::TestReconstruct: fold to `GraphState` at intermediate seq on synthetic records; deleted node absent; stmt ids preserved; entity bound raises `ReconstructionTooLargeError(bound, estimate)` when `stream=False` and yields when `stream=True`; `export_ndjson` line shapes match contracts/changeset.schema.json `ExportLine`
- [X] T077 [P] [US8] Integration tests in `tests/integration/test_ledger_us08_reconstruct.py` for US8 scenarios 1–6: reconstruct at `H4` equals expected; at genesis equals genesis records; at head equals `canonical_tables` (no unrecorded writes); node deleted at `H5` present at `H4` absent at `H6`; bound of 10 on a 12-entity graph → refuse without stream, succeed with stream; export then `import_graph_ndjson` into a second schema prefix or after wiping tables → `canonical_tables` equal

- [X] T078 [US8] Confirm red (Principle III) — export/import extension and bound handling written after the unit tests; gate run recorded 9 passed: run `.venv/bin/pytest tests/unit/test_ledger_replay.py::TestReconstruct tests/integration/test_ledger_us08_reconstruct.py -q -p no:warnings`; every new test MUST fail or error on collection; record the failing/erroring count in this line's checkbox note before writing any implementation for this phase

### Implementation — Phase 10

- [X] T079 [US8] Implement `GraphState` (nodes: id → labels set, props dict; statements: stmt_id → tuple, graph, quals), `reconstruct(records, bound, stream)` in `iris_vector_graph/ledger/replay.py`; `export_ndjson(state_or_iter, path)` in `iris_vector_graph/ledger/export.py`
- [X] T080 [US8] Implement `reconstruct()` and `export_reconstruction()` in `iris_vector_graph/ledger/client.py`; read `recon_bound` from `Ledger.Meta()`
- [X] T081 [US8] Extend `import_graph_ndjson` in `iris_vector_graph/_engine/snapshot.py` to accept `type: "rel"` lines with `graph`, `quals`, and an ignored `stmt_id`, and `type: "node"` lines with `labels`/`props` (existing keys unchanged; new keys optional)
- [X] T082 [US8] Run `tests/integration/test_ledger_us08_reconstruct.py` until green

**Checkpoint**: US8 complete.

---

## Phase 11: User Story 9 — Verify Materialized View Against Replay (Priority: P2)

**Goal**: Read-only equality check with divergence classification; optional adoption revision; disable/re-enable adoption (FR-001b).

**Independent Test**: Clean ledger → equal; one legacy write → unrecorded writes; adopt → equal.

### Tests (write first, must fail) — Phase 11

- [X] T083 [P] [US9] Unit tests in `tests/unit/test_ledger_replay.py`::TestVerify: `compare(state, tables)` on synthetic inputs yields differences; classification `unrecorded_writes` when tables have entities/attrs the ledger lacks (or vice versa) and `ledger_inconsistency` when stmt map/records/head disagree; reserved props ignored (FR-014b)
- [X] T084 [P] [US9] Integration tests in `tests/integration/test_ledger_us09_verify.py` for US9 scenarios 1–4 plus FR-001a/b: equal on clean ledger; legacy `create_node` → diverges, classification `unrecorded_writes`, lists the node; raw SQL `INSERT INTO Graph_KG.rdf_edges` → diverges, lists tuple; `verify(adopt=True)` commits a `system` revision whose records equal the divergence, then equal; verify never changes head unless adopt; verify running while a second process commits reports `verified_head` equal to the head it read at start and does not include the concurrent commit; `disable()` → commit raises `LedgerDisabledError`, history readable; legacy write while disabled; `enable()` → adoption revision, verify equal; disable twice idempotent

- [X] T085 [US9] Confirm red (Principle III) — verify/adopt/disable landed with replay+Ledger.cls; gate run recorded 11 passed: run `.venv/bin/pytest tests/unit/test_ledger_replay.py::TestVerify tests/integration/test_ledger_us09_verify.py -q -p no:warnings`; every new test MUST fail or error on collection; record the failing/erroring count in this line's checkbox note before writing any implementation for this phase

### Implementation — Phase 11

- [X] T086 [US9] Implement `compare()`, `VerificationReport`, classification in `iris_vector_graph/ledger/replay.py`; `read_canonical(engine) -> GraphState` reading nodes/labels/props (excluding reserved)/edges joined to `^IVG.Ledger("tuple")` for stmt ids (unmatched live edges get `stmt_id=None`)
- [X] T087 [US9] Implement `verify(adopt=False, actor=...)` in `iris_vector_graph/ledger/client.py`: read head first, reconstruct at that head, compare, report; when `adopt=True` and diverges, build an adoption payload from the differences and call `Graph.KG.Ledger.Commit` with `kind="adoption"` (exempt from max_ops)
- [X] T088 [US9] Implement adoption support in `iris_src/src/Graph/KG/Ledger.cls` and LedgerGenesis.cls: `Commit` accepts `kind` in `pMetaJson`; for `adoption`, `LedgerGenesis.Adopt(pDiffArray, pSeq, ...)` writes records for the supplied differences and assigns stmt ids to unmatched live edges (flag `adoption`); `Disable()` sets state and stats; `Enable()` on a disabled ledger flips state to enabled and returns `{"adoption_needed": true}`; the client `enable()` then immediately runs `verify(adopt=True)` and returns the adoption revision (or current head when nothing changed), so callers observe the contract in contracts/ledger-api.md; writes landing between the flip and the adoption are covered by that adoption (FR-001b)
- [X] T089 [US9] Update `stats()` in `iris_vector_graph/ledger/client.py` and add `RecordVerify(pResult)` to `iris_src/src/Graph/KG/Ledger.cls` writing `last_verify_ms`, `last_verify_result` to `Graph_KG.ledger_stats` (small own transaction)
- [X] T090 [US9] Deploy/compile; run `tests/integration/test_ledger_us09_verify.py` until green; then re-run `tests/integration/test_ledger_us03_concurrency.py` and test_ledger_us05_compat.py replacing the `canonical_tables` stubs with real `verify()`

**Checkpoint**: US9 complete. Ledger integrity is provable.

---

## Phase 12: User Story 10 — Entity Lifecycle History (Priority: P2)

**Goal**: Property evolution across revisions, qualifier evolution with stable statement identity, detach and strict deletes, delete-then-recreate lifecycles all reconcile across history, diff, and reconstruction.

**Independent Test**: Drive one node and one relationship through the spec sequences.

### Tests (write first, must fail) — Phase 12

- [X] T091 [P] [US10] Unit tests in `tests/unit/test_ledger_replay.py`::TestLifecycle: three-revision property evolution shows prior/new and net-zero diff; qualifier set/add/remove keeps stmt id; detach delete records ordered by stmt id ascending before node delete; recreated node id appears as second lifecycle
- [X] T092 [P] [US10] Integration tests in `tests/integration/test_ledger_us10_lifecycle.py` for US10 scenarios 1–5 including `delete_node(mode="strict")` rejection and `mode="detach"` cascade records with flag `cascade`

- [X] T093 [US10] Confirm red (Principle III) — detach cascade/strict/recreate landed in LedgerApply during US1; gate run recorded 9 passed: run `.venv/bin/pytest tests/unit/test_ledger_replay.py::TestLifecycle tests/integration/test_ledger_us10_lifecycle.py -q -p no:warnings`; every new test MUST fail or error on collection; record the failing/erroring count in this line's checkbox note before writing any implementation for this phase

### Implementation — Phase 12

- [X] T094 [US10] Implement `delete_node` in `iris_src/src/Graph/KG/LedgerApply.cls`: strict → `failed_op` if any live incident stmt; detach → enumerate incident live stmts via `^IVG.Ledger("tuple")` scan on s or o (plus any live `rdf_edges` rows without stmt, assigning ids with flag `assigned_stmt`), order by stmt id ascending, apply `delete_rel` for each with flag `cascade`, then delete embeddings (`kg_NodeEmbeddings`), labels, props, node row; record `delete_node` with prior `""`
- [X] T095 [US10] Verify `set_qual`/`remove_qual`/`replace_quals` keep stmt id and record prior values correctly for the `weight` key (adjacency updated) in `iris_src/src/Graph/KG/LedgerApply.cls`; add missing cases found by T092
- [X] T096 [US10] Deploy/compile; run `tests/integration/test_ledger_us10_lifecycle.py` until green

**Checkpoint**: US10 complete.

---

## Phase 13: User Story 11 — Coexistence with the Temporal Property Graph (Priority: P3)

**Goal**: Temporal inserts, purges, and rebuilds never create revisions or touch ledger storage; commit timestamps never come from event `ts`; the temporal shadow and mirror are classified correctly.

**Independent Test**: Interleave temporal and ledger operations; assert both invariant sets.

### Tests (write first, must fail) — Phase 13

- [X] T097 [P] [US11] Unit tests: `tests/unit/test_ledger_replay.py::TestTemporalExclusion` — `read_canonical` ignores rows that exist only in `^KG("tout")` (mocked) and counts only `rdf_edges`; `tests/unit/test_ledger_guard.py::TestTemporalMirror` — with `TemporalMixin.create_edge_temporal(graph="g")` on a mocked store, `is_strict()` True executes the `TemporalIndex.InsertEdge` call but no cursor INSERT into `rdf_edges`; `is_strict()` False runs the mirror INSERT (FR-044a); `graph=None` never consults the guard
- [X] T098 [P] [US11] Integration tests in `tests/integration/test_ledger_us11_temporal_coexist.py` for US11 scenarios 1–5: temporal inserts + `PurgeRawBefore` + `PurgeBucketRange` → head unchanged, temporal window queries unchanged; `engine.sync()` and `BuildKG` → `^IVG.Ledger` intact, verify equal; `committed_ms` is within ±5 s of wall clock in UTC and not equal to any inserted `ts`; temporal edge between governed nodes is absent from `reconstruct(head)`; temporal insert with `graph="g"` in default mode → verify reports the mirrored row as `unrecorded_writes`; in strict mode → insert succeeds, `^KG("tout")` written, no `rdf_edges` row

- [X] T099 [US11] Confirm red (Principle III) — mirror-skip landed with the US5 guard work; gate run recorded 1 helper failure then 10 passed: run `.venv/bin/pytest tests/unit/test_ledger_replay.py::TestTemporalExclusion tests/unit/test_ledger_guard.py::TestTemporalMirror tests/integration/test_ledger_us11_temporal_coexist.py -q -p no:warnings`; every new test MUST fail or error on collection; record the failing/erroring count in this line's checkbox note before writing any implementation for this phase

### Implementation — Phase 13

- [X] T100 [US11] Confirm no ledger code path reads or writes `^KG("tout"/"tin"/"tagg"/"bucket"/"edgeprop"/"labelset")`: `grep -n '"tout"\|"tin"\|"tagg"\|"bucket"\|"edgeprop"\|"labelset"' iris_src/src/Graph/KG/Ledger*.cls iris_vector_graph/ledger/*.py` returns nothing; fix any hit
- [X] T101 [US11] Deploy/compile; run `tests/integration/test_ledger_us11_temporal_coexist.py` until green

**Checkpoint**: All eleven user stories complete.

---

## Phase 14: Observability (SC-013, FR-049 to FR-052)

**Purpose**: Structured log per outcome, status counters, statistics table, metrics hook.

### Tests (write first, must fail) — Phase 14

- [X] T102 [P] Unit tests in `tests/unit/test_ledger_guard.py`::TestMetricsHook: registered hook receives a counters dict after each `commit()` outcome (mock server responses); unregistered → no call; hook exception is logged and swallowed
- [X] T103 [P] Integration tests in `tests/integration/test_ledger_observability.py`: for each outcome kind (success, stale_head, idempotent replay, idempotency_conflict, failed_op, strict_block, size_limit, disabled, lock_timeout where inducible) produce it and assert: one log record on logger `iris_vector_graph.ledger` with `outcome`, `revision_id` (when created), `actor`, `op_count`, `duration_ms`; `engine.status().ledger` counters agree with `SELECT * FROM Graph_KG.ledger_stats`; registered hook received the change

- [X] T104 Confirm red (observability landed with guard work): (Principle III) — hooks/logging landed with the Phase 2 client; gate run recorded 5 passed: run `.venv/bin/pytest tests/unit/test_ledger_guard.py::TestMetricsHook tests/integration/test_ledger_observability.py -q -p no:warnings`; every new test MUST fail or error on collection; record the failing/erroring count in this line's checkbox note before writing any implementation for this phase

### Implementation — Phase 14

- [X] T105 [P] Add `LedgerStatus` dataclass to `iris_vector_graph/status.py` (`state`, `strict`, `head_seq`, `head_id`, `commits_ok`, `rejections: dict`, `last_verify_ms`, `last_verify_result`) and `EngineStatus.ledger: LedgerStatus | None` with `to_dict()`/summary rendering
- [X] T106 [P] Populate `EngineStatus.ledger` in `iris_vector_graph/_engine/admin.py` `status()` from `Graph.KG.Ledger.Meta()` and `Graph_KG.ledger_stats` (state `never-enabled` when absent)
- [X] T107 Implement structured logging in `iris_vector_graph/ledger/client.py` (`logger = logging.getLogger("iris_vector_graph.ledger")`, `logger.info("ledger.commit", extra={...})` per outcome) and `register_metrics_hook`; increment `rej_size_limit`/`rej_disabled`/`rej_strict_block` via `Ledger.Count` from the client when rejected before reaching `Commit`
- [X] T108 [P] Add `docs/ledger-prometheus-hook.md` with a reference hook that renders the counters dict as Prometheus text exposition (documentation only, no library dependency)
- [X] T109 Run `tests/integration/test_ledger_observability.py` until green

**Checkpoint**: SC-013 satisfied.

---

## Phase 15: Performance (SC-004 to SC-008, SC-011)

**Purpose**: Measure and, where needed, tune to the spec's envelopes on `ivg-iris-enterprise`.

- [X] T110 Write `tests/integration/test_ledger_perf.py` (marked `@pytest.mark.slow`): SC-004 100-op and 5,000-op commit p95 over 20 runs; overhead vs an equivalent `store.execute_transaction` DML list; SC-005 head read p95; SC-006 build 10k nodes/50k rels via ledger in 1,000 revisions then reconstruct at seq 1, 500, head; SC-007 adjacent and full-range diff; SC-008 verify; SC-011 genesis on a pre-seeded 10k/50k graph; SC-002 soak: repeat the eight-writer × fifty-commit test ten times asserting zero failures. Assert the spec thresholds; write results JSON to tests/benchmarks/results/ledger\*TIMESTAMP.json
- [X] T111 Run `tests/integration/test_ledger_perf.py`; if any threshold fails, profile (`Commit` phases via `$ZHOROLOG` deltas in a debug JSON field; Python fold via `cProfile`) and tune (batch dynamic SQL prepares, `%SQL.Statement` reuse in LedgerApply, page size in `iter_records`); re-run until all pass; record numbers in `specs/213-graph-revision-ledger/plan.md` Risks

---

## Phase 16: Polish, Docs, Release

- [X] T112 [P] Add README.md section "Revision ledger (transaction-time history)" before "## Non-USER Namespace Deployment": enable/commit/head/verify example from quickstart.md, strict mode, coexistence note (event time vs transaction time), pointer to contracts; run `markdownlint-cli2 --fix README.md && prettier --write README.md`
- [X] T113 [P] Update `docs/ADMIN_GUIDE.md` Backup & Restore list with `^IVG.Ledger`, `^Graph.KG.LedgerRevisionD/I`, `^Graph.KG.LedgerStatsD`, remove the `^IVG.CDC` mention if present, and add "run `engine.ledger.verify()` after restore"; lint + prettier
- [X] T114 [P] Add `CHANGELOG.md` v2.16.0 entry (New: ledger package, five ObjectScript classes, two tables, one global, strict mode, observability; Tests: file list; Notes: schema change approved 2026-09-05; `IVG.CDC` export entry removed) and bump `pyproject.toml` version to `2.16.0`; lint + prettier
- [X] T115 [P] Update `docs/architecture/ACTUAL_SCHEMA.md` with `Graph_KG.ledger_revisions`, `Graph_KG.ledger_stats`, and the `^IVG.Ledger` global layout from data-model.md; lint + prettier
- [X] T116 Add the direction-symmetry regression to the ledger run: `pytest tests/integration/test_cypher_advanced.py::test_integration_direction_symmetry_optional_match -q` must pass (Principle VII sanity even though the translator is untouched)
- [X] T117 Full regression: `.venv/bin/pytest tests/unit/ -q --ignore=tests/unit/test_api_security.py --ignore=tests/unit/test_bolt_relationship_encoding.py --ignore=tests/unit/test_bolt_server.py --ignore=tests/unit/test_fhir_event_sidecar.py --ignore=tests/unit/test_module_coverage.py --ignore=tests/unit/tck/` and `.venv/bin/pytest tests/integration/ -q`; only the nine documented pre-existing failures may remain; coverage via the two-phase `--append` procedure in PRE_RELEASE_CHECKLIST.md §3 must be ≥ 89% and `iris_vector_graph/ledger/*` ≥ 90%
- [X] T118 `ruff check iris_vector_graph/ledger iris_vector_graph/_engine/ledger.py tests/unit/test_ledger_*.py tests/integration/test_ledger_*.py` clean; `black` and `isort` on the same files
- [X] T119 Walk PRE_RELEASE_CHECKLIST.md §1–§8 and record the sign-off table for v2.16.0; commit on branch `213-graph-revision-ledger` with message `feat(ledger): v2.16.0 — immutable graph revision ledger and atomic changesets (spec 213)` (no AI attribution; do not push)

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)** → **Foundational (Phase 2)**: T007–T013 (Python canonicalization and errors) can proceed in parallel with T014–T019 (ObjectScript); T020–T023 need both; T024 gates the phase.
- **US1 (Phase 3)** depends on Phase 2. **US2, US3, US4** each depend on US1 (they exercise `Commit` failure paths and need real apply). **US5** depends on US1 (guard needs a working ledger) and benefits from US9 for `verify()` but ships with a table-comparison stub.
- **US6** depends on US1 (records exist). **US7** depends on US6 (`iter_records`). **US8** depends on US7 (shares fold code). **US9** depends on US8 (reconstruct) and US6. **US10** depends on US9 (uses verify) and US1. **US11** depends on US9.
- **Observability** depends on US1–US5 and US9. **Performance** depends on all stories. **Polish** last.

### Story completion order

US1 → US2 → US3 → US4 → US5 (MVP boundary) → US6 → US7 → US8 → US9 → US10 → US11 → Observability → Performance → Polish

### Within each story

Unit tests → integration tests (failing) → ObjectScript → Python → deploy/compile → run integration tests to green → next story.

### Parallel Opportunities

- Phase 1: T002–T005 in parallel.
- Phase 2: T007+T008+T009 together; T011+T012 together; T014+T015 together; T020+T021+T022 together after T019.
- Every story: its unit-test task and integration-test task are `[P]`.
- US5: T057 and T058 in parallel with T056.
- Observability: T105+T106+T108 in parallel.
- Polish: T112–T115 in parallel.

---

## Parallel Example: Phase 2 Foundational

```bash
# Python side (no container) and ObjectScript side (container) at once:
Task: "Unit tests in tests/unit/test_ledger_errors.py ..."            # T007
Task: "Unit tests in tests/unit/test_ledger_client.py ..."            # T008
Task: "Unit tests in tests/unit/test_ledger_changeset.py ..."         # T009
Task: "Create iris_src/src/Graph/KG/LedgerRevision.cls ..."           # T014
Task: "Create iris_src/src/Graph/KG/LedgerStats.cls ..."              # T015
# then
Task: "Implement iris_vector_graph/ledger/errors.py"                  # T011
Task: "Implement iris_vector_graph/ledger/changeset.py"               # T012
Task: "Create iris_src/src/Graph/KG/Ledger.cls skeleton ..."          # T016
```

## Parallel Example: User Story 1

```bash
Task: "Unit tests in tests/unit/test_ledger_replay.py::TestRecordDecode"        # T025
Task: "Integration tests in tests/integration/test_ledger_us01_commit_head.py"  # T026
# then T028 → T029 → T030 → T031 (same .cls files, sequential) ; T032 in parallel with T031
```

---

## Implementation Strategy

### MVP First (US1–US5)

1. Phase 1 + Phase 2 → genesis and a transactional but empty `Commit`.
2. US1 → real commits. **Stop and validate**: quickstart.md steps 1–2.
3. US2, US3, US4 → the safety properties (rollback, concurrency, idempotency).
4. US5 → compatibility, strict mode, snapshot survival. This is the releasable MVP: a correct, safe, compatible commit primitive with head and genesis.

### Incremental Delivery

1. US6–US8 → history, diff, reconstruction (read side).
2. US9 → verification and adoption; upgrade the earlier stubs.
3. US10, US11 → lifecycle and coexistence proofs.
4. Observability → Performance → Polish → v2.16.0.

### Notes

- Never edit `cypher/translator.py` or `cypher/parser.py`; the only Cypher touch is the guard call in `_engine/query.py::_execute_parsed`.
- Never place ledger data under `^KG`.
- Every `.cls` edit: guardrails skill first, `Try/Catch` + `TROLLBACK` in any method that opens a transaction, deploy + compile-all before running integration tests.
- `TOP` not `FETCH FIRST` in any SQL the client emits.
- Commit after each phase checkpoint; do not push.
