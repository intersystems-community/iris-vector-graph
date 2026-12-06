<!-- markdownlint-disable MD013 -->

# Research: Immutable Graph Revision Ledger

**Phase 0 output for** `/speckit.plan` on branch `213-graph-revision-ledger` (2026-09-05).
R1 was seeded during `/speckit.clarify`; R2 onward resolve the technical
unknowns in plan.md. Every file:line reference was verified against `main` at
`457b08f` during the spec inspection or during planning.

## R1 — Prior art in `../ipm`: baseline hashing and Hash-of-Hashes (HofH)

**Source** (read-only, sibling repo `../ipm`):

- `.specify/memory/constitution.md:64-70` — HofH principle: hashes operate on the
  shipped artifact, never on recompilation output; "recompile and compare" is
  prohibited as a correctness mechanism; `baseline_hash` is SHA-256 of exported
  class source with lines joined by `\n`.
- `spec/rust-ipm/us-method-hashes.md` — per-method SHA-256 hashes stored in a
  sorted map (`BTreeMap`) inside the lockfile; deterministic ordering is the
  basis for method-level diff and later merge triage.
- `spec/ipm-rs/spec.md:265` — signed HofH bundles deferred to P3/US8;
  `ipm pack --sign` already emits cosign/SLSA-compatible bundles.
- `ipm diff` compares a locked baseline against live state and exits non-zero on
  drift.

**Relevance to spec 213**:

| ipm concept                              | Spec 213 counterpart                                                                         |
| ---------------------------------------- | -------------------------------------------------------------------------------------------- |
| Baseline lock vs live drift (`ipm diff`) | Replay verification (US9, FR-038): recorded history vs materialized view                     |
| "Never recompile-and-compare"            | FR-045: derived indexes are never canonical history                                          |
| Sorted-map determinism for method hashes | FR-027 total order over (entity kind, identity, attribute) for deterministic diff            |
| Per-artifact SHA-256 baseline hash       | Extension point: per-revision content hash over ordered mutation records                     |
| HofH over a bundle                       | Extension point: chained revision hash (hash of mutation-record hash + parent revision hash) |
| Signed bundles (cosign/SLSA)             | Extension point: signed revision heads for tamper evidence                                   |

**Decision**: no hashing requirement in this slice; revision identifiers stay
opaque (FR-004). See R14 for the canonical serialization decision that keeps
the hash chain retrofittable.

## R2 — Where ledger state lives

**Decision**: A dedicated global `^IVG.Ledger` for high-volume and
transaction-critical state (head, mutation records, statement identity map,
tuple index, idempotency bindings, secondary indexes), plus two small
persistent classes projected to SQL: `Graph.KG.LedgerRevision`
(`Graph_KG.ledger_revisions`, one row per revision) and `Graph.KG.LedgerStats`
(`Graph_KG.ledger_stats`, one row per ledger).

**Rationale**:

- Anything under `^KG` is exposed to `BuildKG`'s kill list
  (`iris_src/src/Graph/KG/TraversalBuild.cls:10`), the undeployed
  `GraphIndex.PurgeIndex` (`GraphIndex.cls:186-191`, `Kill ^KG`), and the
  temporal purges. Spec 206 requires any new `^KG` subscript to be registered
  in the kill-list guard. A separate global sidesteps all of that (FR-043).
- IRIS transactions cover global sets and persistent-class rows alike, so one
  `TSTART`/`TCOMMIT` makes canonical SQL rows, adjacency globals, ledger
  globals, and the revision row atomic together (FR-005 to FR-007).
- History enumeration with actor, actor-type, and time-range filters and paging
  (FR-024, FR-025) is a natural SQL query over one row per revision; doing it
  with hand-rolled `$Order` secondary indexes is more code for less capability.
- Mutation records are written in bulk (up to 50,000 per commit, unbounded for
  genesis) and read sequentially; `$ListBuild` values in a global keyed by
  `(seq, ordinal)` are far cheaper than 50,000 `%Save` calls and need no index.
- `Graph_KG.ledger_stats` satisfies FR-051 (queryable statistics view) with the
  same mechanism as any other table and is updated inside the commit
  transaction.

**Alternatives considered**:

- Everything in SQL tables (revisions, records, statements, idempotency).
  Rejected: 50,000-row inserts per commit through the object layer or dynamic
  SQL are an order of magnitude slower than global sets, and four new tables is
  a larger schema-approval footprint than two tables plus one global.
- Everything in globals with class queries for history. Rejected: reinvents
  filtering and paging that SQL already provides; harder for operators to
  inspect.
- A `^KG("ledger", …)` subscript. Rejected for the kill-list exposure above.

**Schema-change approval required** (constitution, Additional Constraints):
two new tables and one new global. This is a blocking gate; see plan.md.

## R3 — Where the commit executes

**Decision**: The entire commit executes server-side in one ObjectScript
class method, `Graph.KG.Ledger.Commit(token, metaJson)`, which owns
`TSTART`/`TCOMMIT`/`TROLLBACK`, the head lock, validation, application of every
operation through embedded or dynamic SQL, adjacency maintenance via the
existing `EdgeScan.WriteAdjacency`/`DeleteAdjacency`, record writing, and
statistics. Python is a thin client that serializes the changeset, invokes the
method, and maps the JSON result to a `CommitResult` or an exception.

**Rationale**:

- The Python driver cannot make a SQL transaction and a Native-API global write
  atomic: `create_edge` commits the row and then calls `WriteAdjacency` on a
  separate connection (`iris_vector_graph/_engine/nodes_edges.py:733-755`). A
  single server-side transaction removes the seam (FR-005, FR-007).
- In embedded-Python mode `START TRANSACTION`/`COMMIT`/`ROLLBACK` are no-ops
  (`iris_vector_graph/embedded.py:192-201, 317-327`). ObjectScript `TSTART` is
  real in both modes, so FR-047 is satisfied by construction rather than by two
  code paths.
- One round trip per commit regardless of operation count meets SC-004.
- The pattern already exists: `EdgeScan.BulkIngestEdgesSQL` does
  `TSTART … &sql(INSERT …) … WriteAdjacency … TCOMMIT`
  (`iris_src/src/Graph/KG/EdgeScan.cls:131-150`).

**Fail-closed rule (FR-047)**: `Commit` refuses at entry if `$TLEVEL > 0`
(a caller already inside a transaction, possible in embedded mode), because a
nested `TSTART` would defer durability to the outer transaction and break the
"revision exists iff mutations are visible" invariant. The refusal happens
before any operation is applied.

**Alternatives considered**:

- Python-orchestrated transaction over `execute_transaction` plus adjacency
  calls. Rejected: two connections, no atomicity, no embedded-mode transaction.
- Python builds the full SQL statement list and sends it to a server method
  that wraps it in `TSTART`. Rejected: prior-value capture and per-operation
  error indices (FR-008, FR-014) require the server to understand operations,
  not opaque SQL.

## R4 — Identifiers and sequencing

**Decision**:

- Revision identifier: 32 lowercase hex characters from
  `$SYSTEM.Util.CreateGUID()` with hyphens removed. Opaque, globally unique,
  never reused.
- Sequence position: `head + 1`, read and written under the head lock inside
  the transaction. Rolled back on failure, so gap-free (FR-004).
- Statement identity: `^IVG.Ledger("stmtNext")` incremented with ordinary
  `Set` inside the transaction under the same lock (not `$Increment`, which is
  not rolled back). Serialized as decimal string. Never reused because the
  counter is monotonic and rolled back only to a value that was never
  committed (FR-030).
- Commit timestamp: `$ZTIMESTAMP` converted to UTC epoch milliseconds
  (`$ZDATETIME($ZTIMESTAMP,-2)` seconds plus fractional part), per
  clarification Q14.

**Rationale**: GUIDs keep identifiers meaningful if spec 214 or a later branch
spec introduces a second head over the same revision graph. Contiguous
sequence and statement counters are only possible because R5 serializes all
commits under one lock.

**Alternatives considered**: sequence number as the revision identifier
(rejected: not opaque, collides under future branching); `$Increment` for
statement ids (rejected: gaps on failed commits are harmless but make the
"contiguous within a revision" detach ordering in FR-011 harder to test).

## R5 — Concurrency control

**Decision**: `LOCK +^IVG.Ledger("head"):30` acquired immediately after
`TSTART`. Because the lock is taken inside a transaction, IRIS defers its
release to `TCOMMIT` or `TROLLBACK`, so the critical section spans validation,
application, and durability. `expected_head` and idempotency checks run after
the lock is held, which makes FR-015 and FR-021 race-free across processes and
connections (FR-017). Lock timeout produces a distinct retryable error.

**Rationale**: The only existing durable sequencing primitive is
`$Increment(^EmbedQueue("$seq"))` (`EmbedQueue.cls:66`); the adjacency version
counter is reset on rebuild (`TraversalBuild.cls:101`). A single server-side
lock is the simplest mechanism that satisfies "deterministic and total" across
processes, and the engine's declared single-thread assumption (spec 205 A3)
means no Python-side coordination can be relied on.

**Alternatives considered**: optimistic compare-and-set on the head without a
lock (rejected: cannot make the multi-statement apply phase atomic against a
concurrent committer); per-entity locks (rejected: deadlock surface, no
benefit for a single-head ledger).

## R6 — Payload transport between Python and the server method

**Decision**: Python serializes the changeset to canonical JSON (R14). If the
payload is at most 1,000,000 characters it is passed directly as the method
argument. Larger payloads are staged in chunks via
`Graph.KG.Ledger.StageChunk(token, index, chunk)` into a process-private
global `^||IVG.LedgerStage(token, index)`, then `Commit(token, metaJson)`
concatenates them. Results larger than the same threshold are returned through
the existing `StoreLargeOut`/`ReadLargeOutChunk` mechanism
(`NKGAccelAdjacency.cls:285-300`).

**Rationale**: IRIS long strings are capped near 3.6 million characters; a
50,000-operation changeset can exceed that. The existing chunked-output
pattern already relies on consecutive Native-API calls landing on the same
server process (`engine.py:911-919`), so process-private staging is consistent
with current practice.

**Risk noted**: the production `_iris_obj` opens a dedicated native connection
with hardcoded `_SYSTEM`/`SYS` credentials (`engine.py:923-959`). Pre-existing
and out of scope, but the ledger inherits it; FR-022a records the connection
user, which will reflect this.

## R7 — Operation application and prior-value capture

**Decision**: `Graph.KG.LedgerApply` implements one method per operation kind.
Each method: (1) resolves references (node exists, tuple resolves to a live
statement, statement identity is live) and raises a typed error carrying the
operation index on failure (FR-008); (2) reads the prior value; (3) applies
the SQL change with dynamic SQL against the existing tables; (4) maintains
adjacency via `EdgeScan.WriteAdjacency`/`DeleteAdjacency`; (5) appends the
mutation record with prior and new values (FR-014). Reserved property names
are rejected at step 1 (FR-014b). Detach-mode node delete enumerates incident
live statements ordered by statement identity ascending and applies a
`delete_relationship` per statement before the node delete (FR-011).
Cascades that exist today (reifications, embeddings) are applied in step 3
(FR-012).

**Rationale**: Mirrors the semantics already pinned by tests for Cypher
`MERGE`/`SET`/`DELETE` while producing structured records rather than SQL
strings. Dynamic SQL is required because the tables are DDL-created and the
schema prefix is configurable (`engine.py:164-182`).

**Alternatives considered**: reusing the Cypher translator's DML output
(rejected: no prior values, no operation indices, and it would put the
translator in the change set, triggering Principle VII).

## R8 — Genesis and adoption

**Decision**: `Graph.KG.LedgerGenesis.Capture(kind)` scans `nodes`,
`rdf_labels`, `rdf_props` (excluding reserved names), and `rdf_edges` in a
deterministic order (node identifier ascending; tuple ascending) and emits
mutation records with `prior = null`, assigning a statement identity to every
relationship (FR-002, FR-030). It runs inside the same `Commit` transaction
with `kind = "genesis"` or `"adoption"` and is exempt from the operation limit
(FR-013). Adoption records are computed as the difference between the
verification's replayed head and the canonical tables (FR-039, FR-001b).

**Rationale**: Reusing `Commit` means genesis and adoption obey the same lock,
sequence, and durability rules as caller changesets. Deterministic scan order
makes SC-011 reproducible.

## R9 — Reconstruction, diff, and verification algorithms

**Decision**: Client-side fold in Python over mutation records streamed from
the server.

- Records are read through a class query exposed as a SQL procedure,
  `Graph_KG.ledger_records(seq_from, seq_to, ordinal_from, page_size)`, so the
  same DB-API cursor works in both execution modes and no single response
  approaches the long-string limit.
- **Reconstruction at R**: fold records for sequences `1..seq(R)` into a
  `GraphState` (nodes → labels, properties; statements → tuple, graph,
  qualifiers). Enforce the entity bound (FR-036) by counting live entities
  during the fold; when `stream=True`, yield entities after the fold instead
  of building one result. Default bound 250,000 entities (Q15).
- **Diff(R1, R2)**: fold only records in `seq(R1)+1 .. seq(R2)` into a
  `DeltaState` that tracks per-entity lifecycle (created, deleted, re-created)
  and per-attribute before/after values; emit entries sorted by
  (entity kind, entity identity, attribute). Lifecycle-aware per FR-029 and
  FR-029a; inverse by swapping before/after and reversing kind (FR-028).
- **Verify**: reconstruct head, then read canonical tables (excluding reserved
  properties) joining live statements through the tuple index; classify each
  difference as `unrecorded_write` when it is an entity or attribute the ledger
  has no record of, or `ledger_inconsistency` when the ledger's own structures
  disagree with each other (sequence gap, statement map versus records, head
  row versus global head). Read-only unless `adopt=True` (FR-038, FR-039).

**Rationale**: Keeps ObjectScript surface small (Principle V), keeps the
algorithms unit-testable without a container (Principle III), and meets SC-006
to SC-008 for the reference sizes: a 1,000-revision history of a 60,000-entity
graph is on the order of a few hundred thousand records, well within a 30 s
Python fold.

**Alternatives considered**: server-side replay into a temporary global
(rejected for this slice: more ObjectScript, harder to test, only needed once
histories exceed millions of records; the checkpoint extension point covers
that later).

## R10 — Reconstruction export format

**Decision**: NDJSON, one object per line, `{"type":"node", …}` and
`{"type":"rel", …, "stmt_id": …}`, matching the shape of the existing
`export_graph_ndjson`/`import_graph_ndjson` pair (`_engine/snapshot.py:800-893`)
with `stmt_id` and `graph` added. `import_graph_ndjson` learns to accept and
ignore `stmt_id` so the round trip in US8 scenario 6 works on an empty store.

**Rationale**: FR-037 requires "the existing snapshot export format"; extending
it is smaller than a new format and keeps spec 214's future materializer a
consumer of the same file.

## R11 — Strict mode enforcement points

**Decision**: A cached `LedgerGuard` on `IRISGraphStore` reads
`^IVG.Ledger("meta")` (state, strict) through one class method call, caches for
5 seconds, and is refreshed immediately by any in-process ledger admin call.
Every legacy structural write in `nodes_edges.py`, the store's
`write_*/delete_*`, `_engine/schema.py` reification and inference writers,
snapshot import, and the temporal mirror in `_engine/temporal.py:63-83` call
`self._ledger_guard.check_structural_write()` first; in strict mode it raises
`LedgerStrictModeError`. Cypher DML is guarded in
`QueryMixin._execute_parsed` immediately before `execute_transaction`
(`_engine/query.py:324-331`), which touches no SQL generation, so the
Principle VII direction-symmetry gate is not triggered. The temporal mirror is
skipped (not raised) under strict mode per FR-044a. `BulkLoader` and raw SQL
cannot be guarded and are documented as such (FR-041).

**Rationale**: A single choke point for Cypher already exists; legacy Python
paths are enumerated in the spec inspection (A3, A8). The 5-second cache means
a strict-mode toggle in another process takes effect within 5 seconds, which
is acceptable for an operator setting and avoids a round trip on every
legacy write.

## R12 — Observability

**Decision**: Logger `iris_vector_graph.ledger`, one structured record per
commit attempt (FR-049). `LedgerStats` row updated inside the commit
transaction (FR-051) and mirrored into a new `LedgerStatus` dataclass on
`EngineStatus` (FR-050). `GraphLedger.register_metrics_hook(callable)`
invokes the callable after each commit outcome with the counters dict; the
default is no hook (FR-052). A reference hook that formats Prometheus text is
provided in `docs/`, not in the library, to avoid a dependency.

## R13 — Snapshot inclusion

**Decision**: Add `("IVG.Ledger", [[]])`, `("Graph.KG.LedgerRevisionD", [[]])`,
`("Graph.KG.LedgerRevisionI", [[]])`, `("Graph.KG.LedgerStatsD", [[]])` to
`GLOBALS_EXPORT` in `_engine/snapshot.py:398-406`, and remove the dead
`("IVG.CDC", [[]])` entry (nothing writes it; spec inspection A11). Restore
order: ledger globals after SQL tables so statement tuple index resolves.

**Rationale**: FR-043. Persistent-class default storage lives in the `D`/`I`
globals, so exporting them is sufficient and avoids re-inserting rows through
SQL (which would regenerate object ids).

## R14 — Canonical serialization now, hashing later

**Decision**: Define a byte-stable canonical JSON form for a changeset
(operations in order, keys sorted, no insignificant whitespace, UTF-8, numbers
as strings where they are stored as strings) and for a mutation record. The
idempotency fingerprint (FR-019) is SHA-256 over the canonical form of
`{operations, actor, actor_type}`. Mutation records are stored as `$ListBuild`
for compactness, and `Graph.KG.Ledger.CanonicalRecord(seq, ordinal)` renders
the canonical JSON on demand. No hash is stored per revision.

**Rationale**: The fingerprint needs canonicalization anyway; reusing it for
records costs one deterministic serializer and makes the R1 hash chain
retrofittable over existing history without migration. This resolves the open
question raised in R1.

## R15 — Derived-index behaviour inside a commit

**Decision**: Relationship create/delete call `WriteAdjacency`/`DeleteAdjacency`
inside the transaction, which also maintains `^NKG` when the incremental
skeleton exists (`EdgeScan.cls:96-124`). When the skeleton does not exist,
the Python client sets `engine._nkg_dirty = True` after a successful commit
that touched relationships, which is strictly more accurate than today's
Cypher path (which never sets it). `^KG("label")`/`^KG("prop")` mirrors are
left to `BuildKG`, as today. On failure `TROLLBACK` reverts adjacency globals
along with rows, so the staleness signal is untouched (FR-007).

## R16 — Test container and fixtures

**Decision**: All integration tests use `iris_connection` against
`ivg-iris-enterprise` (default in `tests/conftest.py:12` since commit
`80e95e1`; host port 31972 per constitution v1.2.0 and
`scripts/enterprise-container.sh`). Concurrency tests (US3, SC-002) spawn
worker processes that each open their own DB-API connection, because the
engine is single-threaded by declaration. Embedded-mode tests reuse the
existing `test_embedded.py` harness pattern.

## R17 — ObjectScript checklist (recorded from `objectscript-guardrails` and `objectscript-review`, 2026-09-05)

Hard gate applied to every `.cls` in this feature:

- No `Quit value` inside For/While/Try — use `Return value`. Postfix `Quit:key=""` has no spaces.
- `$IsObject` check after every `%OpenId` before touching properties.
- SQL table names: last dot is the schema separator (`Graph_KG.rdf_edges`, not `Graph.KG.rdf_edges`); `<>` not `'=` inside SQL strings; `%INLIST` is SQL-only.
- `SQLCODE = 0` is success; `100` is not found; check explicitly.
- Left-to-right arithmetic: parenthesize everything.
- Empty `$List` is `""`, not `$ListBuild()`.
- `%Status`: `$$$OK`, `$$$ISERR`, `$$$ThrowOnError`; never return `$$$OK` after catching an error; never throw a `%Status` directly.
- Transactions: `If $TLevel > 0 { TROLLBACK }` before any early exit; never `Return` inside an open `TSTART` without rollback.
- Never edit `Storage Default { ... }` by hand; compiler auto-maps.
- No `New` inside method bodies; `%TimeStamp` as `YYYY-MM-DD HH:MM:SS`.
- Intra-class calls use `..Method()`.
