<!-- markdownlint-disable MD013 -->

# Tasks: Arno Deployment Flow + Codepath Tests (208)

**Branch**: `main` (test-only, no production changes)
**Input**: `specs/208-arno-deployment-tests/spec.md`

**User Stories**:
US1 = Deploy path (load .so, probe true/false) |
US2 = All algorithm paths via loaded Arno |
US3 = BuildNKGRust path in sync() |
US4 = Graceful fallback when .so absent |
US5 = adjacency helpers (build_kg_adjacency_json + chunked)

---

## Phase 1: Setup

- [ ] T001 Confirm `ivg-iris-enterprise` running: `docker ps --filter name=ivg-iris-enterprise`
- [ ] T002 Confirm `.so` present: `ls -lh docker/enterprise/libarno_callout.so`
- [ ] T003 Read `tests/conftest.py` lines around `arno_iris_connection` and `arno_master_cleanup` fixtures (lines 260–430)
- [ ] T004 [P] Read `tests/integration/test_arno_store_layer.py` lines 1–80 — note fixture pattern used
- [ ] T005 [P] Read `iris_vector_graph/stores/arno_bridge.py` lines 1–50 — confirm `clear_probe_cache()`, `DEFAULT_LIB_PATH`

**Checkpoint**: Container up, fixtures understood, `.so` confirmed.

---

## Phase 2: Foundational

- [ ] T006 Verify `tests/integration/test_arno_deploy.py` does NOT exist
- [ ] T007 Verify `tests/integration/test_arno_adjacency_helpers.py` does NOT exist
- [ ] T008 [P] Read `iris_vector_graph/stores/iris_sql_store.py` lines 43–82 — `_detect_arno`, `_arno_capabilities`, `_arno_available`
- [ ] T009 [P] Read `iris_vector_graph/_engine/schema.py` lines 488–530 — `_sync_nkg` / `BuildNKGRust` branch

**Checkpoint**: Source locations confirmed. Ready to write tests.

---

## Phase 3: US1 — Deploy path

**Goal**: Load `.so` from Python, probe before/after, assert `arno_available()` true.

### Tests for US1 (write FIRST)

- [ ] T010 [US1] Write `tests/integration/test_arno_deploy.py` — `TestArnoDeployPath` class
  - `test_probe_false_before_load`: with IVG_DISABLE_ARNO=1, `arno_available(conn)` returns False
  - `test_load_so_and_probe_true`: copy `.so` bytes into container via `%Stream.FileBinary`,
    call `ArnoAccel.Load("/tmp/libarno_tcp.so")`, clear probe cache, assert `arno_available(conn)` True
  - `test_detect_arno_returns_true`: `IRISGraphStore._detect_arno()` True after load,
    `_arno_capabilities["rust_callout"]` True
  - `test_capabilities_shape`: `NKGAccel.Capabilities()` JSON has keys: `version`, `rust_callout`,
    `bfs`, `algorithms`, `rust_algorithms`

### Implementation for US1

- [ ] T011 [US1] Run E2E phase gate: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_arno_deploy.py::TestArnoDeployPath -x` — must PASS

**Checkpoint**: Deploy path exercised. probe before/after confirmed. ✓

---

## Phase 4: US2 — Algorithm paths via loaded Arno

**Goal**: Each algorithm executes through the Arno fast-path, not ObjectScript fallback.

### Tests for US2 (write FIRST — add to `test_arno_deploy.py`)

- [ ] T012 [US2] Write `TestArnoAlgorithmPaths` in `tests/integration/test_arno_deploy.py`
  - `test_bfs_via_arno`: create 5-node chain, `engine.execute_bfs("node_0", max_hops=2)`, assert
    result non-empty and `_arno_available` True on engine store
  - `test_ppr_via_arno`: `engine.execute_ppr(["node_0"])`, assert JSON result has `"id"` keys
  - `test_pagerank_via_arno`: `engine.execute_pagerank()`, assert non-empty list
  - `test_wcc_via_arno`: `engine.execute_wcc()`, assert result has `"component"` keys
  - `test_cdlp_via_arno`: `engine.execute_cdlp()`, assert non-empty result

- [ ] T013 [US2] Run E2E phase gate: `pytest tests/integration/test_arno_deploy.py::TestArnoAlgorithmPaths -x` — must PASS

**Checkpoint**: All algorithm fast-paths covered. ✓

---

## Phase 5: US3 — BuildNKGRust path in sync()

**Goal**: `sync()` uses Rust build path when arno loaded; uses ObjectScript when disabled.

### Tests for US3 (write FIRST — add to `test_arno_deploy.py`)

- [ ] T014 [US3] Write `TestBuildNKGRustPath` in `tests/integration/test_arno_deploy.py`
  - `test_sync_uses_rust_path_when_arno_loaded`: call `engine.sync()` on populated engine,
    assert returns True; call `NKGAccelLoader.IsLoaded()` via classMethodValue, assert True
  - `test_sync_falls_back_to_objectscript_when_disabled`: set `IVG_DISABLE_ARNO=1`,
    reset `engine._store._arno_available = None`, call `engine.sync()`, assert returns True
    (ObjectScript path still succeeds), then unset env var

- [ ] T015 [US3] Run E2E phase gate: `pytest tests/integration/test_arno_deploy.py::TestBuildNKGRustPath -x` — must PASS

**Checkpoint**: Both sync branches tested. ✓

---

## Phase 6: US4 — Graceful fallback

**Goal**: IVG_DISABLE_ARNO=1 makes each algorithm fall back without exception.

### Tests for US4 (write FIRST — add to `test_arno_deploy.py`)

- [ ] T016 [US4] Write `TestArnoGracefulFallback` in `tests/integration/test_arno_deploy.py`
  - `test_bfs_fallback_no_exception`: IVG_DISABLE_ARNO=1, `engine.execute_bfs("node_0")`, no raise
  - `test_ppr_fallback_no_exception`: IVG_DISABLE_ARNO=1, `engine.execute_ppr(["node_0"])`, no raise
  - `test_pagerank_fallback_no_exception`: IVG_DISABLE_ARNO=1, `engine.execute_pagerank()`, no raise
  - `test_wcc_fallback_no_exception`: IVG_DISABLE_ARNO=1, `engine.execute_wcc()`, no raise

- [ ] T017 [US4] Run E2E phase gate: `pytest tests/integration/test_arno_deploy.py::TestArnoGracefulFallback -x` — must PASS

**Checkpoint**: Fallback path verified for all algorithms. ✓

---

## Phase 7: US5 — Adjacency helpers

**Goal**: `build_kg_adjacency_json` and `build_kg_adjacency_chunked` produce parseable output.

### Tests for US5 (write FIRST)

- [ ] T018 [US5] Write `tests/integration/test_arno_adjacency_helpers.py` — `TestArnoBridgeAdjacency` class
  - `test_build_kg_adjacency_json_parseable`: on 10-node graph, `build_kg_adjacency_json(conn)`,
    assert `json.loads(result)` has `"nodes"` (list) and `"edges"` (list), both non-empty
  - `test_build_kg_adjacency_chunked_returns_nodelist`: `build_kg_adjacency_chunked(conn)`,
    assert returned `(idx_to_node, edge_count)` with `len(idx_to_node) >= 10`
  - `test_serverside_path_matches_native_api`: call both paths, assert node counts match
    (within 10% — some path divergence on isolated nodes is acceptable)

- [ ] T019 [US5] Run E2E phase gate: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_arno_adjacency_helpers.py -x` — must PASS

**Checkpoint**: Both adjacency helpers tested against real graph. ✓

---

## Phase 8: Polish

- [ ] T020 Run full integration suite: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/ -x -q` — 0 new failures
- [ ] T021 Run full unit suite: `pytest tests/unit/ -x -q` — 0 new failures
- [ ] T022 Update `CHANGELOG.md` — add v2.12.0 entry: "spec 208: Arno deployment flow + codepath tests"
- [ ] T023 Bump `pyproject.toml` version to `2.12.0`
- [ ] T024 Run `markdownlint-cli2 --fix CHANGELOG.md && prettier --write CHANGELOG.md`

---

## Dependencies

```text
Phase 1 → Phase 2 → Phase 3 (US1) → Phase 4 (US2) → Phase 5 (US3) → Phase 6 (US4)
Phase 2 → Phase 7 (US5, independent)
All phases → Phase 8
```

US5 can run in parallel with US2–US4 after Phase 2.

## Parallel opportunities

- T003, T004, T005, T008, T009 (Phase 1–2 reads) — fully parallel
- T016–T017 (US4) run independent of US3 ordering
- T018–T019 (US5) fully parallel to US2–US4

## Notes

- US1 T010 inline load logic mirrors `scripts/enterprise-container.sh tcp-load-arno`
  (stream `.so` bytes via `%Stream.FileBinary`), not a subprocess call to the script.
- IVG_DISABLE_ARNO env var must be unset after each fallback test (use `monkeypatch.setenv`).
- `_arno_available` must be reset to `None` on the store to re-trigger `_detect_arno()`.

Total tasks: 24 | US1: 2 | US2: 2 | US3: 2 | US4: 2 | US5: 2 | Foundational: 4 | Polish: 5 | Setup: 5
