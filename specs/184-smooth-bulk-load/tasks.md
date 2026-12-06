# Tasks: Smooth Multi-Million-Edge Bulk Loading

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Branch**: `184-smooth-bulk-load`

Dependency-ordered. `[P]` = parallelizable.

## Phase 1: Resilience primitives

- [ ] **T001** Add `_is_conn_drop(exc) -> bool` helper to engine.py — matches
  `COMMUNICATION LINK`, `EPIPE`, `Broken pipe`, `BrokenPipeError`,
  `OperationalError`. Unit-test the matcher with sample exception strings.
- [ ] **T002** Add `IRISGraphEngine._with_reconnect(fn, *a, max_retries=3, **kw)`
  — calls `fn`; on `_is_conn_drop` reconnects via `_reconnect_if_stale()` and
  retries with backoff (0.5/1/2s); re-raises on non-drop or exhausted retries.

## Phase 2: Bulk-load session

- [ ] **T003** Add `_BulkLoadSession` class: `__init__(engine, max_retries)`,
  `add_edges(batch)` → `engine._with_reconnect(engine.bulk_ingest_edges, batch,
  auto_sync=False)`, `add_nodes(batch)` → wrapped `bulk_create_nodes`, accumulates
  `.stats` (nodes, edges, load_seconds, retries).
- [ ] **T004** Add `@contextmanager engine.bulk_load_session(max_retries=3,
  rebuild_indexes=True)`: disable indexes once on entry; yield `_BulkLoadSession`;
  on exit rebuild indexes once + commit + `self.sync()` once; record
  `index_rebuild_seconds` + `sync_seconds` into stats. Handle exceptions so the
  finally-block rebuild still runs (don't leave indexes disabled).

## Phase 3: Reconnect in existing bulk methods (non-session callers)

- [ ] **T005** Wrap the commit/executemany in `bulk_create_edges` and
  `bulk_ingest_edges` with `_with_reconnect` (or detect+reconnect+retry inline) so
  even direct callers survive a transient EPIPE. Preserve existing return values.
- [ ] **T006** `bulk_create_edges`: one-time `logger.info` guidance toward
  `bulk_load_session` when `len(edges) > 250_000` and `disable_indexes` default.
  Non-breaking (FR-008).

## Phase 4: Reference loader

- [ ] **T007** Rewrite `scripts/load_drkg.py` edge phase to use
  `with engine.bulk_load_session() as s:` + `s.add_edges(chunk)`; print
  `s.stats` at the end. Keep the node phase (nodes-before-edges ordering).

## Phase 5: Measure + verify (the honest gate)

- [ ] **T008** Unit tests (mockable, no container): session disables-once /
  rebuilds-once (assert `disable_indexes`/`rebuild_indexes` called exactly once
  across N add_edges); `_with_reconnect` retries on simulated `_is_conn_drop`
  exception then succeeds; stats dict shape.
- [ ] **T009** e2e throughput-decay guard (SC-002): load 1M edges in 100K
  increments via the session on `ivg-iris`, record per-increment wall time,
  assert `last_rate/first_rate ≥ 0.5`.
- [ ] **T010** e2e connection-drop recovery (SC-003): force-close the connection
  mid-load (or simulate via a wrapped cursor that raises EPIPE once), assert the
  session reconnects and final edge count is correct.
- [ ] **T011** MEASURE real DRKG load (SC-001): clean `ivg-iris`, run the new
  `load_drkg.py`, record ingest rate + total wall time (load + BuildKG +
  BuildNKG). **This determines the real SC-001 number** — do not pre-commit 8 min.
- [ ] **T012** Regression: existing `bulk_create_edges`/`bulk_ingest_edges`
  unit + e2e tests stay green; small-batch behavior unchanged (SC-005).

## Phase 6: Docs

- [ ] **T013** README + USER_GUIDE: add the recommended bulk-load-session example
  (multi-million-edge) with the measured throughput (FR-009).
- [ ] **T014** Update `docs/performance/DRKG_SCALE.md` with the new smooth-load
  wall time from T011, replacing the ~40-min degrading number (SC-006). Mark
  findings 1 & 2 as RESOLVED.
- [ ] **T015** Set spec.md Status → Done; note residual deferred findings (5, 6).

## Dependencies
- T001 → T002 → T003 → T004
- T002 → T005 (shared helper)
- T004 → T007 → T011
- T004 → T008 ; T007 → T009, T010
- T011 → T013, T014
- All → T015

## Parallelizable
- `[P]` T006 (guidance log) independent of T003-T005
- `[P]` T008 (unit) vs T009/T010 (e2e) once T004/T007 land
- `[P]` T013, T014 docs once T011 measured
