# Tasks: IVG Temporal Engine Gaps (Spec 205)

**Input**: Design documents from `specs/205-temporal-engine-gaps/`
**Branch**: `205-temporal-engine-gaps`
**Total tasks**: 57 | **E2E phase gate per user story**

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies on incomplete tasks)
- **[Story]**: Which user story (US1–US7 maps to A1–A7)

---

## Phase 1: Setup

**Purpose**: New test files, PurgeResult namedtuple, engine attribute

- [ ] T001 Create `tests/unit/test_temporal_engine_gaps.py` with module
  docstring, imports, `_make_engine()` helper (mirrors
  `test_temporal_index_gaps.py` pattern)
- [ ] T002 Create `tests/integration/test_temporal_engine_gaps_e2e.py`
  with module docstring, `SKIP_IRIS_TESTS` guard, `engine` fixture,
  `_purge()` helper
- [ ] T003 Add `PurgeResult(deleted, skipped)` namedtuple with `__int__`
  to `iris_vector_graph/_engine/temporal.py`
- [ ] T004 Add `_in_bulk_load: bool = False` class attribute to
  `IRISGraphEngine` in `iris_vector_graph/engine.py`

**Checkpoint**: Test skeletons importable; `PurgeResult` and `_in_bulk_load`
available

---

## Phase 2: Foundational

**Purpose**: IRIS container verification; no hardcoded ports

- [ ] T005 Confirm `tests/integration/test_temporal_engine_gaps_e2e.py`
  uses `SKIP_IRIS_TESTS = os.environ.get("SKIP_IRIS_TESTS","false")`
  (not hardcoded)
- [ ] T006 Confirm `engine` fixture uses `iris_connection` (from conftest,
  resolves `IVG_PORT` env var) — no hardcoded port
- [ ] T007 [P] Verify `ivg-iris-enterprise` container running:
  `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972`
  `scripts/enterprise-container.sh tcp-deploy`

**Checkpoint**: Container up; test infra verified

---

## Phase 3: User Story 1 — Bounded-window raw purge (P1)

**Goal**: `PurgeRawBefore(tsEnd, tsStart=0)` with two-value return;
mixed-unit graphs can purge ms-range edges without touching sec-range edges.

**Independent test**: Insert ms-range + sec-range edges; call
`PurgeRawBefore(tsEnd=2e12, tsStart=1e11)`; verify ms deleted, sec survives,
`result.deleted + result.skipped` matches total edge count.

### Unit tests (write first — must FAIL before implementation)

- [ ] T008 [US1] Unit: `TestPurgeRawBeforeV2.test_tsstart_default_zero_behavior`
  — store mock returns `"2:0"`; assert `result.deleted==2, result.skipped==0`
  in `tests/unit/test_temporal_engine_gaps.py`
- [ ] T009 [US1] Unit: `TestPurgeRawBeforeV2.test_tsstart_skips_edges_below_floor`
  — store mock returns `"1:1"`; assert `result.deleted==1, result.skipped==1`
- [ ] T010 [US1] Unit: `TestPurgeRawBeforeV2.test_purge_result_int_compat`
  — `int(PurgeResult(3, 2)) == 3`
- [ ] T011 [US1] Unit: `TestPurgeRawBeforeV2.test_store_calls_classmethod_with_two_args`
  — `IRISGraphStore.purge_raw_before(tsEnd=250, tsStart=100)` calls
  `_call_classmethod("Graph.KG.TemporalIndex","PurgeRawBefore","250","100")`
- [ ] T012 [US1] Unit: `TestPurgeRawBeforeV2.test_negative_tsstart_clamped_to_zero`
  — `purge_raw_before(ts_end=500, ts_start=-1)` passes `"0"` to classmethod

### Implementation

- [ ] T013 [US1] ObjectScript: Update `PurgeRawBefore` in
  `iris_src/src/Graph/KG/TemporalIndex.cls` — add
  `tsStart As %Integer = 0` param; add `tsStart < 0` guard; loop condition
  `ts >= tsStart && ts < tsEnd`; count skipped edges; return
  `"{deleted}:{skipped}"`
- [ ] T014 [US1] ObjectScript: Deploy and compile via
  `scripts/enterprise-container.sh tcp-deploy`
- [ ] T015 [US1] Python store: Update `IRISGraphStore.purge_raw_before` in
  `iris_vector_graph/stores/iris_sql_store.py` — add `ts_start: int = 0`
  param; pass as second arg to `_call_classmethod`; split result on `":"`;
  return `PurgeResult(deleted, skipped)`
- [ ] T016 [US1] Python engine: Update `TemporalMixin.purge_raw_before` in
  `iris_vector_graph/_engine/temporal.py` — add `ts_start: int = 0` param;
  pass through to store; return `PurgeResult`

### E2E tests (phase gate — must pass before Phase 4)

- [ ] T017 [US1] E2E: `TestPurgeRawBeforeWindowE2E.test_ms_sec_mixed_unit_bounded_purge`
  — insert ms-range edge (ts=1.5e12) and sec-range edge (ts=1.5e9); call
  `purge_raw_before(tsEnd=2e12, tsStart=1e11)`; assert ms deleted, sec
  survives; `result.deleted==1, result.skipped==1` in
  `tests/integration/test_temporal_engine_gaps_e2e.py`
- [ ] T018 [US1] E2E: `test_tsstart_zero_default_byte_identical` — call with
  only `tsEnd`; behavior unchanged from v2.8.0
- [ ] T019 [US1] E2E: `test_no_edges_in_window_returns_zero_deleted` —
  `deleted==0, skipped > 0` when no edges fall in `[tsStart, tsEnd)`
- [ ] T020 [US1] E2E: `test_edge_exactly_at_tsstart_is_included` — edge at
  `ts==tsStart` is deleted (closed lower bound)

**Checkpoint**: All US1 E2E tests pass — bounded purge working

---

## Phase 4: User Story 2 — suppressReverseIndex in BulkInsert (P2)

**Goal**: Per-item `"sri":1` key in `BulkInsert` batch JSON skips
`^KG("tin")` for that item. No signature change to BulkInsert.

**Independent test**: Bulk-insert 1000 `"sri":1` items; verify
`^KG("tin")` has zero entries; `^KG("tout")` has 1000.

### Unit tests (write first — must FAIL before implementation)

- [ ] T021 [US2] Unit: `TestBulkInsertSRI.test_sri1_suppresses_tin_write`
  — mock store; call `bulk_create_edges_temporal(edges, suppress_reverse_index=True)`;
  assert JSON sent to `bulk_write_temporal_edges` has `"sri":1` on each item
  in `tests/unit/test_temporal_engine_gaps.py`
- [ ] T022 [US2] Unit: `test_sri_absent_writes_tin` — `suppress_reverse_index=False`
  (default); assert `"sri"` absent or `0` in batch items
- [ ] T023 [US2] Unit: `test_mixed_batch_per_item_sri` — batch with mixed
  `"sri":1` and `"sri":0`; assert mapping correct

### Implementation

- [ ] T024 [US2] ObjectScript: Confirm `BulkInsert` reads `"sri"` key (not
  `"suppress_reverse"`) in `iris_src/src/Graph/KG/TemporalIndex.cls`;
  update if key name differs; compile via `tcp-deploy`
- [ ] T025 [US2] Python store: Update `IRISGraphStore.bulk_write_temporal_edges`
  in `iris_vector_graph/stores/iris_sql_store.py` — inject `"sri": 1`
  into each item dict when `suppress_reverse_index=True`
- [ ] T026 [US2] Python engine: Confirm `TemporalMixin.bulk_create_edges_temporal`
  passes `suppress_reverse_index` through to store (already wired — verify
  no change needed)

### E2E tests (phase gate — must pass before Phase 5)

- [ ] T027 [US2] E2E: `TestBulkInsertSRIE2E.test_1000_sri_items_no_tin_entries`
  — BulkInsert 1000 `"sri":1` items; verify tin count == 0 for those edges
  in `tests/integration/test_temporal_engine_gaps_e2e.py`
- [ ] T028 [US2] E2E: `test_mixed_batch_partial_suppression` — 500 `"sri":1`
  - 500 normal; tin has exactly 500 entries
- [ ] T029 [US2] E2E: `test_no_sri_batch_byte_identical` — batch with no
  `"sri"` keys writes both tout and tin for all items

**Checkpoint**: All US2 E2E tests pass

---

## Phase 5: User Story 3 — bulk_load_session auto_sync suppression (P1)

**Goal**: `engine._in_bulk_load=True` inside session; `bulk_create_edges`
with `auto_sync=True` inside session emits DEBUG log and does not sync.
One sync at session exit.

**Independent test**: Open session; call `bulk_create_edges` 10× with
`auto_sync=True`; assert `BuildKG` called once (at exit), not 10×.

### Unit tests (write first — must FAIL before implementation)

- [ ] T030 [US3] Unit: `TestBulkLoadSessionAutoSync.test_sync_suppressed_inside_session`
  — mock `_sync_nkg`; enter `bulk_load_session`; call `bulk_create_edges`
  10× with `auto_sync=True`; assert `_sync_nkg` not called during session
  in `tests/unit/test_temporal_engine_gaps.py`
- [ ] T031 [US3] Unit: `test_sync_fires_once_at_session_exit` — mock
  `_sync_nkg`; same setup; assert `_sync_nkg` called exactly once after
  `with` block exits
- [ ] T032 [US3] Unit: `test_in_bulk_load_flag_set_cleared` — enter session;
  assert `engine._in_bulk_load == True`; exit; assert `False`
- [ ] T033 [US3] Unit: `test_explicit_auto_sync_false_unchanged` — inside
  session, `bulk_create_edges(auto_sync=False)` — no sync; no DEBUG log

### Implementation

- [ ] T034 [US3] Python engine: Set `self._in_bulk_load = True` on context
  entry (before `yield`) and `self._in_bulk_load = False` in `finally`
  (before teardown sync) in `iris_vector_graph/_engine/nodes_edges.py`
- [ ] T035 [US3] Python engine: In `bulk_create_edges` (and `bulk_create_nodes`)
  in `iris_vector_graph/_engine/nodes_edges.py` (or wherever defined) —
  add guard: if `self._in_bulk_load and auto_sync`, emit
  `logging.debug("auto_sync suppressed inside bulk_load_session")` and
  skip sync

### E2E tests (phase gate — must pass before Phase 6)

- [ ] T036 [US3] E2E: `TestBulkLoadSessionSyncE2E.test_225k_ingest_under_60s`
  — ingest 225k temporal edges inside `bulk_load_session` with default
  `auto_sync=True`; assert wall time < 60s in
  `tests/integration/test_temporal_engine_gaps_e2e.py`
- [ ] T037 [US3] E2E: `test_sync_fires_once_at_exit` — 10 batches inside
  session; count `BuildKG` calls via mock or log capture; assert == 1

**Checkpoint**: All US3 E2E tests pass; 225k ingest < 60s

---

## Phase 6: User Story 4 — PurgeBefore bucket-boundary (P1 bug)

**Goal**: Confirm `maxSafeBucket` guard is in place; add regression tests.
No code change expected.

**Independent test**: Insert edges in bucket N; set `tsEnd` to mid-bucket N;
call `PurgeBefore(tsEnd)`; verify `^KG("tagg", N)` still exists.

### Unit tests (write first)

- [ ] T038 [US4] Unit: `TestPurgeBeforeBucketGuard.test_mid_bucket_tsend_leaves_tagg`
  — pure math: `maxSafeBucket = (450 // 300) - 1 = 0`; bucket at tsEnd = 1;
  assert guard < bucket containing tsEnd in
  `tests/unit/test_temporal_engine_gaps.py`
- [ ] T039 [US4] Unit: `test_fully_expired_bucket_is_killed` — bucket N where
  all ts < tsEnd → `bucket <= maxSafeBucket` → killed

### Implementation (verify only — no code change expected)

- [ ] T040 [US4] Read `TemporalIndex.cls` `PurgeBefore` method; confirm
  `maxSafeBucket = (tsEnd \ tBucketDiv) - 1` guard is present at line ~271;
  if absent, add it and recompile

### E2E tests (phase gate)

- [ ] T041 [US4] E2E: `TestPurgeBeforeBucketGuardE2E.test_mid_bucket_purge_leaves_tagg`
  — insert edges in bucket N; `PurgeBefore` with mid-bucket tsEnd; verify
  `^KG("tagg", N)` still present in
  `tests/integration/test_temporal_engine_gaps_e2e.py`
- [ ] T042 [US4] E2E: `test_fully_expired_bucket_tagg_killed` — bucket N
  entirely before tsEnd; `^KG("tagg", N)` killed
- [ ] T043 [US4] E2E: `test_purge_raw_before_never_kills_tagg` — confirm
  `PurgeRawBefore` does not touch `^KG("tagg")` (A4/A1 intersection)

**Checkpoint**: All US4 E2E tests pass; data-corruption regression guarded

---

## Phase 7: User Story 5 — InternLabelSet retention + type contract (P2)

**Goal**: Docstring updates confirming `^KG("labelset")` is append-only and
type fidelity (numbers as numbers, booleans as booleans).

### Unit tests (write first)

- [ ] T044 [US5] Unit: `TestInternLabelSetContract.test_numeric_type_preserved`
  — mock store returns `'{"port":1972}'`; `resolve_label_set` result parsed;
  assert `type(parsed["port"]) == int` in
  `tests/unit/test_temporal_engine_gaps.py`
- [ ] T045 [US5] Unit: `test_boolean_type_preserved` — `'{"ok":true}'`
  parsed; assert `parsed["ok"] is True`

### Implementation

- [ ] T046 [US5] ObjectScript: Add documentation comment to `InternLabelSet`
  and `PurgeRawBefore` in `iris_src/src/Graph/KG/TemporalIndex.cls` stating
  `^KG("labelset")` is append-only and never purged; compile via `tcp-deploy`
- [ ] T047 [US5] Python: Update `intern_label_set` and `resolve_label_set`
  docstrings in `iris_vector_graph/_engine/temporal.py` (type fidelity +
  append-only guarantee)

### E2E tests (phase gate)

- [ ] T048 [US5] E2E: `TestInternLabelSetContractE2E.test_numeric_port_resolves_as_int`
  — intern `{"port":1972}`; resolve; assert `port` is integer 1972 in
  `tests/integration/test_temporal_engine_gaps_e2e.py`
- [ ] T049 [US5] E2E: `test_boolean_ok_resolves_as_bool` — intern
  `{"ok": True}`; resolve; assert `ok is True`
- [ ] T050 [US5] E2E: `test_labelset_survives_purge_raw_before` — intern a
  label set; purge all edges; resolve; assert still present

**Checkpoint**: All US5 E2E tests pass

---

## Phase 8: User Story 6 — All-sources GetDistinctCount / QueryWindow (P3)

**Goal**: `GetDistinctCount(source="", ...)` aggregates HLL across all
sources. `QueryWindow(source="", ...)` already works — confirm and document.

### Unit tests (write first)

- [ ] T051 [US6] Unit: `TestAllSourcesDistinctCount.test_empty_source_calls_classmethod`
  — `get_distinct_count("", "PRECEDED_BY", 0, 1000)` calls
  `GetDistinctCount` with source `""` in
  `tests/unit/test_temporal_engine_gaps.py`
- [ ] T052 [US6] Unit: `test_query_window_empty_source_confirmed` — mock
  `execute_temporal_window_query` with source `""` — passes through

### Implementation

- [ ] T053 [US6] ObjectScript: Update `GetDistinctCount` in
  `iris_src/src/Graph/KG/TemporalIndex.cls` — when `source=""`, add inner
  `$Order` loop over all `src` keys in each bucket; merge HLL across all
  matching `(src, predicate)` pairs; compile via `tcp-deploy`
- [ ] T054 [US6] ObjectScript: Add doc comment confirming `QueryWindow` with
  `source=""` returns all sources (behavior already present, now documented)

### E2E tests (phase gate)

- [ ] T055 [US6] E2E: `TestAllSourcesE2E.test_distinct_count_all_sources_equals_sum`
  — insert edges from 10 sources; `GetDistinctCount("","PRECEDED_BY",t0,t1)`;
  assert result equals sum of per-source distinct counts in
  `tests/integration/test_temporal_engine_gaps_e2e.py`
- [ ] T056 [US6] E2E: `test_query_window_empty_source_returns_all` — confirm
  `get_edges_in_window("", "PRECEDED_BY", t0, t1)` returns edges from all
  sources

**Checkpoint**: All US6 E2E tests pass

---

## Phase 9: User Story 7 — Document suppressReverseIndex blind spot (P3)

**Goal**: Documentation-only. ObjectScript doc comment + Python docstring for
`QueryWindowInbound` / `get_edges_in_window(direction="in")` explicitly
stating suppressed edges are invisible.

### Unit tests (write first)

- [ ] T057 [US7] Unit: `TestSuppressBlindSpotDoc.test_docstring_mentions_suppression`
  — `assert "suppressReverseIndex" in TemporalMixin.get_edges_in_window.__doc__`
  or similar check that the docstring contains the caveat in
  `tests/unit/test_temporal_engine_gaps.py`

### Implementation

- [ ] T058 [US7] ObjectScript: Add warning comment to `QueryWindowInbound`
  in `iris_src/src/Graph/KG/TemporalIndex.cls`; compile via `tcp-deploy`
- [ ] T059 [US7] Python: Update `get_edges_in_window` docstring in
  `iris_vector_graph/_engine/temporal.py` — add suppression caveat for
  `direction="in"` (per contract/python.md)

### E2E tests (phase gate)

- [ ] T060 [US7] E2E: `TestSuppressBlindSpotE2E.test_suppressed_edge_invisible_inbound`
  — write one suppressed + one normal edge; `direction="in"` on target;
  assert only non-suppressed edge visible in
  `tests/integration/test_temporal_engine_gaps_e2e.py`

**Checkpoint**: All US7 E2E tests pass

---

## Phase 10: Polish & Cross-Cutting Concerns

- [ ] T061 [P] CHANGELOG.md: Add v2.9.0 entry for spec 205 changes
- [ ] T062 [P] Run full test suite; confirm no regressions:
  `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/ -x`
- [ ] T063 [P] Run quickstart.md validation scenarios manually against
  enterprise container
- [ ] T064 Lint: `ruff check . && markdownlint-cli2 --config ~/.markdownlint-cli2.jsonc --fix "CHANGELOG.md"`

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1–2 (Setup/Foundation)**: Immediate start
- **Phase 3 (US1 — P1)**: Depends on Phase 2
- **Phase 4 (US2 — P2)**: Depends on Phase 2; can parallel with Phase 3
- **Phase 5 (US3 — P1)**: Depends on Phase 2; can parallel with Phase 3/4
- **Phase 6 (US4 — P1 bug)**: Depends on Phase 3 (reuses PurgeRawBefore A1)
- **Phase 7 (US5 — P2)**: Depends on Phase 6 (purge E2E fixtures)
- **Phase 8 (US6 — P3)**: Depends on Phase 2; can parallel after Phase 6
- **Phase 9 (US7 — P3)**: Depends on Phase 4 (suppression already tested)
- **Phase 10**: Depends on all user story phases

### Parallel Opportunities

Within each phase: tests marked [P] run in parallel.
US3 (A3 — Python only) can start immediately after Phase 2, in parallel with
US1/US2 (ObjectScript work).

---

## Implementation Strategy

### MVP (P1 items first)

1. Phase 1–2: Setup + Foundation
2. Phase 3: US1 (PurgeRawBefore tsStart) — blocks ConsumerA 028
3. Phase 5: US3 (bulk_load_session sync) — fixes silent regression
4. Phase 6: US4 (PurgeBefore bucket guard tests) — data corruption regression
5. **Validate P1 items against live container**
6. Phase 4, 7–9: P2/P3 items
7. Phase 10: Polish

### Incremental Delivery

Each phase delivers independently testable, committed behavior. E2E gate
passes before advancing.
