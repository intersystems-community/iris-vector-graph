# Tasks: BuildNKGComplete — 7 Round-Trips → 1

**Branch**: `165-build-nkg-complete`
**Spec**: `specs/165-build-nkg-complete/spec.md` (6 clarifications)
**Plan**: `specs/165-build-nkg-complete/plan.md`

## Phase 1: Setup

- [ ] T001 Verify branch and container: `git rev-parse --abbrev-ref HEAD` == `165-build-nkg-complete`; `docker ps --filter name=ivg-iris` shows healthy; `IVG_TEST_PORT=11973 scripts/test-container.sh status` OK.

## Phase 2: Foundational — Test-First (Principle III)

- [ ] T002 [P] Write failing unit test `tests/unit/test_rebuild_nkg_complete_unit.py::test_rebuild_nkg_calls_build_nkg_complete_once` — mock `iris_obj.classMethodValue` to return `"OS:20:10"` for `BuildNKGComplete`; assert exactly 1 call to `Graph.KG.Traversal` (not 5); assert return value `{"path": "objectscript", "edge_count": 20, "node_count": 10}`.
- [ ] T003 [P] Write failing unit test `tests/unit/test_rebuild_nkg_complete_unit.py::test_rebuild_nkg_falls_back_when_complete_raises` — mock `classMethodValue` to raise on first call; assert falls back to old 5-call sequence; assert return `{"path": "fallback", ...}`.
- [ ] T004 [P] Write failing e2e test `tests/e2e/test_rebuild_nkg_complete_e2e.py::test_rebuild_nkg_populates_nkg_correctly` — load 10-node 20-edge fixture via `iris_connection`; call `engine.rebuild_nkg()`; assert `^NKG("$NI", node)` exists for all 10 nodes; assert return `edge_count == 20`.
- [ ] T005 [P] Write failing e2e test `tests/e2e/test_rebuild_nkg_complete_e2e.py::test_rebuild_nkg_is_one_round_trip` — wrap `engine._iris_obj()` to count `classMethodValue` calls; call `engine.rebuild_nkg()`; assert exactly 1 call to `Graph.KG.Traversal` (AS-165-1).
- [ ] T006 [P] Write failing e2e test `tests/e2e/test_rebuild_nkg_complete_e2e.py::test_rebuild_nkg_idempotent` — call `engine.rebuild_nkg()` twice; assert second call returns same `edge_count`; assert `^NKG("$NI")` state unchanged (AS-165-4 idempotence).

## Phase 3: Implementation

- [ ] T007 Add `BuildNKGComplete(libPath As %String = "/usr/irissys/mgr/libarno_callout.so") As %String` to `iris_src/src/Graph/KG/Traversal.cls`. ~40 LOC. (FR-165-001, FR-165-002, FR-165-003, FR-165-004). Uses `$ZF(-4,1)` / `$ZF(-4,3)` / `$ZF(-5)` directly to try arno. Falls to `..BuildNKG()`. Always runs `..Build2HopStats()`, `..Build2HopExactStats()`, `##class(NKGAccel).InvalidateAdjCache()` (Try/Catch). Returns `"RUST:<ec>:<nc>"` or `"OS:<ec>:<nc>"` or `"ERROR:<msg>"` (FR-165-004).
- [ ] T008 Compile `Graph.KG.Traversal.cls`: `IVG_TEST_PORT=11973 scripts/test-container.sh compile Graph.KG.Traversal`. Verify no errors (NFR-165-003).
- [ ] T009 Update `engine.rebuild_nkg()` in `iris_vector_graph/engine.py` per FR-165-005 / FR-165-006 / FR-165-008 implementation sketch. ~25 LOC. Try `BuildNKGComplete` first (1 call), parse prefix, set `_arno_available` + `_nkg_dirty = False` (FR-165-005/006). Return dict `{"path": ..., "edge_count": ..., "node_count": ...}` (FR-165-008). Fallback to existing sequence on exception (FR-165-007 via spec 164 AS-165-4 idempotence).
- [ ] T009b [P] Write skip-unless-libarno e2e test `tests/e2e/test_rebuild_nkg_complete_e2e.py::test_rust_path_when_libarno_deployed` — `pytest.skip("libarno not deployed")` if libarno absent; otherwise assert result `path == "rust"` and `edge_count > 0` (AS-165-3 — conditional on arno deployment).
- [ ] T010 Run T002-T006 — all 5 must turn green.
- [ ] T011 Run spec 164 regression: `IVG_TEST_PORT=11973 pytest tests/e2e/test_khop_seedlocal_e2e.py -q -p no:randomly` — must remain 12 PASS / 1 XFAIL.

## Phase 4: Polish

- [ ] T012 [P] Bump version `pyproject.toml` 1.99.1 → 1.99.2.
- [ ] T013 [P] Update `AGENTS.md` "Recent Changes" with spec 165 one-liner.
- [ ] T014 [P] Update `README.md` with v1.99.2 changelog entry.
- [ ] T015 Run `python -m build && twine check dist/iris_vector_graph-1.99.2*` — both PASS.

## External Actions (Tom-gated per AGENTS.md)

- [ ] T016 *[Manual / awaits Tom]* `git add -A && git commit -m "perf(spec-165): BuildNKGComplete — 7 IRIS round-trips → 1 (5× faster rebuild_nkg)"`
- [ ] T017 *[Manual / awaits Tom]* `git push origin 165-build-nkg-complete` + open PR + merge
- [ ] T018 *[Manual / awaits Tom]* `twine upload dist/iris_vector_graph-1.99.2*`

## Dependencies

```
T001 (setup)
  ↓
T002-T006 parallel (all failing tests)
  ↓
T007 (ObjectScript impl)
  ↓
T008 (compile)
  ↓
T009 (Python routing update)
  ↓
T010 (run tests → green)
  ↓
T011 (spec 164 regression)
  ↓
T012-T015 parallel (polish)
  ↓
T016-T018 (Tom-gated external)
```

Total: 18 tasks (~3-4 hours implementation).
