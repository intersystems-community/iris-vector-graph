# Tasks: 193 — BFS Serialization & NKG Fast-Path

## Phase 1 — BFSFastJsonDirect (ObjectScript)

- [x] T193-01 [US1] Write unit test: BFSFastJsonDirect returns [] when no results in tests/unit/test_193_bfs_nkg_fast_path.py
- [x] T193-02 [US1] Write unit test: BFSFastJsonDirect count == BFSFastJson count on 300+ result BFS (E2E, live ivg-iris) in tests/unit/test_193_bfs_nkg_fast_path.py
- [x] T193-03 [US1] Write unit test: BFSFastJsonDirect JSON structure matches BFSFastJson (s, p, o, w, step keys) in tests/unit/test_193_bfs_nkg_fast_path.py
- [x] T193-04 [US1] Implement BFSFastJsonDirect in iris_src/src/Graph/KG/TraversalBFS.cls — direct string concat over ^||BFS.Results, no %DynamicObject
- [x] T193-05 [US1] Add BFSFastJsonDirect delegation in iris_src/src/Graph/KG/Traversal.cls facade
- [x] T193-06 [US1] Compile TraversalBFS.cls and Traversal.cls on ivg-iris, confirm no errors
- [x] T193-07 [US1] PHASE GATE — run T193-01..03 tests, all must pass

## Phase 2 — NKG Fast-Path Extension (Python)

- [x] T193-08 [US2] Write unit test: _try_khop_fast_path intercepts MATCH (n{node_id:$x})-[*1..3]->(m) RETURN m.node_id when NKG populated in tests/unit/test_193_bfs_nkg_fast_path.py
- [x] T193-09 [US2] Write unit test: _try_khop_fast_path returns None (falls back) when NKG not populated in tests/unit/test_193_bfs_nkg_fast_path.py
- [x] T193-10 [US2] Write E2E test: execute_cypher MATCH [*1..3] count matches BFS path count (live ivg-iris with NKG built) in tests/unit/test_193_bfs_nkg_fast_path.py
- [x] T193-11 [US2] Extend _try_khop_fast_path in iris_vector_graph/_engine/query.py — add KHOP_VAR_RE patterns for 1-5 hops with optional pred type and LIMIT
- [x] T193-12 [US2] PHASE GATE — run T193-08..10 tests, all must pass

## Polish

- [x] T193-13 Run full test suite (pytest), confirm zero regressions
- [x] T193-14 Update specs/193-bfs-nkg-fast-path/benchmark_results.md with before/after numbers
