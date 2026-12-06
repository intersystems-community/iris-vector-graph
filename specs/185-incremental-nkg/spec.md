# Feature Specification: Incremental Adjacency During Ingest (no post-load `sync()` rebuild)

**Feature Branch**: `185-incremental-nkg`
**Created**: 2026-05-31
**Status**: Done
**Input**: Eliminate the ~9-minute post-load `sync()` cost on large loads by maintaining `^KG` and `^NKG` *incrementally during ingest* (Neo4j's write-time-adjacency model), instead of rebuilding both from scratch after the load.

## Context: measured breakdown (DRKG 5.87M edges, `ivg-iris`)

The smooth-load session (spec 184) brought the *load* to a flat ~11.5K edges/s,
but the post-load `sync()` dominates total time. Measured sub-steps:

| `sync()` sub-step | Time | Notes |
|---|---|---|
| `BuildKG` (rebuild `^KG` adjacency) | **213 s** | **redundant** — `WriteAdjacency` already wrote `^KG("out"/"in"/"deg")` per edge during ingest |
| `BuildNKG` (rebuild `^NKG` integer index) | **187 s** | avoidable — `WriteAdjacency` has an inline `^NKG` branch that only fires if `^NKG("$meta")` already exists |
| `Build2HopStats` | **2.9 s** | cheap, keep |
| `Build2HopExactStats` | **>120 s** | optional accelerator with a lazy live-compute fallback (`KHop2CountExact` returns to `KHop2Count` when absent) |

**Total `sync()` ≈ 550 s of an 18.6-min load.** Neo4j has *no equivalent* —
its native store *is* the adjacency (index-free adjacency: each node record
points to its relationship chain), so there is no post-load build phase.

### Root cause (verified in code)

`Graph.KG.EdgeScan.WriteAdjacency` (called per edge by `BulkIngestEdgesSQL`)
already maintains BOTH globals inline:
- `^KG("out"/"in"/"deg"/"degp")` — written unconditionally per edge
- `^NKG(-1/-2/-3, ...)` + `$meta.version` + structural HLL — written **only
  `If $Data(^NKG("$meta","nodeCount"))`**, i.e. only when `^NKG` is already
  initialized.

On a fresh load `^NKG` does not exist, so the inline `^NKG` branch is skipped and
we pay the full `BuildNKG` rebuild afterward. And `sync()` calls `BuildKG`
unconditionally even though `^KG` was just written inline.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Large load is query-ready with near-zero post-load cost (Priority: P1)

A data engineer loads DRKG via `bulk_load_session()`; when the session exits the
graph is immediately query-ready (BFS, centrality, community) with no multi-minute
rebuild phase, because `^KG` and `^NKG` were maintained during ingest.

**Why P1**: this is the gap vs Neo4j and the headline.

**Independent Test**: load 1M edges via the session with incremental adjacency
enabled; assert (a) `^KG` and `^NKG` are populated and correct (same node/edge
counts as a from-scratch BuildKG/BuildNKG), and (b) the session-exit `sync()` time
is < 10% of the ingest time (vs ~100% today).

**Acceptance Scenarios**:
1. **Given** a session load with incremental adjacency, **When** the session
   exits, **Then** `^KG` and `^NKG` match what a full `BuildKG`+`BuildNKG` would
   produce (verified by comparing edge/degree counts and a sample of adjacency).
2. **Given** the loaded graph, **When** BFS / degree / closeness run immediately
   after session exit, **Then** they return correct results with no separate
   build step.

---

### User Story 2 — Correctness parity with batch rebuild (Priority: P1)

The incrementally-built `^NKG` is byte-for-byte equivalent (same node interning,
same `(-1/-2/-3)` entries, same `$meta`) to a batch `BuildNKG`, so all downstream
algorithms produce identical results.

**Why P1**: an incremental index that drifts from the batch index is worse than
the slow rebuild. Parity is non-negotiable.

**Acceptance Scenarios**:
1. **Given** the same edge set loaded two ways (incremental vs load-then-BuildNKG),
   **When** `^NKG` is compared, **Then** node count, edge count, per-node degree,
   and a sampled set of `(-1, sIdx, negP, oIdx)` entries are identical.
2. **Given** a graph built incrementally, **When** centrality/community algorithms
   run, **Then** results match the batch-built baseline (existing e2e parity tests
   stay green).

---

### User Story 3 — Stale-rebuild still available + correct default (Priority: P2)

`engine.sync()` remains available as an explicit full rebuild (for graphs loaded
by other paths, or to repair drift), but the session no longer pays it when
adjacency was maintained inline.

**Acceptance Scenarios**:
1. **Given** a session that maintained adjacency inline, **When** it exits,
   **Then** it does NOT call the redundant `BuildKG`/`BuildNKG`; it only refreshes
   cheap stats (`Build2HopStats`) and marks `_nkg_dirty = False`.
2. **Given** a graph loaded by a non-incremental path (`create_edge` loop, old
   `bulk_create_edges`), **When** `engine.sync()` is called, **Then** the full
   `BuildKG`+`BuildNKG` still runs (no behavior change for that path).

---

### Edge Cases

- **`^NKG` skeleton init**: must create `^NKG("$meta","nodeCount")` (and node/label
  interning maps) before the first `WriteAdjacency` so the inline branch fires.
  If interning starts empty, `InternNode`/`InternLabel` must assign ids on the fly
  (they already do).
- **Duplicate edges**: inline `^NKG` write must be idempotent (`If '$Data(...)`
  guard) so re-ingested duplicates don't double-count degree.
- **`^NKG` already populated (incremental top-up)**: adding edges to an existing
  graph must update `^NKG` inline without a full rebuild (this already works when
  `^NKG` exists — spec generalizes it to the fresh-load case).
- **2-hop exact stats**: deferred — built lazily on first `KHop2CountExact` miss,
  or by an explicit `engine.backfill_deg2p_exact()` / background job. Never blocks
  the load.
- **Drift detection**: `^NKG("$meta","version")` increments per write; a cheap
  consistency check (edge count in `^NKG` vs `rdf_edges`) can flag drift and
  trigger a full rebuild if needed.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: `bulk_load_session()` MUST initialize the `^NKG` skeleton
  (`$meta`, interning maps) before ingest so `WriteAdjacency`'s inline `^NKG`
  maintenance fires for every edge during the load.
- **FR-002**: After an incremental session load, the session exit MUST NOT call
  the redundant `BuildKG` (the `^KG` adjacency was written inline) nor `BuildNKG`
  (the `^NKG` index was written inline). It MAY run cheap `Build2HopStats` (2.9s)
  and MUST mark `_nkg_dirty = False`.
- **FR-003**: `Build2HopExactStats` (the >120s optional accelerator) MUST be
  deferred out of the load path — built lazily on first miss or via an explicit
  backfill, never blocking ingest. `KHop2CountExact`'s existing live fallback
  covers the gap.
- **FR-004**: The incrementally-maintained `^NKG` MUST be equivalent to a batch
  `BuildNKG` for the same edge set: identical node/edge counts, per-node degree,
  and adjacency entries (US2 parity).
- **FR-005**: `engine.sync()` MUST remain a correct explicit full rebuild for
  graphs NOT loaded incrementally (no behavior change for `create_edge` /
  `bulk_create_edges` paths).
- **FR-006**: A drift/consistency check MUST be available
  (`^NKG` edge count vs `rdf_edges` count) so a caller can verify the incremental
  index matches the SQL truth and trigger a rebuild if not.
- **FR-007**: Incremental `^NKG` writes MUST be idempotent (duplicate edges do
  not inflate degree) — preserve the existing `If '$Data(^NKG(-1,...))` guard.
- **FR-008**: Per-edge inline `^NKG` maintenance MUST NOT meaningfully degrade
  ingest throughput (target: ingest stays within ~1.5× of the no-`^NKG` rate —
  the inline write is a few global sets + 2 interning lookups per edge).

### Key Entities

- **`WriteAdjacency`** (existing) — already maintains `^KG` + inline `^NKG`;
  spec ensures its `^NKG` branch is active during fresh loads.
- **`^NKG` skeleton init** — new small step (create `$meta`, seed interning) run
  before a session load.
- **`bulk_load_session`** — gains an `incremental=True` default that pre-inits
  `^NKG` and skips the redundant rebuild on exit.
- **`Build2HopExactStats`** — moved out of the synchronous sync path.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Full DRKG (97K nodes / 5.87M edges) session load is query-ready
  (BFS + centrality correct) with session-exit overhead **< 60 s** (vs ~550 s
  today) — i.e. total load approaches the ~8.5-min ingest, not 18.6 min.
- **SC-002**: `^NKG` built incrementally is identical to batch `BuildNKG`
  (US2 parity test passes: counts + degree + sampled adjacency).
- **SC-003**: Ingest throughput with inline `^NKG` stays ≥ 65% of the
  no-`^NKG`-maintenance rate (FR-008).
- **SC-004**: `engine.sync()` full-rebuild path unchanged for non-incremental
  loads (existing sync tests green).
- **SC-005**: All existing centrality/community e2e parity tests green on an
  incrementally-built graph (no result drift).
- **SC-006**: `docs/performance/DRKG_SCALE.md` updated with the new total and an
  honest Neo4j comparison (write-time adjacency now matched in approach).

## Out of scope (deferred)

- `BuildKG`/`BuildNKG` raw-speed optimization for the non-incremental rebuild
  path (still 200s each; only matters when a full rebuild is genuinely needed).
- arno-accelerated `BuildNKGRust` (separate path; this spec is the no-arno story).
- `EigenvectorGlobal` `<MAXSTRING>` (finding 5) and triangle/community CPU on
  dense hubs (finding 6) — separate.

## Clarifications

### Session 2026-05-31 (auto-accepted)

- **Q: Does pre-initializing the `^NKG` skeleton + relying on `WriteAdjacency`
  inline writes actually produce a correct `^NKG`?** → A: **VERIFIED empirically.**
  On a 3-node graph: pre-init `^NKG("$meta","nodeCount")=0` + `InitStructuralLabels`,
  then `bulk_ingest_edges(auto_sync=False)` → `^NKG` had 3 `$NI` nodes / 2
  `(-1)` sources, **identical** to a from-scratch `BuildKG`+`BuildNKG` (3/2). The
  inline branch in `WriteAdjacency` does the work; no batch `BuildNKG` needed.

- **Q: Is BuildKG (213s) also redundant after a WriteAdjacency load?** → A: Yes —
  `WriteAdjacency` writes `^KG("out"/"in"/"deg"/"degp")` per edge unconditionally,
  so `^KG` is already populated post-load. The session can skip the `BuildKG`
  rebuild too (FR-002). A drift check (FR-006) guards correctness.

- **Q: What initializes the `^NKG` skeleton — Python or ObjectScript?** → A: a
  small ObjectScript helper (`Graph.KG.Traversal.InitNKGSkeleton` or reuse
  `InitStructuralLabels` + set `^NKG("$meta","nodeCount")=0`), called once by
  `bulk_load_session.__enter__` when `incremental=True`. Interning maps fill on
  the fly via `InternNode`/`InternLabel` during `WriteAdjacency`.

- **Q: Default on or off?** → A: `bulk_load_session(incremental=True)` default ON.
  An explicit `incremental=False` reverts to the load-then-full-sync behavior for
  safety/debugging.

- **Q: How is the 2-hop exact accelerator handled?** → A: deferred (FR-003).
  `KHop2CountExact` already falls back to live `KHop2Count` when `deg2p_exact` is
  absent. Provide `engine.backfill_2hop_exact()` for explicit/background build.

- **Q: Throughput impact of inline `^NKG` per edge?** → A: per edge it adds 2
  interning lookups + ~4 global sets + an HLL update. Acceptable (FR-008, target
  ≥65% of no-`^NKG` rate). Measured in tasks.

- **Q: What about graphs already loaded the old way?** → A: untouched.
  `engine.sync()` full rebuild stays correct for them (FR-005). Incremental is a
  property of the session load, not a global mode.
