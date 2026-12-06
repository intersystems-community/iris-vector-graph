# Tasks: GraphStore Protocol — Spec 156

**Input**: Design documents from `/specs/156-graphstore-protocol/`  
**Spec**: `specs/156-graphstore-protocol/spec.md`  
**Plan**: `specs/156-graphstore-protocol/plan.md`  
**Contract**: `specs/156-graphstore-protocol/contracts/graph_store_protocol.py`

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies on current tasks)
- **[Story]**: Which user story from spec.md (US1–US9)
- Tests are included per Constitution Principle III (test-first, non-negotiable)

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Create files, directories, and package structure. Unblocks all implementation.

- [x] T001 Create `iris_vector_graph/stores/` package directory with `iris_vector_graph/stores/__init__.py`
- [x] T002 Create empty `iris_vector_graph/store_protocol.py` (stub — filled in Phase 2)
- [x] T003 Verify container name in `docker-compose.yml` is `iris_vector_graph` before writing any test fixture
- [x] T004 Verify `IRISContainer.attach("iris_vector_graph")` resolves in `tests/conftest.py` pattern

**Checkpoint**: Package structure ready; no test can fail due to missing directories.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: `GraphStore` protocol definition + `MockGraphStore` must exist before any store or engine work can begin. Constitution Principle III: tests written first, must fail before implementation.

**⚠️ CRITICAL**: Phases 3–8 cannot begin until T005–T012 are complete.

- [x] T005 Implement `GraphStore` Protocol (25 methods) in `iris_vector_graph/store_protocol.py` — copy verbatim from `specs/156-graphstore-protocol/contracts/graph_store_protocol.py`
- [x] T006 Add `GraphStore` and `IRISGraphStore` to exports in `iris_vector_graph/stores/__init__.py`
- [x] T007 [P] Write `MockGraphStore` (all 25 methods, call recording, fixture return values) in `tests/unit/test_store_protocol.py` — see `specs/156-graphstore-protocol/quickstart.md` for reference implementation
- [x] T008 [P] Write routing unit test stubs for US1–US5 in `tests/unit/test_store_protocol.py`: `test_bfs_routes_to_store`, `test_sql_routes_to_store`, `test_ppr_routes_to_store`, `test_wcc_routes_to_store`, `test_subgraph_routes_to_store` — assert `store.called_methods` contains the expected method; all must FAIL before engine delegation is wired
- [x] T009 [P] Write temporal routing unit test stubs for US7–US8 in `tests/unit/test_store_protocol.py`: `test_temporal_write_routes_to_store`, `test_temporal_window_routes_to_store` — must FAIL before engine delegation is wired
- [x] T010 Write `IRISGraphStore` skeleton (class declaration + `__init__(self, conn)` + all 25 method stubs raising `NotImplementedError`) in `iris_vector_graph/stores/iris_sql_store.py`
- [x] T011 Verify `isinstance(MockGraphStore(), GraphStore)` is `True` in a smoke test — add assertion to `test_store_protocol.py`
- [x] T012 Confirm `SKIP_IRIS_TESTS` defaults to `"false"` in `tests/e2e/test_store_injection_e2e.py` and `tests/e2e/test_temporal_store_e2e.py` (create files with header/skip guard only)

**Checkpoint**: Protocol defined, MockGraphStore passes isinstance check, all routing stubs exist and FAIL (NotImplementedError from engine or store). Phase 3 can begin.

---

## Phase 3: US1 — Existing Behavior Unchanged (P0)

**Goal**: `IRISGraphEngine(conn)` with no `store=` argument behaves identically to v1.92.2. All 1,827 passing tests continue to pass. This is the zero-regression gate.

**Independent Test**: Run full test suite — pass count must be ≥ 1,827 with 0 new failures.

- [x] T013 [US1] Add `store: Optional[GraphStore] = None` parameter to `IRISGraphEngine.__init__` in `iris_vector_graph/engine.py`
- [x] T014 [US1] Add `self._store = store or IRISGraphStore(conn)` to `IRISGraphEngine.__init__` — import `IRISGraphStore` from `iris_vector_graph.stores`
- [x] T015 [US1] Run full test suite: `pytest tests/ --tb=short -q` — must pass with 0 new failures; record baseline count

**Checkpoint**: Engine accepts `store=` param. Default behavior identical to before. Full suite green.

---

## Phase 4: US2 — Store Can Be Injected at Init (P1)

**Goal**: `IRISGraphEngine(conn, store=MockGraphStore())` works; engine routes `execute_cypher` dispatches to the injected store's methods.

**Independent Test**: `test_bfs_routes_to_store` passes — `store.called_methods == ["execute_bfs"]` after a variable-length path query.

- [x] T016 [US2] Extract `_execute_var_length_cypher()` BFS branch into `_route_var_length(parsed, params)` in `iris_vector_graph/engine.py` — calls `self._store.execute_bfs(...)` for standard BFS
- [x] T017 [US2] Wire `execute_cypher()` to call `_route_var_length()` when `parsed.var_length_paths` is set — replacing current inline dispatch
- [x] T018 [US2] Wire `execute_cypher()` to call `self._store.execute_sql(sql, params)` for standard MATCH/non-traversal queries when `capabilities()["native_sql"] = True`
- [x] T019 [US2] Wire `execute_cypher()` to call `self._store.execute_transaction(stmts, params_list)` for transactional Cypher mutations
- [x] T020 [US2] Wire `execute_cypher()` to call `self._store.query_nodes(label_filter, property_filters, return_properties, limit)` for MATCH patterns when `capabilities()["native_sql"] = False`
 - [x] T021 [US2] Wire `ivg.vector.search` procedure call to `self._store.execute_knn_vec(vec, k, label_filter)` in `_try_system_procedure()`
- [x] T022 [US2] Cache `self._store_capabilities = self._store.capabilities()` at init; use in routing decisions
- [x] T022a [US2] Wire `_route_var_length()` to call `self._store.get_nodes(node_ids, return_properties)` for property projection after BFS/PPR result when query projects node properties (FR-021) — in `iris_vector_graph/engine.py`

**Checkpoint**: `test_bfs_routes_to_store` and `test_sql_routes_to_store` pass. All existing tests still pass (regression check).

---

## Phase 5: US3 — IRISGraphStore Passes All Traversal Tests (P1)

**Goal**: `IRISGraphStore` fully implements all 25 protocol methods with behavior identical to the current engine. All existing e2e traversal tests pass with `store=IRISGraphStore(conn)` explicitly constructed.

**Independent Test**: `pytest tests/e2e/test_cypher_vl_path_bfs.py tests/e2e/test_cypher_sprints_e2e.py tests/e2e/test_cypher_gaps_e2e.py` — all pass.

### Traversal Methods (from `_execute_var_length_cypher`, `_execute_shortest_path_cypher`, `_execute_weighted_shortest_path`)

- [x] T023 [US3] Implement `IRISGraphStore.execute_bfs(source_id, predicates, max_hops, direction, max_results)` in `iris_vector_graph/stores/iris_sql_store.py` — extract from `_execute_var_length_cypher()` BFS branch including `_detect_arno()` / `_arno_call()` acceleration
- [x] T024 [US3] Implement `IRISGraphStore.execute_shortest_path(src, tgt, preds, hops, dir, find_all)` — extract from `_execute_shortest_path_cypher()`
- [x] T025 [US3] Implement `IRISGraphStore.execute_weighted_shortest_path(src, tgt, prop, hops)` — extract from `_execute_weighted_shortest_path()`

### Analytics Methods

- [x] T026 [P] [US3] Implement `IRISGraphStore.execute_ppr(seeds, damping, max_iter)` — extract from `kg_PERSONALIZED_PAGERANK()`
- [x] T027 [P] [US3] Implement `IRISGraphStore.execute_pagerank(damping, max_iter)` — extract from `kg_PAGERANK()`
- [x] T028 [P] [US3] Implement `IRISGraphStore.execute_wcc()` — extract from `kg_WCC()`
- [x] T029 [P] [US3] Implement `IRISGraphStore.execute_cdlp(max_iter)` — extract from `kg_CDLP()`
- [x] T030 [P] [US3] Implement `IRISGraphStore.execute_subgraph(seeds, hops, types, max_nodes)` — extract from `kg_SUBGRAPH()`
- [x] T031 [P] [US3] Implement `IRISGraphStore.execute_knn_vec(vec, k, label)` — extract from `kg_KNN_VEC()`

### SQL Execution Methods

- [x] T032 [US3] Implement `IRISGraphStore.execute_sql(sql, params, read_only)` — extract cursor.execute path from `_execute_parsed()`
- [x] T033 [US3] Implement `IRISGraphStore.execute_transaction(stmts, params_list)` — extract START TRANSACTION path from `_execute_parsed()`

### Node/Edge Read Methods

- [x] T034 [P] [US3] Implement `IRISGraphStore.get_nodes(ids, properties)` — consolidate from `get_node_properties()`, `get_nodes()`, and `rdf_labels` join
- [x] T035 [P] [US3] Implement `IRISGraphStore.get_node_labels(ids)` — extract from `rdf_labels` join in `get_nodes()`
- [x] T036 [P] [US3] Implement `IRISGraphStore.query_nodes(label, filters, return_props, limit)` — SQL against `rdf_labels` + `rdf_props` for label+equality-filter patterns

### Mutation Methods

- [x] T037 [P] [US3] Implement `IRISGraphStore.write_nodes(nodes)` — consolidate from `create_node()` + rdf_labels + rdf_props writes
- [x] T038 [P] [US3] Implement `IRISGraphStore.write_edges(edges)` — consolidate from `create_edge()` + `^KG("out"/"in")` sync (spec 048 pattern)
- [x] T039 [P] [US3] Implement `IRISGraphStore.delete_nodes(ids)` — extract from `delete_node()`
- [x] T040 [P] [US3] Implement `IRISGraphStore.delete_edges(edges)` — extract from `delete_edge()`

### Private Helpers (move from engine to IRISGraphStore)

- [x] T041 [US3] Move `_detect_arno()`, `_arno_call()`, `_iris_obj()` from `engine.py` to `iris_sql_store.py` — these are IRISGraphStore-internal
- [x] T042 [US3] Move `_khop_fallback()`, `_kg_KNN_VEC_python_optimized()`, `_kg_KNN_VEC_client_side()`, `_kg_PERSONALIZED_PAGERANK_python_fallback()` to `iris_sql_store.py`

### Capabilities

- [x] T043 [US3] Implement `IRISGraphStore.capabilities()` — return all-True dict; call `_detect_arno()` and set `"bfs_arno": True/False` for observability
- [x] T044 [US3] Wire `IRISGraphStore` analytics routing: `kg_PERSONALIZED_PAGERANK()`, `kg_WCC()`, `kg_CDLP()`, `kg_PAGERANK()` on `IRISGraphEngine` delegate to `self._store.execute_ppr()` etc. — check `capabilities()` for fallback
- [x] T045 [US3] Wire `engine.create_node()`, `engine.bulk_create_nodes()`, `engine.create_edge()`, `engine.bulk_create_edges()` to delegate to `self._store.write_nodes()` / `self._store.write_edges()` in `iris_vector_graph/engine.py` (FR-022)
- [x] T046 [US3] Run e2e traversal gate: `pytest tests/e2e/test_cypher_vl_path_bfs.py tests/e2e/test_cypher_sprints_e2e.py tests/e2e/test_cypher_gaps_e2e.py -v`

**Checkpoint**: IRISGraphStore fully implemented. All traversal/analytics e2e tests pass. test_ppr_routes_to_store, test_wcc_routes_to_store, test_subgraph_routes_to_store unit tests pass.

---

## Phase 6: US4 — Capabilities() Drives Routing Fallback (P2)

**Goal**: A store with `capabilities()["ppr"] = False` causes engine to use Python PPR fallback. A store with `capabilities()["native_sql"] = False` causes engine to use `query_nodes()` instead of `execute_sql()`.

**Independent Test**: `test_capabilities_fallback_ppr` and `test_capabilities_fallback_sql` pass with `MockLimitedStore`.

- [x] T047 [US4] Implement capabilities fallback logic in `IRISGraphEngine` analytics methods: if `self._store_capabilities.get("ppr") = False`, call `_kg_PERSONALIZED_PAGERANK_python_fallback()` instead of `self._store.execute_ppr()`
- [x] T048 [US4] Implement capabilities fallback for `wcc`, `cdlp`, `pagerank` — same pattern as T047
- [x] T049 [US4] Write `test_capabilities_fallback_ppr` unit test in `tests/unit/test_store_protocol.py`: `MockLimitedStore(capabilities={"ppr": False})` → verify Python fallback invoked, not `store.execute_ppr()`
- [x] T050 [US4] Write `test_capabilities_fallback_sql` unit test: store with `{"native_sql": False}` → verify `query_nodes()` called for `MATCH (n:Gene) RETURN n.node_id`, not `execute_sql()`

**Checkpoint**: Routing respects capabilities. Non-SQL stores work for basic MATCH patterns.

---

## Phase 7: US5 — MockGraphStore Enables Pure Unit Tests (P2)

**Goal**: Engine routing logic fully unit-testable via `MockGraphStore` — no live IRIS needed for testing routing decisions.

**Independent Test**: All routing unit tests pass in < 1 second with `MagicMock()` as conn.

- [x] T051 [P] [US5] Write `test_bfs_routes_to_store` unit test in `tests/unit/test_store_protocol.py` — verify `source_id`, `max_hops`, `predicates` forwarded correctly
- [x] T052 [P] [US5] Write `test_sql_routes_to_store` — verify standard MATCH generates `execute_sql()` call with translated SQL
- [x] T053 [P] [US5] Write `test_ppr_routes_to_store` — verify `kg_PERSONALIZED_PAGERANK()` delegates to `store.execute_ppr()`
- [x] T054 [P] [US5] Write `test_wcc_routes_to_store` — verify `kg_WCC()` delegates to `store.execute_wcc()`
- [x] T055 [P] [US5] Write `test_subgraph_routes_to_store` — verify `kg_SUBGRAPH()` delegates to `store.execute_subgraph()`
- [x] T056 [P] [US5] Write `test_shortest_path_routes_to_store` — verify shortestPath Cypher calls `store.execute_shortest_path()`
- [x] T057 [P] [US5] Write `test_knn_vec_routes_to_store` — verify `ivg.vector.search` procedure routes to `store.execute_knn_vec()`
- [x] T058 [US5] Validate all T051–T057 run in < 1s total: `pytest tests/unit/test_store_protocol.py -v --tb=short`

**Checkpoint**: 7 routing unit tests pass without live IRIS. Coverage confirms engine routing paths are exercised.

---

## Phase 8: US7+US8 — Temporal Write/Read Routes to Store (P1)

**Goal**: `engine.create_edge_temporal()` → `store.write_temporal_edge()`; `engine.get_edges_in_window()` → `store.execute_temporal_window_query()`. No temporal operation bypasses the store.

**Independent Test**: `test_temporal_write_routes_to_store` and `test_temporal_window_routes_to_store` pass.

### Temporal Methods in IRISGraphStore

- [x] T059 [US7] Implement `IRISGraphStore.write_temporal_edge(src, pred, tgt, ts, w, attrs, upsert)` in `iris_sql_store.py` — extract from `create_edge_temporal()` ObjectScript TemporalIndex.Insert path
- [x] T060 [US7] Implement `IRISGraphStore.bulk_write_temporal_edges(edges, upsert)` — extract from `bulk_create_edges_temporal()`
- [x] T061 [US8] Implement `IRISGraphStore.execute_temporal_window_query(src, pred, start, end, dir)` — extract from `get_edges_in_window()` ObjectScript TemporalIndex.QueryWindow path (includes Bug I fix: `.get("w", 1.0)` fallback)
- [x] T062 [US8] Implement `IRISGraphStore.execute_temporal_cypher(src, preds, start, end, dir, hops)` — extract temporal branch from `_execute_var_length_cypher()` (spec 039 translator output)
- [x] T063 [US8] Implement `IRISGraphStore.get_temporal_aggregate(src, pred, metric, start, end)` — extract from `get_temporal_aggregate()` direct `^KG("tagg")` read

### Engine Delegation for Temporal

- [x] T064 [US7] Wire `engine.create_edge_temporal()` to delegate to `self._store.write_temporal_edge()` in `iris_vector_graph/engine.py`
- [x] T065 [US7] Wire `engine.bulk_create_edges_temporal()` to delegate to `self._store.bulk_write_temporal_edges()`
- [x] T066 [US8] Wire `engine.get_edges_in_window()` to delegate to `self._store.execute_temporal_window_query()`
- [x] T067 [US8] Wire `engine.get_temporal_aggregate()` to delegate to `self._store.get_temporal_aggregate()`
- [x] T068 [US8] Wire temporal Cypher routing in `_route_var_length()` — when `vl.get("temporal_window")` is set, call `self._store.execute_temporal_cypher()`

### Unit Tests

- [x] T069 [P] [US7] Write `test_temporal_write_routes_to_store` in `tests/unit/test_store_protocol.py` — verify `timestamp`, `weight` forwarded correctly
- [x] T070 [P] [US8] Write `test_temporal_window_routes_to_store` — verify `ts_start`, `ts_end` forwarded correctly

**Checkpoint**: T069 and T070 pass. Temporal operations go through store protocol.

---

## Phase 9: End-to-End Tests (IRIS — Constitution Principle IV, Non-Optional)

**Purpose**: Validate all user stories against the live `iris_vector_graph` IRIS container.

**Container**: `iris_vector_graph` — verified from `docker-compose.yml`.  
**Attachment**: `IRISContainer.attach("iris_vector_graph").get_exposed_port(1972)` — no hardcoded ports.

- [x] T071 [US1] e2e: `pytest tests/ -q` — all 1,827+ tests pass with default `IRISGraphStore` — write result to `tests/e2e/test_store_injection_e2e.py::test_existing_behavior_unchanged`
- [x] T072 [US2] e2e: `IRISGraphEngine(conn, store=IRISGraphStore(conn))` explicit injection — all traversal queries return correct results — `tests/e2e/test_store_injection_e2e.py::test_explicit_irissqlstore_injection`
- [x] T073 [US3] e2e: `pytest tests/e2e/test_cypher_vl_path_bfs.py tests/e2e/test_cypher_sprints_e2e.py tests/e2e/test_cypher_gaps_e2e.py` pass with `store=IRISGraphStore(conn)` — add assertion in `test_store_injection_e2e.py`
- [x] T074 [US7] e2e: `engine.create_edge_temporal()` → persists in live IRIS; `engine.get_edges_in_window()` retrieves it — `tests/e2e/test_temporal_store_e2e.py::test_temporal_write_read_roundtrip`
- [x] T075 [US9] e2e: Temporal Cypher with `ts_start`/`ts_end` on var-length path routes correctly — `tests/e2e/test_temporal_store_e2e.py::test_temporal_cypher_routing`

**Checkpoint**: All acceptance scenarios from spec.md pass against live IRIS. Full test suite ≥ 1,827 pass, 0 new failures.

---

## Phase 10: Polish & Cross-Cutting Concerns

- [x] T076 [P] Update `iris_vector_graph/__init__.py` to export `GraphStore` and `IRISGraphStore`
- [x] T077 [P] Update `AGENTS.md` Recent Changes with final implementation details (method count, files changed)
- [x] T078 Add `GraphStore` Protocol entry to `iris_vector_graph/store_protocol.py` module docstring describing the 6 method groups
- [x] T079 [P] Remove dead code from `engine.py`: inline `_detect_arno()` / `_arno_call()` references that have moved to `IRISGraphStore`
- [x] T080 [P] Run `ruff check iris_vector_graph/` and `ruff check tests/` — fix any new lint errors introduced by extraction
- [x] T081 Run full coverage measurement: `pytest tests/unit/ tests/e2e/ tests/integration/ --cov=iris_vector_graph --cov-report=term` — confirm engine.py coverage does not drop below 74%
- [x] T082 Run `pytest tests/ -q` final gate — record final pass count, confirm 0 new failures vs. T015 baseline

---

## Dependencies & Execution Order

### Phase Dependencies

```
Phase 1 (Setup)           → no dependencies, start immediately
Phase 2 (Foundational)    → requires Phase 1
Phase 3 (US1)             → requires Phase 2 (T005–T012)
Phase 4 (US2)             → requires Phase 3 (T013–T015): store= param must exist
Phase 5 (US3)             → requires Phase 4 (T016–T022): routing wired before IRISGraphStore fills it
Phase 6 (US4)             → requires Phase 5 (T043): capabilities() method must exist
Phase 7 (US5)             → requires Phase 4 (T016–T022): routing must exist to unit-test
Phase 8 (US7+US8)         → requires Phase 5 (T023–T045): IRISGraphStore temporal methods
Phase 9 (E2E)             → requires Phase 5 + Phase 8: full implementation before live tests
Phase 10 (Polish)         → requires Phase 9: no cleanup before all tests pass
```

### User Story Dependencies

| Story | Depends On | Can Parallel With |
|-------|-----------|------------------|
| US1 (Phase 3) | Phase 2 done | — |
| US2 (Phase 4) | US1 (store= param) | — |
| US3 (Phase 5) | US2 (routing wired) | US4 preparation |
| US4 (Phase 6) | US3 (capabilities() impl) | US5, US7+US8 |
| US5 (Phase 7) | US2 (routing wired) | US3, US4 |
| US7+US8 (Phase 8) | US3 (IRISGraphStore exists) | US4, US5 |

### Within Each Phase: Task Order

- T005 (protocol) before T010 (skeleton) before T023–T043 (implementations)
- T016–T021 (engine routing) before T023–T043 (IRISGraphStore methods): routing must exist for tests to verify delegation
- T041–T042 (move private helpers) before T023–T031 (methods that use them)

---

## Parallel Execution Examples

### Phase 5 (US3) — Maximum Parallelism

```bash
# Launch analytics methods in parallel (all different files, no dependencies):
T026 execute_ppr      iris_sql_store.py
T027 execute_pagerank iris_sql_store.py
T028 execute_wcc      iris_sql_store.py
T029 execute_cdlp     iris_sql_store.py
T030 execute_subgraph iris_sql_store.py
T031 execute_knn_vec  iris_sql_store.py

# Launch node/edge methods in parallel:
T034 get_nodes        iris_sql_store.py
T035 get_node_labels  iris_sql_store.py
T036 query_nodes      iris_sql_store.py
T037 write_nodes      iris_sql_store.py
T038 write_edges      iris_sql_store.py
T039 delete_nodes     iris_sql_store.py
T040 delete_edges     iris_sql_store.py
```

### Phase 7 (US5) — All Tests in Parallel

```bash
T051 test_bfs_routes_to_store
T052 test_sql_routes_to_store
T053 test_ppr_routes_to_store
T054 test_wcc_routes_to_store
T055 test_subgraph_routes_to_store
T056 test_shortest_path_routes_to_store
T057 test_knn_vec_routes_to_store
```

---

## Implementation Strategy

### MVP (Phase 1–5 + Phase 9 T071)

1. **Phase 1**: Create package structure (T001–T004) — 15 min
2. **Phase 2**: Protocol + MockGraphStore + stubs (T005–T012) — 1 hour
3. **Phase 3**: Engine accepts store= param, default behavior preserved (T013–T015) — 30 min
4. **Phase 4**: Engine routing wired (T016–T022) — 2 hours
5. **Phase 5**: IRISGraphStore fully implemented (T023–T045) — 4 hours
6. **Phase 9 T071**: Full suite still passes — gate before proceeding

**MVP deliverable**: `IRISGraphEngine(conn, store=ArnoFjallStore(...))` injectable, `IRISGraphStore` extracted, 0 regressions.

### Full Delivery (All Phases)

Add Phase 6 (capabilities fallback), Phase 7 (unit tests), Phase 8 (temporal), Phase 9 (full e2e), Phase 10 (polish).

---

## Notes

- **T041–T042 are blocking**: `_detect_arno`, `_arno_call`, `_iris_obj` must move before analytics methods in IRISGraphStore can function
- **T015 baseline count** must be recorded before any engine changes — regressions are caught by comparing final count to baseline
- **`query_nodes()` Phase 1 scope**: Only label filter + equality property filters. Complex predicates (range, regex, NOT) use `execute_sql()` fallback in IRISGraphStore — document this limitation in the method's inline comment
- **Bug I fix** (`get_edges_in_window` `KeyError "w"`) already shipped in v1.92.1 — T061 should preserve the `.get("w", 1.0)` fix when extracting to IRISGraphStore
