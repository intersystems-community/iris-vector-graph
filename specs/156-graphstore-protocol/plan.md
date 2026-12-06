# Implementation Plan: GraphStore Protocol (Spec 156)

**Branch**: `156-graphstore-protocol` | **Date**: 2026-05-15 | **Spec**: `specs/156-graphstore-protocol/spec.md`  
**Input**: Feature specification from `/specs/156-graphstore-protocol/spec.md`

---

## Summary

Extract a `GraphStore` Protocol (25 methods) from `IRISGraphEngine`, implemented by `IRISGraphStore` with zero behavior change. The engine becomes a router: Cypher parsing + translation unchanged; all graph reads/writes/traversal/analytics/temporal dispatch to the injected store. Enables `ArnoFjallStore` and `ArnoGlobalsStore` as alternative backends without touching the engine.

**Technical approach**: Pure Python refactor. No new dependencies. `IRISGraphStore` extracts existing behavior verbatim — arno acceleration (`_detect_arno`/`_arno_call`) stays inside `IRISGraphStore.execute_bfs()` as an internal optimization. The engine retains `self.conn` for non-store operations (schema init, embed_nodes, import_rdf, snapshots).

---

## Technical Context

**Language/Version**: Python 3.11  
**Primary Dependencies**: `intersystems-irispython`, `iris-devtester` (test only) — no new deps  
**Storage**: Dual: IRIS SQL tables (`Graph_KG.*`) + ObjectScript globals (`^KG`, `^NKG`) — both encapsulated inside `IRISGraphStore`  
**Testing**: pytest — unit (mocked store), e2e (live `iris_vector_graph` container via iris-devtester)  
**Target Platform**: Python library, runs inside IRIS containers or externally via irispython  
**Performance Goals**: Store dispatch overhead < 0.1ms per `execute_cypher()` call (method lookup + capabilities dict, no I/O)  
**Constraints**: Zero breaking changes to `IRISGraphEngine` public API; all 1,827 currently-passing tests must pass unchanged  
**Scale/Scope**: 165 public methods on `IRISGraphEngine`; ~6,965 lines engine.py; 25 protocol methods to extract; ~300–400 lines of targeted refactoring

---

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

**Principle I (Library-First)**: ✅ Pure library refactor. No application-specific workarounds.

**Principle II (Compatibility-First)**: ✅ Zero public API changes. `IRISGraphEngine(conn)` continues to work identically. `store=` is an additive optional parameter.

**Principle III (Test-First)**: ✅ Plan includes test-first phases. `MockGraphStore` written before extraction; `IRISGraphStore` unit tests written before engine delegation is wired.

**Principle IV (IRIS e2e)**: ✅
- [ ] Container: `iris_vector_graph` via `IRISContainer.attach("iris_vector_graph")` — verified from `docker-compose.yml`
- [ ] E2E phase: non-optional Phase 5 in task plan covers US1 (all existing tests pass), US3 (IRISGraphStore e2e), US7–US9 (temporal routing e2e)
- [ ] `SKIP_IRIS_TESTS` defaults to `"false"` in all new test files
- [ ] No hardcoded ports — all via `IRISContainer.attach(...).get_exposed_port(1972)`

**Principle V (Simplicity)**: ✅ `IRISGraphStore` is a direct extraction — no new abstractions beyond the protocol itself. The protocol is justified: it enables `ArnoFjallStore`/`ArnoGlobalsStore` (concrete requirement from arno integration).

**Principle VI (Grounding)**: ✅ Container name `iris_vector_graph` verified from `docker-compose.yml`. Schema prefix `Graph_KG` verified from `iris_vector_graph/engine.py`.

**Complexity Tracking**: No violations requiring justification.

---

## Project Structure

### Documentation (this feature)

```text
specs/156-graphstore-protocol/
├── plan.md              ← this file
├── research.md          ← Phase 0 output
├── data-model.md        ← Phase 1 output
├── quickstart.md        ← Phase 1 output
├── contracts/
│   └── graph_store_protocol.py   ← canonical protocol definition
└── tasks.md             ← Phase 2 output (/speckit.tasks)
```

### Source Code

```text
iris_vector_graph/
├── store_protocol.py            ← NEW: GraphStore Protocol (25 methods)
├── stores/
│   ├── __init__.py              ← NEW: exports IRISGraphStore, GraphStore
│   └── iris_sql_store.py        ← NEW: IRISGraphStore extracted from engine.py
├── engine.py                    ← MODIFY: add store= param, delegate 25 methods
└── __init__.py                  ← MODIFY: export GraphStore, IRISGraphStore

tests/
├── unit/
│   ├── test_store_protocol.py   ← NEW: MockGraphStore, routing unit tests (US2/US5/US7/US8)
│   └── test_iris_sql_store.py   ← NEW: IRISGraphStore mocked-cursor unit tests
└── e2e/
    ├── test_store_injection_e2e.py    ← NEW: US1/US3 live IRIS
    └── test_temporal_store_e2e.py     ← NEW: US9 temporal Cypher routing
```

**Structure Decision**: Single-project layout. New files are additive. `engine.py` modifications are surgical — one new parameter, ~25 delegation calls replacing inline logic.

---

## Implementation Phases

### Phase 1 — Protocol Definition (P0 gate)

Write `store_protocol.py` as the canonical source of truth. 25 methods across 6 groups:

| Group | Methods | Count |
|-------|---------|-------|
| Node/edge reads | `get_nodes`, `get_node_labels`, `query_nodes` | 3 |
| Mutations | `write_nodes`, `write_edges`, `delete_nodes`, `delete_edges` | 4 |
| SQL passthrough | `execute_sql`, `execute_transaction` | 2 |
| Traversal | `execute_bfs`, `execute_shortest_path`, `execute_weighted_shortest_path` | 3 |
| Analytics | `execute_ppr`, `execute_pagerank`, `execute_wcc`, `execute_cdlp`, `execute_subgraph`, `execute_knn_vec` | 6 |
| Temporal | `write_temporal_edge`, `bulk_write_temporal_edges`, `execute_temporal_window_query`, `execute_temporal_cypher`, `get_temporal_aggregate` | 5 |
| Lifecycle | `capabilities`, `close` | 2 |

**Test-first**: `MockGraphStore` implementing all 25 methods with call recording. Written before `IRISGraphStore`. Validates the protocol surface is complete and all routing unit tests pass against the mock.

### Phase 2 — IRISGraphStore Extraction

Extract from `engine.py` into `stores/iris_sql_store.py`. Exact mapping:

| Protocol method | Source in engine.py |
|----------------|-------------------|
| `get_nodes(ids, props)` | `get_node_properties()` + `get_node_name()` + `get_nodes()` consolidated |
| `get_node_labels(ids)` | inline from `get_nodes()` join on `rdf_labels` |
| `query_nodes(label, props, limit)` | SQL translator output for simple MATCH patterns |
| `write_nodes(nodes)` | `create_node()` + `bulk_create_nodes()` + rdf_labels + rdf_props writes |
| `write_edges(edges)` | `create_edge()` + `bulk_create_edges()` + `^KG("out"/"in")` sync (spec 048) |
| `delete_nodes(ids)` | `delete_node()` |
| `delete_edges(edges)` | `delete_edge()` |
| `execute_sql(sql, params)` | `cursor.execute()` direct path in `_execute_parsed()` |
| `execute_transaction(stmts, params)` | transactional path in `_execute_parsed()` |
| `execute_bfs(...)` | `_execute_var_length_cypher()` BFS branch + `_detect_arno()` / `_arno_call()` retained |
| `execute_shortest_path(...)` | `_execute_shortest_path_cypher()` |
| `execute_weighted_shortest_path(...)` | `_execute_weighted_shortest_path()` |
| `execute_ppr(...)` | `kg_PERSONALIZED_PAGERANK()` |
| `execute_pagerank(...)` | `kg_PAGERANK()` |
| `execute_wcc()` | `kg_WCC()` |
| `execute_cdlp(max_iter)` | `kg_CDLP()` |
| `execute_subgraph(...)` | `kg_SUBGRAPH()` |
| `execute_knn_vec(vec, k, label)` | `kg_KNN_VEC()` |
| `write_temporal_edge(...)` | `create_edge_temporal()` |
| `bulk_write_temporal_edges(edges)` | `bulk_create_edges_temporal()` |
| `execute_temporal_window_query(...)` | `get_edges_in_window()` |
| `execute_temporal_cypher(...)` | `_execute_var_length_cypher()` temporal branch (spec 039) |
| `get_temporal_aggregate(...)` | `get_temporal_aggregate()` |
| `capabilities()` | return all-True dict + `_detect_arno()` state |
| `close()` | no-op (conn lifecycle external) |

**Private helpers that move with `IRISGraphStore`**: `_detect_arno`, `_arno_call`, `_iris_obj`, `_khop_fallback`, `_kg_KNN_VEC_python_optimized`, `_kg_KNN_VEC_client_side`, `_kg_PERSONALIZED_PAGERANK_python_fallback`, `_call_classmethod` (imported from schema).

**Private helpers that stay on engine**: `_reconnect_if_stale`, `_invalidate_mapping_cache`, `_load_table_mapping_cache`, `_load_rel_mapping_cache`, `_get_embedding_dimension`, `_probe_embedding_support`, `_probe_native_vec`, `_detect_stored_vector_dtype`, `_build_index_registry`, `_execute_parsed` (becomes the routing dispatcher), `_execute_var_length_cypher` (becomes `_route_var_length`), `_try_khop_fast_path`, `_execute_approx_count_distinct`, `_handle_show_command`, `_try_system_procedure`, `_filter_edges_by_properties`, `_get_node_cypher_fallback`, `_export_global_to_ndjson`, `_import_global_from_ndjson`, `_validate_k`.

### Phase 3 — Engine Wiring

Minimal surgical changes to `engine.py`:

1. Add `store: Optional[GraphStore] = None` to `__init__`
2. `self._store = store or IRISGraphStore(conn)` in `__init__`
3. In `execute_cypher()`: replace inline SQL dispatch and var-length routing with `_store.*` calls
4. Delegate 25 engine public methods that map 1:1 to store protocol methods (e.g., `create_node()` → `self._store.write_nodes([{...}])`)
5. Add `query_nodes` routing in `execute_cypher` for non-SQL stores (`capabilities()["native_sql"] = False`)
6. Engine retains `self.conn` for: `initialize_schema`, `embed_nodes`, `embed_edges`, `import_rdf`, `save_snapshot`, `restore_snapshot`, and all SQL table bridge methods

### Phase 4 — Unit Tests

- `test_store_protocol.py`: MockGraphStore call recording, all 9 routing unit tests (US2/US4/US5/US7/US8 + 4 edge cases)
- `test_iris_sql_store.py`: IRISGraphStore mocked-cursor tests for all 25 methods

### Phase 5 — E2E Tests (non-optional, Principle IV)

- `test_store_injection_e2e.py`: US1 (existing suite pass), US3 (IRISGraphStore explicit injection)
- `test_temporal_store_e2e.py`: US9 temporal Cypher routing

### Phase 6 — Export & Documentation

- `iris_vector_graph/__init__.py`: export `GraphStore`, `IRISGraphStore`
- `iris_vector_graph/stores/__init__.py`: package init
- AGENTS.md: add GraphStore protocol to Active Technologies

---

## Risk Register

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|-----------|
| `_execute_parsed()` refactor breaks routing edge cases | Medium | High | Full existing test suite (1,827 tests) as regression gate before PR |
| Private helpers missed during extraction (wrong bucket) | Low | Medium | Static analysis of `self.conn` usage per method (done in research phase — 134 methods identified) |
| `IRISGraphStore.execute_bfs()` arno path broken by extraction | Low | Medium | Existing arno BFS e2e tests (`test_cypher_vl_path_bfs.py`) serve as gate |
| `query_nodes()` non-SQL routing incomplete for complex WHERE | Medium | Low | Phase 1 only targets simple label + property-equals patterns; complex predicates fall back to `execute_sql()` on IRISGraphStore |
| `write_edges()` adjacency sync atomicity regression | Low | High | spec 048 tests (`test_unified_edge_store_e2e.py`) serve as gate |
