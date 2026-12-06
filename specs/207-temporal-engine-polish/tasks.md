<!-- markdownlint-disable MD013 -->

# Tasks: IVG Temporal Engine Polish (207)

**Branch**: `207-temporal-engine-polish`
**Input**: `specs/207-temporal-engine-polish/`
**Prerequisites**: plan.md ✓ spec.md ✓ research.md ✓ data-model.md ✓

**User Stories**:
US1 = A13 InsertEdge mode param (P2) |
US2 = A11 bulk_delete_nodes DeleteResult + chunking (P2) |
US3 = A10 BulkDeleteAdjacency (P2) |
US4 = A8.1/A8.2 TemporalIndexMS + GetVelocity/FindBursts nowTs (P3)

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Parallelizable (different files, no blocking dependency)
- **[Story]**: US1 / US2 / US3 / US4

---

## Phase 1: Setup

- [X] T001 Confirm on branch `207-temporal-engine-polish` (`git branch --show-current`)
- [X] T002 Confirm `ivg-iris-enterprise` running (`docker ps --filter name=ivg-iris-enterprise`)
- [X] T003 [P] Read `iris_src/src/Graph/KG/TemporalIndex.cls` lines 12-50 — confirm InsertEdge signature
- [X] T004 [P] Read `iris_src/src/Graph/KG/EdgeScan.cls` — confirm BulkDeleteAdjacency absent
- [X] T005 [P] Read `iris_vector_graph/_engine/nodes_edges.py` lines 1137-1170 — locate bulk_delete_nodes

**Checkpoint**: Source locations confirmed, container up ✓

---

## Phase 2: Foundational

- [X] T006 Verify `tests/unit/test_temporal_engine_polish.py` does not exist
- [X] T007 Verify `tests/integration/test_temporal_engine_polish_e2e.py` does not exist
- [X] T008 [P] Read `iris_vector_graph/stores/iris_sql_store.py` — locate `write_temporal_edge` method
- [X] T009 [P] Read `iris_vector_graph/_engine/temporal.py` lines 28-60 — locate `create_edge_temporal`

**Checkpoint**: Ready to begin story phases ✓

---

## Phase 3: User Story 2 — bulk_delete_nodes DeleteResult + chunking (P2) 🎯 MVP

**Goal**: Return `DeleteResult(deleted, failed)` namedtuple; chunk batches dynamically against IRIS statement-length limit; swallow no batch failures silently.

**Independent Test**: Mock cursor; inject exception on batch 2; assert `result.failed > 0` and `result.deleted == batch1_size`.

### Tests for US2 (write FIRST — must FAIL before implementation)

- [X] T010 [US2] Write unit test class `TestBulkDeleteNodesDeleteResult` in `tests/unit/test_temporal_engine_polish.py`
  - Test `test_returns_delete_result_namedtuple`: assert return is `DeleteResult`, not bare `int`
  - Test `test_failed_count_on_batch_exception`: inject exception on batch 2 cursor.execute; assert `result.failed == len(batch2)` and `result.deleted == len(batch1)`
  - Test `test_empty_returns_zero_zero`: `bulk_delete_nodes([])` returns `DeleteResult(0, 0)`
  - Test `test_dynamic_chunk_size_short_ids`: `_batch_size_for(["a"]*5)` returns large number (no overflow)
  - Test `test_dynamic_chunk_size_long_ids`: 60-char IDs produce smaller batch size than 4-char IDs
  - Test `test_int_compat_backward`: `int(DeleteResult(5, 0)) == 5`
  - Test `test_bool_compat_true`: `bool(DeleteResult(3, 0)) is True`
  - Test `test_bool_compat_false`: `bool(DeleteResult(0, 0)) is False`

### Implementation for US2

- [X] T011 [US2] Read `iris_vector_graph/_engine/nodes_edges.py` lines 1130-1175 (full `bulk_delete_nodes`)
- [X] T012 [US2] Add `DeleteResult` namedtuple to `iris_vector_graph/_engine/nodes_edges.py` above `bulk_delete_nodes`
- [X] T013 [US2] Add `_batch_size_for(ids)` helper using `_IRIS_MAX_STMT = 16_384` constant
- [X] T014 [US2] Edit `bulk_delete_nodes` to use `DeleteResult`, dynamic chunking, and `failed` counting per plan.md Phase 0
- [X] T015 [US2] Run unit phase gate: `pytest tests/unit/test_temporal_engine_polish.py -k "BulkDeleteNodes"` — must PASS
- [X] T016 [US2] Write E2E test `test_bulk_delete_returns_delete_result` in `tests/integration/test_temporal_engine_polish_e2e.py`
  - Create 10 nodes, call `bulk_delete_nodes`, assert `result.deleted == 10` and `result.failed == 0`
- [X] T017 [US2] Run E2E phase gate: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_temporal_engine_polish_e2e.py::TestBulkDeleteResult` — must PASS

**Checkpoint**: `bulk_delete_nodes` returns `DeleteResult`, chunk overflow eliminated. ✓

---

## Phase 4: User Story 1 — InsertEdge mode param (P2)

**Goal**: `InsertEdge` accepts `mode="insert"|"skip"|"update"`; `mode="update"` overwrites tout + kills+rewrites edgeprop; boolean `upsert` backward compat preserved.

**Independent Test**: Insert edge with attrs, re-insert with `mode="update"` and different attrs, assert attrs overwritten completely.

### Tests for US1 (write FIRST — must FAIL before implementation)

- [X] T018 [P] [US1] Write unit tests `TestInsertEdgeModeParam` in `tests/unit/test_temporal_engine_polish.py`
  - `test_mode_skip_passes_to_classmethod`: mock store; assert `mode="skip"` forwarded
  - `test_mode_update_passes_to_classmethod`: mock store; assert `mode="update"` forwarded
  - `test_upsert_true_maps_to_skip`: `upsert=True` → `mode="skip"` behavior (or passthrough)
  - `test_upsert_false_maps_to_insert`: `upsert=False` → `mode="insert"` behavior (or passthrough)
- [X] T019 [P] [US1] Write E2E test `test_mode_update_overwrites_attrs` in `tests/integration/test_temporal_engine_polish_e2e.py`
  - Insert edge with `attrs={"amount": 10}`
  - Re-insert with `mode="update"`, `attrs={"amount": 20}`
  - Verify resolved attrs equal `{"amount": 20}` (no `amount=10` key)

### Implementation for US1

- [X] T020 [US1] Read `iris_src/src/Graph/KG/TemporalIndex.cls` lines 12-50 (InsertEdge full body)
- [X] T021 [US1] Edit `iris_src/src/Graph/KG/TemporalIndex.cls` — add `mode As %String = ""` param to InsertEdge; add mode dispatch logic per plan.md Phase 0 (mode="update" kills edgeprop subtree before rewriting)
- [X] T022 [US1] Read `iris_vector_graph/stores/iris_sql_store.py` — locate `write_temporal_edge` method
- [X] T023 [US1] Edit `iris_vector_graph/stores/iris_sql_store.py` — pass `mode` to `InsertEdge` call in `write_temporal_edge`
- [X] T024 [US1] Edit `iris_vector_graph/_engine/temporal.py` — add `mode: str = ""` to `create_edge_temporal` and `bulk_create_edges_temporal`
- [X] T025 [US1] Compile: `scripts/enterprise-container.sh compile-all`
- [X] T026 [US1] Run E2E phase gate: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_temporal_engine_polish_e2e.py::TestInsertEdgeMode` — must PASS
- [X] T027 [US1] Run unit phase gate: `pytest tests/unit/test_temporal_engine_polish.py -k "InsertEdge"` — must PASS

**Checkpoint**: `mode="update"` produces stale-free edge attrs. Backward compat confirmed. ✓

---

## Phase 5: User Story 3 — BulkDeleteAdjacency (P2)

**Goal**: `Graph.KG.EdgeScan.BulkDeleteAdjacency(nodeIdsJSON)` removes `^KG("out"/"in"/"deg")` for given nodes; Python wrapper `engine.bulk_delete_adjacency(ids)`.

**Independent Test**: Insert edges, call `bulk_delete_adjacency`, assert `^KG("out", 0, deletedNode)` is gone.

### Tests for US3 (write FIRST — must FAIL before implementation)

- [X] T028 [P] [US3] Write unit tests `TestBulkDeleteAdjacency` in `tests/unit/test_temporal_engine_polish.py`
  - `test_wrapper_passes_json_to_classmethod`: mock `classMethodValue`; assert JSON array passed
  - `test_wrapper_returns_int`: assert return is `int`
  - `test_empty_list_returns_zero`: `engine.bulk_delete_adjacency([])` returns 0
- [X] T029 [P] [US3] Write E2E test `test_bulk_delete_adjacency_clears_kg_out` in `tests/integration/test_temporal_engine_polish_e2e.py`
  - Create nodes, insert edges (adjacency written by InsertEdge)
  - Call `engine.bulk_delete_adjacency([src_node])`
  - Assert return count > 0
  - Assert `^KG("out", 0, src_node)` is gone (verify via `classMethodValue` or `QueryWindow`)

### Implementation for US3

- [X] T030 [US3] Read `iris_src/src/Graph/KG/EdgeScan.cls` lines 164-200 (end of file, insertion point)
- [X] T031 [US3] Edit `iris_src/src/Graph/KG/EdgeScan.cls` — add `BulkDeleteAdjacency(nodeIdsJSON)` classmethod per plan.md Phase 0 snippet (ASCII-only)
- [X] T032 [US3] Compile: `scripts/enterprise-container.sh compile-all`
- [X] T033 [P] [US3] Edit `iris_vector_graph/_engine/nodes_edges.py` — add `bulk_delete_adjacency(self, node_ids)` method that calls `classMethodValue("Graph.KG.EdgeScan", "BulkDeleteAdjacency", json.dumps(node_ids))`
- [X] T034 [US3] Run E2E phase gate: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_temporal_engine_polish_e2e.py::TestBulkDeleteAdjacency` — must PASS
- [X] T035 [US3] Run unit phase gate: `pytest tests/unit/test_temporal_engine_polish.py -k "Adjacency"` — must PASS

**Checkpoint**: Adjacency deletion symmetric to bulk ingest. Stale ^KG entries eliminated post-delete. ✓

---

## Phase 6: User Story 4 — TemporalIndexMS + GetVelocity/FindBursts nowTs (P3)

**Goal**: Promote `TemporalIndexMS` to public; `GetVelocity`/`FindBursts` accept `nowTs As %Integer = 0`.

**Independent Test**: Insert ms-precision edges; call `engine.get_edge_velocity` with explicit `now_ts`; assert non-zero.

### Tests for US4 (write FIRST — must FAIL before implementation)

- [X] T036 [P] [US4] Write unit tests `TestGetVelocityNowTs` in `tests/unit/test_temporal_engine_polish.py`
  - `test_now_ts_forwarded_to_classmethod`: mock classMethodValue; assert `now_ts` arg passed
  - `test_default_now_ts_zero`: omit `now_ts`; verify call with 0 (uses $ZH in ObjectScript)
- [X] T037 [P] [US4] Write E2E test `test_get_velocity_ms_mode` in `tests/integration/test_temporal_engine_polish_e2e.py`
  - Insert 5 ms-precision edges via `TemporalIndexMS.InsertEdge`
  - Call `GetVelocity(node, 300000, now_ts=current_ms_epoch)` via classMethodValue
  - Assert result > 0

### Implementation for US4

- [X] T038 [US4] Edit `iris_src/src/Graph/KG/TemporalIndexMS.cls` — remove "test only" warning from doc comment; update class comment to "supported ms-precision subclass"
- [X] T039 [US4] Read `iris_src/src/Graph/KG/TemporalIndex.cls` lines 236-290 (GetVelocity + FindBursts)
- [X] T040 [US4] Edit `iris_src/src/Graph/KG/TemporalIndex.cls` — add `nowTs As %Integer = 0` param to `GetVelocity`; replace `$ZH`-based `now` computation with `$Select(nowTs>0: nowTs, 1: <existing>)`
- [X] T041 [US4] Edit `iris_src/src/Graph/KG/TemporalIndex.cls` — same `nowTs` change for `FindBursts`
- [X] T042 [US4] Compile: `scripts/enterprise-container.sh compile-all`
- [X] T043 [P] [US4] Edit `iris_vector_graph/_engine/temporal.py` — add `now_ts: int = 0` param to `get_edge_velocity`; pass through to `classMethodValue`
- [X] T044 [US4] Run E2E phase gate: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_temporal_engine_polish_e2e.py::TestGetVelocityMs` — must PASS
- [X] T045 [US4] Run unit phase gate: `pytest tests/unit/test_temporal_engine_polish.py -k "Velocity"` — must PASS

**Checkpoint**: ms-mode first-class. GetVelocity/FindBursts no longer return 0 in ms mode. ✓

---

## Phase 7: Polish & Cross-Cutting

- [X] T046 Run full unit suite: `pytest tests/unit/ -x -q` — 0 new failures
- [X] T047 Run full integration suite: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/ -x -q` — 0 new failures
- [X] T048 [P] Run linting: `ruff check iris_vector_graph/ && mypy iris_vector_graph/ --ignore-missing-imports`
- [X] T049 Update `CHANGELOG.md` — add v2.11.0 entry with A13, A11, A10, A8.1/A8.2 items
- [X] T050 Bump `pyproject.toml` version to `2.11.0`
- [X] T051 Run `markdownlint-cli2 --fix CHANGELOG.md && prettier --write CHANGELOG.md`

**Checkpoint**: All tests green, lint clean, version bumped. ✓

---

## Dependencies

```text
Phase 1 → Phase 2 → Phase 3 (US2) → Phase 4 (US1) → Phase 5 (US3) → Phase 6 (US4) → Phase 7
```

US2 is pure Python (no compile needed). US1 and US3 each need a compile step.
US4 needs compile but is independent of US1-US3 after Phase 2.

## Parallel opportunities

- T003, T004, T005, T008, T009 (Phase 1-2 reads) — fully parallel
- T018 unit test + T019 E2E test scaffold (Phase 4) — parallel
- T028 unit test + T029 E2E test scaffold (Phase 5) — parallel
- T033 Python wrapper + T031 ObjectScript (Phase 5, after T030 read) — parallel after compile
- T036 unit + T037 E2E (Phase 6) — parallel
- T038 doc change + T039 read (Phase 6) — parallel

## Implementation strategy

**MVP**: Phase 3 (A11 alone) — pure Python, no compile, ships independently.
**Full v2.11.0**: All phases complete.

Total tasks: 51 | US1: 10 | US2: 8 | US3: 8 | US4: 10 | Foundational: 4 | Polish: 6 | Setup: 5
