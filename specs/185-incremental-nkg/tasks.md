# Tasks: Incremental Adjacency During Ingest

**Spec**: [spec.md](spec.md) | **Plan**: empirically verified (3-node parity) | **Branch**: `185-incremental-nkg`

Dependency-ordered. `[P]` = parallelizable.

## Phase 1: ObjectScript skeleton init

- [ ] **T001** Add `Graph.KG.Traversal.InitNKGSkeleton()` — `Do
  ##class(Graph.KG.GraphIndex).InitStructuralLabels()` + set
  `^NKG("$meta","nodeCount")=0` (and `version`) so `WriteAdjacency`'s inline
  `^NKG` branch fires on the next edge. Idempotent (no-op if `^NKG` already has
  `$meta`). Compile on ivg-iris.

## Phase 2: Session incremental mode

- [ ] **T002** `bulk_load_session(incremental=True, ...)`: on `__enter__`, when
  `incremental`, call `InitNKGSkeleton()` after disabling indexes. Set a session
  flag `self._incremental_load = True` so the edge path knows `^NKG` is live.
- [ ] **T003** On `__exit__`: when `incremental` and edges were added, SKIP the
  redundant `BuildKG`/`BuildNKG` (they were written inline). Still rebuild SQL
  indexes once, run cheap `Build2HopStats`, set `_nkg_dirty=False`. When NOT
  incremental, keep the current full `sync()`.
- [ ] **T004** Add `engine._sync_kg_incremental_check()` / drift guard (FR-006):
  compare `^NKG` edge count (`$meta.edgeCount` or count of `(-1)` entries) vs
  `SELECT COUNT(*) FROM rdf_edges`; if mismatch beyond tolerance, log a warning
  and fall back to a full rebuild on exit.

## Phase 3: Defer the expensive 2-hop exact accelerator

- [ ] **T005** Remove `Build2HopExactStats` from the synchronous `_sync_nkg`
  path. Add `engine.backfill_2hop_exact()` (wraps `Traversal.Build2HopExactStats`)
  for explicit/background build. Confirm `KHop2CountExact` live fallback still
  returns correct counts when `deg2p_exact` is absent (it does — code-confirmed).

## Phase 4: Wire loader + measure (the honest gate)

- [ ] **T006** `scripts/load_drkg.py`: already uses the session — confirm it
  benefits from `incremental=True` (no code change expected; verify).
- [ ] **T007** MEASURE full DRKG (5.87M) session load with incremental adjacency:
  record ingest rate, session-exit overhead, total. Determines real SC-001.
- [ ] **T008** SCALE PARITY (FR-004 / SC-002): on the full DRKG graph, compare the
  incrementally-built `^NKG` against a from-scratch `BuildNKG` — assert identical
  node count, edge count, per-node degree (sampled), and a sample of `(-1)`
  adjacency entries. This is the gating correctness test.

## Phase 5: Tests + regression

- [ ] **T009** Unit: session `incremental=True` calls `InitNKGSkeleton` on enter
  and SKIPS BuildKG/BuildNKG on exit (mock + assert call pattern);
  `incremental=False` keeps full sync.
- [ ] **T010** e2e: small graph loaded incrementally → BFS + degree + closeness
  correct immediately after session exit, no separate build (US1/US2).
- [ ] **T011** Throughput (FR-008/SC-003): measure ingest rate with vs without
  inline `^NKG`; assert incremental ≥ 65% of baseline.
- [ ] **T012** Regression: existing sync / centrality / community e2e parity tests
  green on incrementally-built graphs (SC-004/005).

## Phase 6: Docs

- [ ] **T013** Update `docs/performance/DRKG_SCALE.md`: new total from T007, the
  per-step breakdown (BuildKG 213s + BuildNKG 187s now eliminated for session
  loads), and the honest Neo4j comparison (write-time adjacency now matched in
  approach — both pay adjacency cost per write, not in a batch phase).
- [ ] **T014** README/USER_GUIDE: note `bulk_load_session(incremental=True)` is
  the default and means no post-load rebuild. Set spec.md Status → Done.

## Dependencies
- T001 → T002 → T003 ; T002 → T004
- T005 independent of T001-T004 `[P]`
- T003,T005 → T006 → T007 → T008
- T002/T003 → T009 ; T007 → T013
- All → T012, T014

## Critical gate
T008 (scale parity) MUST pass before T014 (claiming done). 3-node parity is
proven; 5.87M parity is the real bar.
