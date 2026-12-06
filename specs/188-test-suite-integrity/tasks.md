# Tasks: Test Suite Integrity (Spec 188)

## Execution order: fix infrastructure first (unblocks everything else)

### Phase 1: Infrastructure — init schema before compile (FR-188.1) [BLOCKS ALL OTHER]

- [ ] T001 `scripts/test-container.sh up`: add `initialize_schema()` call between `deploy` and `compile-all`. Use a Python one-liner: `python3 -c "from iris_devtester import IRISContainer; import iris; c=IRISContainer.attach('ivg-iris'); conn=c.get_connection(); from iris_vector_graph import IRISGraphEngine; IRISGraphEngine(conn,embedding_dimension=128).initialize_schema()"`. Must output "✓ schema initialized" on success and fail loudly on error. Authoritative source: `<ConsumerC-repo>/tools/lab_manager/config/iris-container-registry.yaml` entry `iris-vector-graph` → `container: ivg-iris`, `host_port: 21972` (Principle VI grounding).
- [ ] T002 Verify: after `scripts/test-container.sh up`, `Graph.KG.TraversalBuild` compiles with zero errors (`scripts/test-container.sh compile Graph.KG.TraversalBuild` → `Load finished`).
- [ ] T003 Verify: after T001, `python3 -m pytest tests/unit/test_cypher_var_length.py tests/unit/test_temporal_edges.py -q` on a clean container shows all previously-RC2/RC3-caused failures gone.

### Phase 2: RC1 — Remove all `embed_edges(where=...)` calls (FR-188.2)

- [ ] T004 Grep `tests/unit/test_edge_embeddings.py` for `embed_edges(where=` — find and list every occurrence.
- [ ] T005 Replace each `where=f"..."` with the `EmbedSelector`-compatible arg: use `predicate=` to filter by predicate, or drop the filter entirely if `force=True` is used. Verify `embed_edges` signature: `(self, force=False, predicate=None, source_label=None, text_fn=None, missing_only=True, node_ids=None)`.
- [ ] T006 Run `pytest tests/unit/test_edge_embeddings.py -q` in isolation — all TypeError failures should be gone.

### Phase 3: RC4 — Purge rdf_edges in TestEdgeEmbeddingsE2E setup (FR-188.3)

- [ ] T007 Add `DELETE FROM Graph_KG.rdf_edges` to `TestEdgeEmbeddingsE2E.setup` fixture BEFORE `initialize_schema()`. Existing teardown already cleans by prefix — this setup wipe ensures a clean slate for absolute count assertions. Per NFR-188.2 exception: this class requires absolute-count embed assertions; full DELETE at setup is explicitly permitted by the exception clause in NFR-188.2. Confirm fixture is `scope='class'` (not session), so DELETE runs once per test class.
- [ ] T008 Verify: `pytest tests/unit/test_edge_embeddings.py::TestEdgeEmbeddingsE2E -q` — ALL 8 E2E tests pass (not just `test_embed_edges_all_default`). Count assertions are exact (5, 3, etc.) not inflated.

### Phase 4: RC2 BFS gate — explicit sync() assertion (FR-188.4)

- [ ] T009 In `TestAdjacencyIndexBuilt`, `TestVarLengthE2E`, `TestUndirectedBFSE2E`, `TestCypherNewFeaturesE2E` — add `assert self.engine.sync() is True, "sync() failed — ^KG index not built"` in the setup fixture after `create_edge` calls. This turns silent data-state failures into loud test errors.

### Phase 5: RC5 bug fixes

- [ ] T010 **`test_length_p_end_to_end`**: trace `_execute_shortest_path_cypher` on clean container — verify `return_path_funcs=["length"]` routes correctly and `result["rows"][0][0] == 2`. Debug and fix. If not auto-fixed after T001, inspect `iris_vector_graph/_engine/query.py` `_execute_shortest_path_cypher` and re-apply the `return_path_funcs` routing from commit `e2289d7` (dead code after unconditional `return` was the root cause).
- [ ] T011 **`test_save_restore_roundtrip`** and **`test_snapshot_includes_globals_for_bfs`**: run on clean container AFTER T001 — these may auto-fix since `^KG` now compiles and the snapshot globals export fix (`3ef0bd5`) should apply. If `test_snapshot_includes_globals_for_bfs` still fails, check `iris_vector_graph/_engine/snapshot.py` line ~399: `GLOBALS_EXPORT = [("KG", [["out",0],["in",0]]),...]` — the `0` shard must be in the prefix. If `test_save_restore_roundtrip` still fails, check that `rdf_edges` restore strips the `id` RowID column (fix from `3ef0bd5`).
- [ ] T012 **`test_bulk_create_edges_graph_id` SQLCODE -29**: after T001+T002, this likely auto-fixes (schema + compiled class consistent). If not, check `engine.py:3378` SQL generation for `graph_id`.
- [ ] T013 **`test_import_rdf_graph_id_written`** (0 edges): trace `import_rdf` edge creation logic in `SnapshotMixin.import_rdf`. If the edge creation is genuinely missing, scope as a separate spec (outside this PR). Document root cause in a comment inside the failing test; counts as complete when diagnosis is recorded. Test is included in the ≤15 failed budget.
- [ ] T014 **`test_edgeprop_ndjson` attrs (None)**: trace `get_edge_attrs` return for the test's created edges. If pre-existing gap, scope as separate spec. Document root cause in a comment inside the failing test. Counts as complete when diagnosis is recorded.
- [ ] T015 **`test_get_edges_in_window_missing_w_field`**: this was fixed in `test_engine_deep.py` (changed `row[4]` → `row["w"]`). Re-verify on clean container — maps to NFR-188.1 (verify-on-clean-container).
- [ ] T019 **SC-3 temporal isolation**: run `pytest tests/unit/test_temporal_edges.py -q` ALONE on a fresh container (after T001). All temporal failures that were RC3-caused must be gone. This is the second half of SC-3 (first half is T006 for embed).

### Phase 6: Final verification

- [ ] T016 `docker rm -f ivg-iris; idt container up --name ivg-iris --edition community --port 21972` — truly fresh container.
- [ ] T017 `pytest tests/unit -q` — SC-1 target: ≥ 1,680 passed, ≤ 15 failed.
- [ ] T018 Record the final pass/fail count, list of remaining known-gap failures, commit + changelog.

## Acceptance gate
All tasks T001-T015, T019 green. SC-1 verified on freshly started container (T016→T017). T013/T014 are complete when root cause is documented (test may remain failing if scoped to separate spec).
