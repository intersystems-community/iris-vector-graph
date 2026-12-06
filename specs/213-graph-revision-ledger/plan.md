<!-- markdownlint-disable MD013 -->

# Implementation Plan: Immutable Graph Revision Ledger and Atomic Changesets

**Branch**: `213-graph-revision-ledger` | **Date**: 2026-09-05 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `/specs/213-graph-revision-ledger/spec.md`

## Summary

Add an opt-in, transaction-time revision ledger over IVG's structural graph.
A caller submits an ordered changeset; one server-side ObjectScript method
applies it inside a single IRIS transaction that spans the canonical SQL rows,
the adjacency globals, and the ledger's own storage, producing exactly one
immutable revision or nothing. Optimistic concurrency (`expected_head`),
idempotency keys, deterministic history, lifecycle-aware diff, bounded
reconstruction, replay verification with adoption, strict mode, and
observability are layered on that primitive. Ledger state lives in a dedicated
global plus two small SQL-projected classes, outside `^KG`, so existing rebuild
and purge paths cannot touch it. Python is a thin client; all existing APIs
remain unchanged and keep working with the ledger enabled.

## Technical Context

**Language/Version**: Python 3.10+ (3.11 in `.venv`, 3.13 verified per CLAUDE.md); ObjectScript on IRIS 2024.1+ (enterprise test image `irishealth:2026.3.0AI.113.0`)
**Primary Dependencies**: `intersystems-irispython` (DB-API + Native API, already required); no new runtime dependency. `hashlib.sha256` and `json` from the standard library for canonical serialization and fingerprints.
**Storage**: New global `^IVG.Ledger`; new persistent classes `Graph.KG.LedgerRevision` (`Graph_KG.ledger_revisions`) and `Graph.KG.LedgerStats` (`Graph_KG.ledger_stats`); existing `Graph_KG.nodes`, `rdf_labels`, `rdf_props`, `rdf_edges`, `rdf_reifications`, `kg_NodeEmbeddings` unchanged; existing `^KG("out"/"in"/"deg"/"degp")` and `^NKG` maintained inside the commit transaction.
**Testing**: `pytest>=7.4` with `iris-devtester>=1.18.1`; unit tests without a container for canonicalization, fingerprinting, replay fold, diff ordering, and the guard; integration and E2E tests against `ivg-iris-enterprise` (host port 31972) using the `iris_connection` fixture; multi-process concurrency test; embedded-mode test.
**Target Platform**: IRIS server (Linux container in tests); Python client in external DB-API mode and embedded-Python mode.
**Project Type**: Single library (`iris_vector_graph` package + `iris_src/src` ObjectScript).
**Performance Goals**: SC-004 commit of 100 ops ≤ 500 ms p95, 5,000 ops ≤ 10 s p95, overhead ≤ 2× an equivalent transactional write; SC-005 head read ≤ 10 ms p95; SC-006 reconstruction of 10k nodes / 50k rels / 1,000 revisions ≤ 30 s; SC-007 adjacent diff ≤ 100 ms p95; SC-008 verification ≤ 60 s; SC-009 existing suite within 5% with ledger disabled.
**Constraints**: All-or-nothing across rows, adjacency globals, and ledger storage in both execution modes (FR-005 to FR-007, FR-047); gap-free sequence under 8 concurrent writers (FR-017, SC-002); no change to the Cypher translator or SQL generation (keeps Principle VII gate untriggered); ledger storage must survive `sync()`, `BuildKG`, temporal purges, index rebuilds, and snapshot save/restore (FR-043); default max 50,000 ops per caller changeset (FR-013), default reconstruction bound 250,000 entities (FR-036).
**Scale/Scope**: Reference graph 10,000 nodes / 50,000 relationships / 1,000 revisions; genesis over that graph ≤ 60 s (SC-011); unbounded history retention (compaction out of scope).

## Constitution Check

_GATE: Must pass before Phase 0 research. Re-check after Phase 1 design._

| Principle                                        | Status                        | Evidence                                                                                                                                                                                                                                                                                                                                                                                         |
| ------------------------------------------------ | ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| I. Library-First                                 | PASS                          | All code in `iris_vector_graph/ledger/`, `iris_vector_graph/_engine/ledger.py`, and `iris_src/src/Graph/KG/Ledger*.cls`; no application-specific surface.                                                                                                                                                                                                                                        |
| II. Compatibility-First                          | PASS                          | Additive only: new `engine.ledger` property, new `EngineStatus.ledger` field, new optional `stmt_id` accepted by `import_graph_ndjson`. No signature changes. Strict mode is opt-in (FR-040 to FR-042).                                                                                                                                                                                          |
| III. Test-First                                  | PASS                          | Every TDD phase in tasks.md (Foundational, US1–US11, Observability) has unit-test and live-E2E tasks first, then an explicit "Confirm red" gate task that runs the new tests and records the failing count before any implementation task, then a "run until green" gate at the end. 13 red gates, 13 green gates.                                                                               |
| IV. IRIS E2E                                     | PASS                          | Container `ivg-iris-enterprise`, host port 31972, managed by `scripts/enterprise-container.sh`; `iris_connection` fixture (default container per `tests/conftest.py:12`); one E2E test module per user story in `tests/integration/`; `SKIP_IRIS_TESTS` defaults `"false"`; no hardcoded ports (env `IVG_PORT`).                                                                                 |
| V. Simplicity                                    | PASS with justification       | Two storage families (global for bulk records, class rows for revisions and stats) — see Complexity Tracking. Client-side replay rather than server-side checkpoints.                                                                                                                                                                                                                            |
| VI. Grounding                                    | PASS                          | Container name verified via `docker ps` and constitution v1.2.0; port 31972 via `scripts/enterprise-container.sh:14`; package version 2.15.0 via `pyproject.toml:7`; schema prefix via `engine.py:164-182`; fixtures via `tests/conftest.py:41-449`. Note: the plan template's `iris_vector_graph`/1972 refers to the community docker-compose service and is superseded by constitution v1.2.0. |
| VII. Cypher Conformance                          | N/A (not triggered)           | No change to `cypher/translator.py`, `cypher/parser.py`, or any SQL-generating code. The strict-mode guard is inserted in `QueryMixin._execute_parsed` before `execute_transaction` (`_engine/query.py:324`), which routes but does not generate SQL. The existing direction-symmetry test remains in the regression run.                                                                        |
| Additional: RDF schema unchanged unless approved | **APPROVED 2026-09-05 (Tom)** | Two new tables (`Graph_KG.ledger_revisions`, `Graph_KG.ledger_stats`) and one new global (`^IVG.Ledger`). Existing tables are not altered. Approval given in-session on 2026-09-05; recorded here per constitution Additional Constraints.                                                                                                                                                       |
| Additional: no `iris-vector-rag` dependency      | PASS                          | None added.                                                                                                                                                                                                                                                                                                                                                                                      |

**Principle IV gate (IRIS-backend features)**:

- [x] A dedicated, named IRIS container: `ivg-iris-enterprise`, managed by `scripts/enterprise-container.sh` (constitution v1.2.0 supersedes the template's community default)
- [x] An explicit e2e test phase (non-optional) covering all eleven user stories
- [x] `SKIP_IRIS_TESTS` defaulting to `"false"` in all new test files
- [x] No hardcoded IRIS ports; resolved via `tests/conftest.py` (`IVG_PORT`, default 31972)

**Post-design re-check (after Phase 1)**: unchanged. The design added no
translator change, no new runtime dependency, and no alteration to existing
tables. The schema-change approval was granted on 2026-09-05; no gate remains
open.

## Project Structure

### Documentation (this feature)

```text
specs/213-graph-revision-ledger/
├── plan.md                  # This file
├── spec.md                  # Feature specification (clarified, 15 Q&A)
├── research.md              # Phase 0: R1–R16 decisions
├── data-model.md            # Phase 1: storage layout, entities, validation, errors
├── quickstart.md            # Phase 1: end-to-end walkthrough
├── contracts/
│   ├── ledger-api.md        # Python API contract
│   └── changeset.schema.json# Wire format (JSON Schema 2020-12)
├── checklists/requirements.md
└── tasks.md                 # Phase 2 (/speckit.tasks — not created here)
```

### Source Code (repository root)

```text
iris_vector_graph/
├── engine.py                        # +LedgerMixin in MRO; no other change
├── status.py                        # +LedgerStatus dataclass; EngineStatus.ledger
├── ledger/                          # NEW package (pure Python, container-free testable)
│   ├── __init__.py                  # exports Changeset, GraphLedger, errors
│   ├── changeset.py                 # Op dataclasses, Changeset builder, canonical_json, fingerprint
│   ├── client.py                    # GraphLedger: enable/disable/head/commit/history/get_revision/stats/hook
│   ├── replay.py                    # MutationRecord, GraphState, Diff, fold(), reconstruct(), diff(), verify()
│   ├── export.py                    # NDJSON export of GraphState
│   ├── guard.py                     # LedgerGuard (strict-mode check, 5 s cache)
│   └── errors.py                    # LedgerError hierarchy
├── _engine/
│   ├── ledger.py                    # NEW LedgerMixin: engine.ledger, _ledger_guard, status wiring
│   ├── nodes_edges.py               # +guard calls at each structural write entry
│   ├── schema.py                    # +guard on reify/inference writers; ObjectScript deploy picks up new classes
│   ├── query.py                     # +guard before execute_transaction in _execute_parsed
│   ├── temporal.py                  # +skip structural mirror when strict (FR-044a)
│   ├── snapshot.py                  # +ledger globals in GLOBALS_EXPORT; import accepts stmt_id; guard on import/restore
│   └── admin.py                     # status(): populate EngineStatus.ledger
└── stores/iris_sql_store.py         # +guard on write_nodes/write_edges/delete_nodes/delete_edges

iris_src/src/Graph/KG/
├── Ledger.cls                       # NEW: Enable/Disable/SetStrict/Head/StageChunk/Commit/Count/CanonicalRecord/Records query
├── LedgerApply.cls                  # NEW: one method per op kind; prior-value capture; record append
├── LedgerGenesis.cls                # NEW: Capture(kind) scan → records; adoption from diff payload
├── LedgerRevision.cls               # NEW: %Persistent, SqlTableName=ledger_revisions
└── LedgerStats.cls                  # NEW: %Persistent, SqlTableName=ledger_stats

tests/
├── unit/
│   ├── test_ledger_changeset.py     # builder rules, canonical JSON stability, fingerprint scope (Q2), reserved names
│   ├── test_ledger_replay.py        # fold/reconstruct/diff on synthetic records; lifecycle rules; inverse; ordering
│   ├── test_ledger_guard.py         # strict-mode guard with mocked store; cache refresh
│   └── test_ledger_errors.py        # error mapping from CommitError JSON
└── integration/
    ├── test_ledger_us01_commit_head.py
    ├── test_ledger_us02_rollback.py          # incl. embedded-mode fail-closed
    ├── test_ledger_us03_concurrency.py       # 2 and 8 processes; SC-002
    ├── test_ledger_us04_idempotency.py
    ├── test_ledger_us05_compat.py            # legacy APIs + Cypher with ledger on/off/strict
    ├── test_ledger_us06_history.py
    ├── test_ledger_us07_diff.py
    ├── test_ledger_us08_reconstruct.py       # incl. export round-trip
    ├── test_ledger_us09_verify.py
    ├── test_ledger_us10_lifecycle.py
    ├── test_ledger_us11_temporal_coexist.py  # incl. sync()/purge survival (FR-043)
    ├── test_ledger_snapshot.py               # save/restore preserves ledger (FR-043)
    ├── test_ledger_observability.py          # SC-013
    └── test_ledger_perf.py                   # SC-004..SC-008, SC-011 (marked slow)
```

**Structure Decision**: Single library. New Python code is isolated in a
`ledger/` subpackage so the replay, diff, and canonicalization logic is
testable without IRIS; a single `LedgerMixin` is the only touch on
`IRISGraphEngine`. New ObjectScript is five classes under the existing
`Graph.KG` package so the existing `deploy_objectscript_classes` and
`scripts/enterprise-container.sh compile-all` paths pick them up with no
build change.

## Design Notes (from research.md)

- **Atomic unit** (R3): `Graph.KG.Ledger.Commit` owns `TSTART`/`TCOMMIT`;
  refuses if `$TLEVEL > 0` (fail-closed, FR-047). IRIS transactions cover
  DDL-table rows, persistent-class rows, and global sets together.
- **Immutability** (FR-023): `LedgerRevision` carries UPDATE/DELETE
  triggers that set `%ok = 0` plus an `%OnBeforeSave` guard; US1 tests attempt
  a direct SQL `UPDATE` and `DELETE` and assert rejection.
- **Check order inside `Commit`** (FR-019 precedence): lock → state →
  idempotency lookup (replay or conflict) → `expected_head` → size/empty →
  apply. Idempotency precedes `expected_head` so a retried changeset that
  carries a now-stale head still replays.
- **Serialization** (R5): `LOCK +^IVG.Ledger("head"):30` inside the
  transaction; released at `TCOMMIT`/`TROLLBACK`. `expected_head` and
  idempotency evaluated under the lock.
- **Identifiers** (R4): GUID revision ids; `head+1` sequence and `stmtNext`
  counter set under the lock (rolled back on failure, therefore gap-free).
- **Transport** (R6): canonical JSON ≤ 1 MB as argument; else chunked into
  `^||IVG.LedgerStage`; large results via existing `StoreLargeOut`.
- **Records** (R7, R14): ten primitive record kinds; prior and new values are
  exact stored strings; `$LB` at rest, canonical JSON on demand.
- **Genesis/adoption** (R8): `LedgerGenesis.Capture` inside `Commit`, exempt
  from size limit, deterministic scan order.
- **Replay/diff/verify** (R9): client-side fold over
  `Graph_KG.ledger_records(...)` pages; lifecycle-aware delta; verify
  classifies `unrecorded_writes` vs `ledger_inconsistency`.
- **Strict mode** (R11): `LedgerGuard` with 5 s cache at every legacy write
  entry and before Cypher `execute_transaction`; temporal mirror skipped.
- **Derived indexes** (R15): adjacency maintained in-transaction via existing
  `EdgeScan` methods; `_nkg_dirty` set when the incremental skeleton is absent.
- **Snapshot** (R13): ledger globals added to export list; dead `IVG.CDC`
  entry removed.

## ObjectScript authoring obligations

Per repository CLAUDE.md, before writing any `.cls`: call
`skill(action="describe")` for `objectscript-guardrails` and
`objectscript-review`; use `pName`/`tName` conventions, `Set tSC = $$$OK` /
`Quit tSC`, `$$$ISERR`/`$$$ERROR`; no `$GET` on object properties; SQL with
`varchar(N)` not `text`; push to IRIS via `iris_doc(mode="put", compile=true)`
or `scripts/enterprise-container.sh compile-all` after editing. `Commit` must
include a `Try/Catch` with `TROLLBACK` on every failure path (the existing
`BulkIngestEdgesSQL` lacks one; do not copy that shape).

## Complexity Tracking

| Violation                                                                                 | Why Needed                                                                                                                                   | Simpler Alternative Rejected Because                                                                                                                                 |
| ----------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Two storage families (raw global for records, persistent classes for revisions and stats) | Records are written 50k at a time and read sequentially; revisions need SQL filtering/paging (FR-024/025) and stats need a SQL view (FR-051) | All-SQL: 50k row inserts per commit through the object layer miss SC-004. All-global: reimplements filter/paging and makes FR-051 a custom query instead of a table. |
| Server-side commit method instead of Python-orchestrated SQL                              | Only an IRIS transaction can make rows + adjacency globals + ledger atomic, and only ObjectScript `TSTART` works in embedded mode (FR-047)   | Python `START TRANSACTION` is a no-op in embedded mode and cannot include Native-API global writes from a second connection.                                         |
| Chunked staging for large payloads                                                        | 50k-op changesets can exceed the ~3.6M-char long-string limit                                                                                | Lowering the default limit below what genesis-sized adoption needs would force callers to split logical updates, violating FR-005.                                   |

## Risks and mitigations

- **Hardcoded credentials in `_iris_obj` native connection** (`engine.py:923-959`):
  pre-existing; the ledger inherits it and records `conn_user` (FR-022a).
  Out of scope to fix; documented.
- **5-second strict-mode cache**: a toggle in another process takes up to 5 s
  to apply. Acceptable for an operator setting; documented in contract.
- **Adjacency `deg`/`degp` counters are already inflated by temporal inserts**
  (spec A9/A10). The ledger maintains them via the existing methods and does
  not attempt repair; verification compares canonical tables, not counters.
- **Lock hold time on very large changesets**: writers queue behind a 50k-op
  commit. Lock timeout 30 s produces a retryable `LedgerLockTimeoutError`;
  genesis on large graphs should run in a quiet window (documented).
- **Snapshot restore order**: ledger globals restored after SQL tables so the
  tuple index matches rows; a verify run is recommended post-restore
  (quickstart).

- **Pre-existing failures on a recreated container (2026-09-05)**: `scripts/enterprise-container.sh up`
  recreated `ivg-iris-enterprise` from the image; with all spec-213 changes stashed, these
  still fail: `test_cypher_e2e_new_features.py::TestAdjacencyIndexBuilt`,
  `test_cypher_var_length.py::TestVarLengthE2E`, `test_sql_table_bridge.py` (4),
  `test_ivf_index.py` (2), `test_edgeprop_ndjson.py` (1). They depend on container state
  (Arno/NKG build, SQL bridge mappings, clean isolation) and are not ledger regressions.
  Also found: the image's pre-seeded USER database contained phantom rows invisible to
  index-based reads (`%NOINDEX` residue); `Graph.KG.Ledger.RebuildEdgeIndices` clears
  them and `ledger_reset` calls it. `BUILD INDEX FOR TABLE rdf_edges` must never be used
  while `Graph.KG.Edge` is compiled: its functional index `PurgeIndex` kills `^KG`/`^NKG`.
- **`%SYSTEM.OBJ.Exists` is not callable via the Native API on this build**: the guard and
  the spec-212 Arno probe now use `%Dictionary.CompiledClass.%ExistsId`. The spec-212
  probe had been silently failing closed (Arno reported unavailable over TCP), which is why
  `tests/unit/test_bfs_arno.py` had been skipping since v2.15.0. Restoring detection exposed
  that the BFS callout resolves its `.so` from a process-private global with a hardcoded
  default (`NKGAccelTraversal.cls`), unreachable from TCP job processes; fixed to fall back
  to `^ArnoAccel("lib_path")`, and `_detect_arno` now smoke-tests the callout and disables
  Arno when it cannot load. On this container the `.so` is still not loadable from TCP job
  processes, so the Arno E2E tests skip (as before v2.15.0 they did not, per spec 210).

- **Driver segfault in `tests/integration/test_cypher_multi_type.py`**: the IRIS Python
  driver dies with `Fatal Python error: Segmentation fault` on that test's query shape,
  killing the whole pytest process (and any coverage data). Reproduced with every spec-213
  change stashed; matches the known driver defect recorded in project memory. The release
  regression run excludes that file; nothing else is excluded.

## Performance results (2026-09-05, `ivg-iris-enterprise`, M-series host)

| Criterion | Target | Measured |
| --- | --- | --- |
| SC-004 commit 100 ops p95 | ≤ 500 ms | 28.5 ms (median 21.1 ms) |
| SC-004 commit 5,000 ops p95 | ≤ 10 s | 1.16 s |
| SC-004 overhead vs raw transactional write (median) | ≤ 2× | 0.46× (ledger faster: one round trip) |
| SC-005 head read p95 | ≤ 10 ms | 0.26 ms |
| SC-006 reconstruct 10k/50k @ head (1,000 revisions) | ≤ 30 s | 2.31 s (mid 1.37 s, genesis 0.015 s) |
| SC-007 adjacent diff p95 / full-range diff | ≤ 100 ms / ≤ 10 s | 4.3 ms / 2.16 s |
| SC-008 verify 10k/50k | ≤ 60 s | 10.6 s |
| SC-011 genesis on pre-seeded 10k/50k (80,000 records) | ≤ 60 s | 1.07 s |
| SC-002 soak 8 writers × 50 commits × 10 reps | zero failures | 4,000 commits, contiguous history, 62 s |
| SC-009 existing unit suite with ledger never enabled | within 5% of 102 s | 68 s |

Raw results: `tests/benchmarks/results/ledger_20260905_*.json`.

## Phase 2 handoff

`/speckit.tasks` should generate phases in this order, each gated by its
integration tests: Setup (schema approval recorded, ObjectScript skeletons,
snapshot export list) → Foundational (Ledger.cls Commit skeleton with
TSTART/LOCK/TROLLBACK, changeset canonicalization, errors) → US1 → US2 → US3 →
US4 → US5 → US6 → US7 → US8 → US9 → US10 → US11 → Observability (SC-013) →
Performance (SC-004..SC-011) → Docs (README section, ADMIN_GUIDE snapshot list,
CHANGELOG v2.16.0) → Release checklist.
