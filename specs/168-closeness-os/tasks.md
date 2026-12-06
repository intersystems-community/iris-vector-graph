# Tasks: Spec 168 — Closeness Centrality ObjectScript

## Phase 1: Tests

- [x] T001 Write unit test `tests/unit/test_closeness_os_unit.py::test_closeness_global_parses_ok_response` — mock classMethodValue returning `"OK:[{...}]"`; assert IVGResult populated.
- [x] T002 Write e2e test `tests/e2e/test_closeness_os_e2e.py::test_closeness_matches_networkx` — load 10-node chain; assert scores within 0.01 of `networkx.harmonic_centrality` (AS-168-1).
- [x] T003 Write e2e test `tests/e2e/test_closeness_os_e2e.py::test_closeness_fallback_on_missing_nkg` — wipe ^NKG; call closeness; assert no crash + non-empty result (AS-168-2).

## Phase 2: ObjectScript

- [x] T004 Add `ClosenessGlobal(formula, direction, maxHops, topK) As %String` ClassMethod to `iris_src/src/Graph/KG/NKGAccel.cls`. ~80 LOC. BFS per node via `$Order(^NKG(-1, sIdx, *, *))`. Returns `"OK:<json>"` or `"ERROR:<msg>"` per FR-168-005.
- [x] T005 Compile: `IVG_TEST_PORT=11973 scripts/test-container.sh compile Graph.KG.NKGAccel`. Verify no errors.
- [x] T006 Smoke test: `iris_inst.classMethodValue("Graph.KG.NKGAccel","ClosenessGlobal","harmonic","out","0","5")` returns `"OK:..."`.

## Phase 3: Python

- [x] T007 Update `_closeness_gref` in `iris_vector_graph/stores/iris_sql_store.py` to call `ClosenessGlobal` first (FR-168-006). Parse `"OK:<json>"` response (FR-168-007). Fall through to existing BFS on `"ERROR:"` or exception.
- [x] T008 Run T001-T003; all must pass.

## Phase 4: Polish (shared with 169+170, executed once at v2.0.0)

- [x] T009 [P] Bump pyproject.toml 1.99.3 → 2.0.0 (done once with 170).
- [x] T010 [P] Update AGENTS.md, README.md.

## Dependencies

T001-T003 parallel → T004 → T005 → T006 → T007 → T008 → T009/T010 (once with 170)
