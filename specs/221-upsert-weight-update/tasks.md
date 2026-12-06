<!-- markdownlint-disable MD013 -->

# Tasks — Spec 221: upsert=True Updates Weight

## Phase 1: Unit test (no container needed — via embedded irispython)

Note: The ObjectScript fix is one character; the unit test verifies via live container.

## Phase 2: Fix + E2E (live container gate)

**Phase gate**: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_221_upsert_weight_e2e.py -v` — all pass before Phase 3.

- [X] T001 [US1] Write E2E test `test_upsert_updates_weight` in `tests/integration/test_221_upsert_weight_e2e.py`: insert edge ts=1000 w=0.5; insert again ts=1000 w=0.9 upsert=True; `get_edges_in_window` returns w=0.9 — must FAIL before T003
- [X] T002 [US2] Write E2E test `test_upsert_false_does_not_update`: insert ts=1000 w=0.5; insert ts=1000 w=0.9 upsert=False; window returns w=0.5 (or two rows) — must FAIL if T003 changes default behavior
- [X] T003 [P] [US1] Fix `TemporalIndex.cls:54`: change `"skip"` to `"update"` in `$Select(upsert: "skip", 1: "insert")` — one-char fix
- [X] T004 Deploy + compile: `scripts/enterprise-container.sh deploy && scripts/enterprise-container.sh tcp-deploy`
- [X] T005 [US1] Run E2E gate: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_221_upsert_weight_e2e.py -v` — T001-T002 pass ✅

## Phase 2b: US-3 — the batch path (added 2026-09-16)

**Phase gate**: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_221_upsert_weight_e2e.py -v` — all pass before Phase 3.

- [X] T008 [US3] Write unit test in `tests/unit/test_221_bulk_upsert_unit.py`: `bulk_create_edges_temporal(..., mode="update")` reaches `bulk_write_temporal_edges` with `mode="update"` — FAILED before T011 ✅
- [X] T009 [US3] Write unit test in `tests/unit/test_221_bulk_upsert_unit.py`: `bulk_write_temporal_edges(mode=...)` passes mode as `BulkInsert`'s 6th argument (`graphId, batchJSON, upsert, mode` after the class and method names), and the per-edge fallback passes it — plus `graph`, which that fallback also dropped — to `write_temporal_edge` — FAILED before T011 ✅
- [X] T010 [US3] Write E2E tests in `tests/integration/test_221_upsert_weight_e2e.py`, class `TestBulkUpsertWeightUpdate`: `test_bulk_upsert_updates_weight`, `test_bulk_mode_update_updates_weight`, `test_bulk_upsert_replaces_attrs`, `test_bulk_mode_skip_keeps_the_first_write`, `test_bulk_default_is_insert`, `test_bulk_upsert_is_scoped_to_its_graph`
- [X] T011 [US3] Thread `mode`: `store_protocol.bulk_write_temporal_edges`, `iris_sql_store.bulk_write_temporal_edges` (classmethod arg + fallback), `_engine/temporal.bulk_create_edges_temporal` (stop dropping the parameter)
- [X] T012 [US3] `TemporalIndex.cls`: extract private `WriteStores(pGKey, pTs, pS, pP, pO, pW, pSuppR, pMode, pAttrs)` from `InsertEdge`; call it from both `InsertEdge` and `BulkInsert`; add `mode As %String = ""` to `BulkInsert` and resolve the effective mode per item
- [X] T013 [US3] Deploy + compile: `scripts/enterprise-container.sh deploy && scripts/enterprise-container.sh compile Graph.KG.TemporalIndex`
- [X] T014 [US3] Run the E2E gate + `tests/unit -q` for regressions — 9 E2E passed; unit 8672 passed / 20 skipped (+9, no regressions); temporal integration 58 passed; upgrade e2e 50 passed / 1 skipped

## Phase 3: Docs

- [ ] T006 Update `create_edge_temporal()` docstring: note that `upsert=True` updates the weight of an existing edge; `upsert=False` (default) is INSERT-only and may create duplicate edges at the same timestamp; bucket aggregates are NOT updated (known limitation)
- [ ] T007 Update `docs/USER_GUIDE.md` §Temporal Graph with upsert behavior note
