# Tasks: Spec 167 — ivg_build_graph_json_os

## Phase 1: Tests

- [x] T001 Write unit test `tests/unit/test_graph_json_os_unit.py::test_build_graph_json_serverside_parses_correctly` — mock SQL returning `"OK:5:4:1"` + 1 chunk; assert result `{"nodes": [...], "edges": [...]}` with correct lengths.
- [x] T001 Write e2e test `tests/e2e/test_graph_json_os_e2e.py::test_leiden_result_identical_before_after_ddl` — load 10-node graph; Leiden before DDL install vs after; assert identical partitions (AS-167-1).
- [x] T001 Write e2e perf test `tests/e2e/test_graph_json_os_e2e.py::test_graph_json_perf` — 20-node graph; measure `build_graph_json_serverside()` time; assert < 500ms (generous gate; NFR-167-001 conservative).

## Phase 2: SQL OBJECTSCRIPT DDL

- [x] T001 Add `ivg_graph_json_build(include_sinks INT DEFAULT 1)` SQL OBJECTSCRIPT function to `iris_vector_graph/schema.py::get_procedures_sql_list()`. ~100 LOC ObjectScript body. Returns `"OK:<n>:<e>:<chunks>"`, stores in `^||graphjsonchunks`. (FR-167-001)
- [x] T001 Add `ivg_graph_json_chunk(idx INT)` function to `schema.py`. Returns `^||graphjsonchunks(idx)`. (FR-167-002)
- [x] T001 Install DDL on container: `engine.initialize_schema()` or manual SQL exec. Verify `SELECT ivg_graph_json_build(1)` returns `"OK:..."`.

## Phase 3: Python Integration

- [x] T001 Add `build_graph_json_serverside(conn, include_sinks=True) -> dict` to `iris_vector_graph/stores/arno_bridge.py`. Calls `ivg_graph_json_build()`, fetches chunks via `ivg_graph_json_chunk(i)`, parses JSON. Falls back to `build_kg_adjacency_json()` on exception. (FR-167-003)
- [x] T001 Update `_leiden_lazykg` in `iris_sql_store.py`: call `build_graph_json_serverside()` first; if successful use returned dict to build igraph.Graph; run leidenalg; return. LazyKG per-node walk as fallback. (FR-167-004)
- [x] T001 Update `_triangle_count_lazykg`, `_scc_lazykg`, `_k_core_lazykg` identically. (FR-167-005)
- [x] T01X Run T001-T003; all must pass.

## Phase 4: Polish

- [x] T01X [P] Bump version 1.99.0 → 1.99.3.
- [x] T01X [P] Update `AGENTS.md`, `README.md`, `ENGINEERING_DEBT.md`.

## Dependencies

T001-T003 parallel → T004 → T005 → T006 → T007 → T008+T009 parallel → T010 → T011+T012 parallel
