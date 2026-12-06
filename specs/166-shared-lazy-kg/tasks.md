# Tasks: Spec 166 — Shared LazyKG Instance

## Phase 1: Tests First

- [x] T001 Write unit test `tests/unit/test_shared_lkg_unit.py::test_second_algo_reuses_shared_lkg` — mock `LazyKG.__init__`, call 2 different community algorithms, assert init called exactly once (AS-166-1 / NFR-166-001).
- [x] T002 Write unit test `tests/unit/test_shared_lkg_unit.py::test_shared_lkg_cleared_on_rebuild_kg` — call `rebuild_kg()`, assert `engine._shared_lkg is None` (AS-166-2).
- [x] T003 Write e2e test `tests/e2e/test_shared_lkg_e2e.py::test_results_unchanged_with_shared_lkg` — load graph, call leiden_communities() fresh vs after triangle_count(), assert identical partitions (AS-166-3).
- [x] T004 Write e2e test `tests/e2e/test_shared_lkg_e2e.py::test_shared_lkg_object_identity` — call triangle_count() then leiden_communities(), assert `engine._shared_lkg` is same object before and after second call.

## Phase 2: Implementation

- [x] T005 Add `self._shared_lkg: Optional["LazyKG"] = None` to `IRISGraphEngine.__init__` in `iris_vector_graph/engine.py`.
- [x] T006 Add `_get_shared_lkg(include_sinks=True)` and `_invalidate_shared_lkg()` methods to `IRISGraphEngine` in `iris_vector_graph/engine.py`. ~15 LOC.
- [x] T007 In `iris_vector_graph/stores/iris_sql_store.py`: add `lkg: Optional[LazyKG] = None` parameter to `_leiden_lazykg`, `_triangle_count_lazykg`, `_scc_lazykg`, `_k_core_lazykg`, `_betweenness_gref`, `_closeness_gref`, `_eigenvector_gref`, `_degree_centrality_gref_fallback`. When `lkg` is not None, skip `lkg = LazyKG(self.conn, ...)` and use the passed `lkg` directly. ~8 one-line edits.
- [x] T008 In each engine dispatch method (`leiden_communities`, `triangle_count`, `strongly_connected_components`, `k_core`, `betweenness_centrality`, `closeness_centrality`, `eigenvector_centrality`, `degree_centrality`): pass `lkg=self._get_shared_lkg()` to the store call. ~8 one-line edits in `engine.py`.
- [x] T009 Add `self._invalidate_shared_lkg()` call to `rebuild_kg()` and `bulk_ingest_edges()` in `engine.py`.
- [x] T010 Run T001-T004 — all must green. Run spec 162+163 regression: `pytest tests/e2e/test_communities_e2e.py tests/e2e/test_centrality_e2e.py -q`.

## Phase 3: Polish

- [x] T011 [P] Bump `pyproject.toml` version 1.99.0 → 1.99.3 (done together with spec 167; placeholder here).
- [x] T012 Update `AGENTS.md` with spec 166 one-liner.

## Dependencies

T001-T004 parallel → T005 → T006 → T007 + T008 parallel → T009 → T010 → T011/T012 parallel
